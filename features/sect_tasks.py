"""宗门委托：生产、贡献与奖励都走同一 SQLite 事务。

本宗榜按有效劳绩降序，同分按入宗任期序（较早加入者在前）；前三按顺序发奖，
不因同分扩容。周内榜仅列当前任期，截止榜剔除提前退宗和已销号的任期，
但不扣除这些任期已经为宗门积累的劳绩。
"""
from __future__ import annotations
from dataclasses import dataclass
import math
import sqlite3
from typing import TYPE_CHECKING

from .character import display_dao

if TYPE_CHECKING:
    from ..storage import CharacterStore

_DAY = 86400
_BEIJING_OFFSET = 8 * 3600
_WEEK = 7 * _DAY
_WEEKLY_GOALS = {1: (60, 10), 2: (150, 20), 3: (300, 30)}
_REWARD_THRESHOLDS = (5, 15, 30, 60)
_RANK_REWARDS = ((6, 3), (4, 2), (2, 1))
# Per-tier bundles are not cumulative. Keep the old tier and rank materials unchanged.
WEEKLY_TIER_EXTRAS = {
    1: (('灵石', '灵石', 150), ('种子', '灵草种子', 1)),
    2: (('灵石', '灵石', 400), ('种子', '灵草种子', 2)),
    3: (('灵石', '灵石', 850), ('种子', '灵草种子', 3), ('材料', '白露草', 2)),
    4: (('灵石', '灵石', 1500), ('种子', '灵草种子', 4), ('材料', '寒铁精', 2)),
}
_BOARD_LIMIT = 10
_RANK_SORT = 'w.points DESC, w.tenure ASC'
_EVENT_WEIGHTS = {'mine': 1, 'forge': 4, 'brew': 2, 'farm': 1, 'retreat': 1}


@dataclass(frozen=True)
class Daily:
    event: str
    target: int
    objective: str


# Option 1 in every tier is its v0.9.1 task. Existing rows store event and target, not option index.
_DAILIES = {
    1: (
        Daily('mine', 2, '采得矿物 2 份'),
        Daily('farm', 2, '收获作物 2 份'),
        Daily('brew', 1, '领取炼成丹药 1 枚'),
        Daily('retreat', 60, '完成有效闭关，累计 60 分钟'),
    ),
    2: (
        Daily('farm', 4, '收获作物 4 份'),
        Daily('mine', 5, '采得矿物 5 份'),
        Daily('brew', 3, '领取炼成丹药 3 枚'),
        Daily('forge', 1, '领取炼成法器 1 件'),
    ),
    3: (
        Daily('retreat', 120, '完成有效闭关，累计 120 分钟'),
        Daily('mine', 8, '采得矿物 8 份'),
        Daily('brew', 5, '领取炼成丹药 5 枚'),
        Daily('forge', 2, '领取炼成法器 2 件'),
    ),
}
_DAILY_OBJECTIVES = {(tier, task.event, task.target): task.objective
                     for tier, options in _DAILIES.items() for task in options}


def init(db: sqlite3.Connection) -> None:
    # execute 而非 executescript：后者可能提交调用者已有的事务。
    for sql in (
        'CREATE TABLE IF NOT EXISTS sect_task_daily ('
        'account TEXT NOT NULL, day INTEGER NOT NULL, sect_id INTEGER NOT NULL, '
        'tenure INTEGER NOT NULL, accepted_at REAL NOT NULL, tier INTEGER NOT NULL, '
        'event TEXT NOT NULL, target INTEGER NOT NULL, progress INTEGER NOT NULL DEFAULT 0, '
        'state TEXT NOT NULL DEFAULT \'active\', PRIMARY KEY (account, day))',
        'CREATE INDEX IF NOT EXISTS sect_task_daily_tenure ON sect_task_daily (tenure, state)',
        'CREATE INDEX IF NOT EXISTS sect_task_daily_contribution '
        'ON sect_task_daily (sect_id, account, state)',
        'CREATE TABLE IF NOT EXISTS sect_task_weekly ('
        'sect_id INTEGER NOT NULL, week INTEGER NOT NULL, accepted_at REAL NOT NULL, '
        'target INTEGER NOT NULL, funds INTEGER NOT NULL, points INTEGER NOT NULL DEFAULT 0, '
        'outcome TEXT, reward_version INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (sect_id, week))',
        'CREATE INDEX IF NOT EXISTS sect_task_weekly_due ON sect_task_weekly (outcome, week)',
        'CREATE TABLE IF NOT EXISTS sect_task_weekly_work ('
        'sect_id INTEGER NOT NULL, week INTEGER NOT NULL, tenure INTEGER NOT NULL, '
        'account TEXT NOT NULL, points INTEGER NOT NULL, reward_tier INTEGER NOT NULL DEFAULT 0, '
        'settled_rank INTEGER, rank_herbs INTEGER NOT NULL DEFAULT 0, rank_copper INTEGER NOT NULL DEFAULT 0, '
        'PRIMARY KEY (sect_id, week, tenure))',
        'CREATE TABLE IF NOT EXISTS sect_task_departures ('
        'tenure INTEGER PRIMARY KEY, account TEXT NOT NULL, sect_id INTEGER NOT NULL, '
        'joined_at REAL NOT NULL, left_at REAL NOT NULL, deleted INTEGER NOT NULL DEFAULT 0)',
        'CREATE INDEX IF NOT EXISTS sect_task_departures_at '
        'ON sect_task_departures (account, left_at, joined_at)',
        'CREATE TABLE IF NOT EXISTS sect_task_events ('
        'account TEXT NOT NULL, event TEXT NOT NULL, event_key TEXT NOT NULL, '
        'PRIMARY KEY (account, event, event_key))',
    ):
        db.execute(sql)
    if not any(column[1] == 'reward_version' for column in db.execute('PRAGMA table_info(sect_task_weekly)')):
        # v0.9.1 already-settled weeks must not report the new extras as actually paid.
        db.execute('ALTER TABLE sect_task_weekly ADD COLUMN reward_version INTEGER NOT NULL DEFAULT 0')
    db.execute('CREATE INDEX IF NOT EXISTS sect_task_weekly_work_rank '
               'ON sect_task_weekly_work (sect_id, week, settled_rank) WHERE settled_rank IS NOT NULL')


def _day(now: float) -> int:
    return math.floor((now + _BEIJING_OFFSET) / _DAY) * _DAY - _BEIJING_OFFSET


def _week(now: float) -> int:
    day = _day(now)
    # Unix 日 0 为周四，先移到北京时间日界再向下取周一。
    weekday = ((day + _BEIJING_OFFSET) // _DAY + 3) % 7
    return day - weekday * _DAY


def member_contributions(db: sqlite3.Connection, sect_id: int, accounts: list[str],
                         now: float) -> dict[str, tuple[int, int]]:
    """当前成员的本宗累计日常贡献、本周当前任期劳绩；只读已存事实。

    日常按 complete 行 tier 求和，同宗跨任期保留；销号任期不归属新角色。
    周常资金是宗门公账奖励，无法按个人排名反推，故不计入个人日常累计。
    """
    if not accounts:
        return {}
    placeholders = ', '.join('?' for _ in accounts)
    return {account: (daily, points) for account, daily, points in db.execute(
        'SELECT m.account, COALESCE(('
        'SELECT SUM(t.tier) FROM sect_task_daily t LEFT JOIN sect_task_departures d ON d.tenure = t.tenure '
        "WHERE t.sect_id = m.sect_id AND t.account = m.account AND t.state = 'complete' "
        'AND COALESCE(d.deleted, 0) = 0), 0), COALESCE(w.points, 0) FROM sect_members m '
        'LEFT JOIN sect_task_weekly_work w ON w.sect_id = m.sect_id AND w.account = m.account '
        f'AND w.tenure = m.joined_order AND w.week = ? WHERE m.sect_id = ? AND m.account IN ({placeholders})',
        (_week(now), sect_id, *accounts),
    )}


def _membership(db, account):
    return db.execute(
        'SELECT s.id, s.name, s.level, s.leader, m.joined_order, m.joined_at '
        'FROM sect_members m JOIN sects s ON s.id = m.sect_id WHERE m.account = ?', (account,),
    ).fetchone()


def leave(db: sqlite3.Connection, account: str, at: float, *, deleted: bool = False) -> None:
    """核心在同事务删除会员行前调用；销号与普通退宗都永久终止此任期。"""
    if deleted:
        # 销号时即使已经没有宗门，也不能让重建角色收到旧任期延迟下发的奖励。
        db.execute('UPDATE sect_task_departures SET deleted = 1 WHERE account = ? AND deleted = 0', (account,))
    membership = db.execute(
        'SELECT joined_order, sect_id, joined_at FROM sect_members WHERE account = ?', (account,),
    ).fetchone()
    if membership is None:
        return
    tenure, sect_id, joined_at = membership
    db.execute(
        'INSERT INTO sect_task_departures (tenure, account, sect_id, joined_at, left_at, deleted) '
        'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (tenure) DO NOTHING',
        (tenure, account, sect_id, joined_at, at, int(deleted)),
    )
    db.execute("UPDATE sect_task_daily SET state = 'cancelled' WHERE tenure = ? AND state = 'active'", (tenure,))


def accept_daily(store, account: str, now: float, choice: str = '', option: str = '') -> str:
    # Accept either two command arguments or the unsplit argument string.
    selectors = f'{choice} {option}'.split()
    if (len(selectors) > 2 or (selectors and selectors[0] not in ('1', '2', '3'))
            or (len(selectors) == 2 and selectors[1] not in ('1', '2', '3', '4'))
            or (str(option).strip() and not str(choice).strip())):
        raise ValueError('请使用「宗门日常 <档位 1～3> [任务 1～4]」，例如「宗门日常 1 2」。')
    tier = int(selectors[0]) if selectors else 1
    option_number = int(selectors[1]) if len(selectors) == 2 else 1
    task = _DAILIES[tier][option_number - 1]
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        member = _membership(db, account)
        if not member:
            raise ValueError('请先加入宗门。')
        sect_id, _, level, _, tenure, _ = member
        if tier > level:
            raise ValueError(f'宗门达到 Lv{tier} 后才能接取这一档。')
        day = _day(now)
        if db.execute('SELECT 1 FROM sect_task_daily WHERE account = ? AND day = ?', (account, day)).fetchone():
            raise ValueError('今天已接过宗门日常；换宗或销号重建也不能重复接取。')
        db.execute(
            'INSERT INTO sect_task_daily (account, day, sect_id, tenure, accepted_at, tier, event, target) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (account, day, sect_id, tenure, now, tier, task.event, task.target),
        )
    return f'已接取 Lv{tier} 日常（选项 {option_number}）：{task.objective}。完成时自动为宗门增加贡献 {tier}。'


def accept_weekly(store, account: str, now: float) -> str:
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        member = _membership(db, account)
        if not member or member[3] != account:
            raise ValueError('只有宗主可以接取全宗周常。')
        sect_id, _, level, _, _, _ = member
        target, funds = _WEEKLY_GOALS[level]
        week = _week(now)
        if db.execute('SELECT 1 FROM sect_task_weekly WHERE sect_id = ? AND week = ?', (sect_id, week)).fetchone():
            raise ValueError('本宗本周已接取周常。')
        db.execute('INSERT INTO sect_task_weekly (sect_id, week, accepted_at, target, funds) VALUES (?, ?, ?, ?, ?)',
                   (sect_id, week, now, target, funds))
    return f'已接取全宗周常：本周累积 {target} 劳绩，达标宗门得贡献 {funds}；周一结算个人档奖及本宗榜前三额外奖。'


def _reward_tier(points: int) -> int:
    return sum(points >= threshold for threshold in _REWARD_THRESHOLDS)


def _rank_reward(rank: int) -> tuple[int, int]:
    return _RANK_REWARDS[rank - 1] if 1 <= rank <= len(_RANK_REWARDS) else (0, 0)


def _reward_text(herbs: int, copper: int) -> str:
    return f'灵草 ×{herbs}、赤铜矿 ×{copper}' if herbs or copper else '无奖励'


def _tier_extras_text(tier: int) -> str:
    return '、'.join(f'{name} ×{amount}' for _, name, amount in WEEKLY_TIER_EXTRAS.get(tier, ()))


def _rank_line(store, db, rank, account, points, herbs, copper, *, projected=False):
    from . import sect

    if account is None:
        who = '已销号'
    else:
        try:
            who = sect._display_name(display_dao(store._load(db, account)))
        except ValueError:  # 历史榜可能引用存档中已不存在的角色。
            who = '角色不可用'
    label = '额外奖（达标且任期合格时）' if projected and herbs else '额外奖'
    return f'第 {rank} 名｜{who}｜劳绩 {points}｜{label}：{_reward_text(herbs, copper)}'


def _current_rank_rows(db, sect_id, week, tenure, limit):
    # 一次计算全排行，仅返回前若干及本人；与结算使用同一名次排序。
    return db.execute(
        'WITH ranked AS ('
        f'SELECT ROW_NUMBER() OVER (ORDER BY {_RANK_SORT}) AS rank, w.account, w.points, w.tenure '
        'FROM sect_task_weekly_work w JOIN sect_members m ON m.joined_order = w.tenure '
        'AND m.sect_id = w.sect_id AND m.account = w.account JOIN characters c ON c.account = w.account '
        'WHERE w.sect_id = ? AND w.week = ? AND w.points > 0) '
        'SELECT rank, account, points, tenure FROM ranked WHERE rank <= ? OR tenure = ? ORDER BY rank',
        (sect_id, week, limit, tenure),
    ).fetchall()


def _previous_settlement(db, sect_id, week):
    return db.execute(
        'SELECT week, target, points, outcome, reward_version FROM sect_task_weekly WHERE sect_id = ? AND week < ? '
        'AND outcome IS NOT NULL ORDER BY week DESC LIMIT 1', (sect_id, week),
    ).fetchone()


def _recent_rank_rows(db, sect_id, week, account, limit):
    return db.execute(
        'SELECT w.settled_rank, CASE WHEN d.deleted = 1 THEN NULL ELSE w.account END, '
        'w.points, w.rank_herbs, w.rank_copper FROM sect_task_weekly_work w '
        'LEFT JOIN sect_task_departures d ON d.tenure = w.tenure '
        'WHERE w.sect_id = ? AND w.week = ? AND w.settled_rank IS NOT NULL AND '
        '(w.settled_rank <= ? OR (w.account = ? AND COALESCE(d.deleted, 0) = 0)) ORDER BY w.settled_rank',
        (sect_id, week, limit, account),
    ).fetchall()


def ranking(store: CharacterStore, account: str, now: float) -> str:
    """查看本宗当前与最近已结周榜，各显示前十及本人名次。"""
    with store._connection() as db:
        db.execute('BEGIN')
        member = _membership(db, account)
        if not member:
            raise ValueError('请先加入宗门。')
        sect_id, name, _, _, tenure, _ = member
        week = _week(now)
        lines = [f'「{name}」周委托排行｜本宗榜（各显示前 {_BOARD_LIMIT} 名及本人）',
                 '按有效劳绩降序，同分按本次入宗先后；周截止按仍具领奖资格的任期定榜，前三不扩容。',
                 '本周榜（暂定）：']
        current = _current_rank_rows(db, sect_id, week, tenure, _BOARD_LIMIT)
        lines.extend(_rank_line(store, db, rank, player, points, *_rank_reward(rank), projected=True)
                     for rank, player, points, _ in current)
        if not current:
            lines.append('本周尚无上榜劳绩。')
        if not any(row[3] == tenure for row in current):
            lines.append('你本周未上榜。')
        previous = _previous_settlement(db, sect_id, week)
        if previous:
            previous_week, goal, total, outcome, _ = previous
            result = '达标' if outcome == 'complete' else '未达标'
            lines.append(f'最近结算榜（{result} {total}/{goal}）：')
            recent = _recent_rank_rows(db, sect_id, previous_week, account, _BOARD_LIMIT)
            lines.extend(_rank_line(store, db, *row) for row in recent)
            if not recent:
                lines.append('无排名记录（没有符合资格的劳绩）。')
            if not any(row[1] == account for row in recent):
                lines.append('你在最近结算榜无可见名次。')
        else:
            lines.append('本宗尚无已结算周委托。')
    return '\n'.join(lines)


def status(store, account: str, now: float) -> str:
    with store._connection() as db:
        # 一次读快照，防止同时发生的退宗令个人目标与宗门进度互相矛盾。
        db.execute('BEGIN')
        member = _membership(db, account)
        if not member:
            raise ValueError('请先加入宗门。')
        sect_id, name, level, leader, tenure, _ = member
        lines = [f'{name} Lv{level}｜宗门任务（北京时间）']
        daily = db.execute('SELECT tenure, tier, event, progress, target, state FROM sect_task_daily '
                           'WHERE account = ? AND day = ?', (account, _day(now))).fetchone()
        if daily:
            old_tenure, tier, event, progress, target, state = daily
            if old_tenure != tenure or state == 'cancelled':
                lines.append('今日已接过日常，换宗或销号重建不能重复接取。')
            else:
                result = '已完成并结算' if state == 'complete' else '进行中'
                objective = _DAILY_OBJECTIVES.get((tier, event, target), f'原委托（目标 {target}）')
                lines.append(f'今日 Lv{tier} 日常：{objective}｜{progress}/{target}｜{result}。')
        else:
            lines.append('今日未接取，发送「宗门日常 <档位> [任务]」，例如「宗门日常 1 2」。'
                         '默认第 1 档、选项 1，每天只能接取一单。')
        for tier, options in _DAILIES.items():
            locked = '（未解锁）' if tier > level else ''
            lines.append(f'Lv{tier} 日常{locked}｜完成为宗门增加贡献 {tier}')
            lines.extend(f'{tier} {index}：{task.objective}{"（默认）" if index == 1 else ""}'
                         for index, task in enumerate(options, 1))
        week = _week(now)
        weekly = db.execute('SELECT target, funds, points FROM sect_task_weekly WHERE sect_id = ? AND week = ?',
                            (sect_id, week)).fetchone()
        if weekly:
            goal, funds, total = weekly
            row = db.execute('SELECT points FROM sect_task_weekly_work WHERE sect_id = ? AND week = ? AND tenure = ?',
                             (sect_id, week, tenure)).fetchone()
            points = row[0] if row else 0
            lines.append(f'本周全宗劳绩 {total}/{goal}｜达标可得宗门贡献 {funds}；'
                         f'你的有效劳绩 {points}（第 {_reward_tier(points)} 档）。')
            rank_rows = _current_rank_rows(db, sect_id, week, tenure, 0)
            if rank_rows:
                rank = rank_rows[0][0]
                predicted = _reward_text(*_rank_reward(rank))
                lines.append(f'本周暂列第 {rank} 名｜预计额外奖：{predicted}（以达标及截止排名、任期为准）。')
        else:
            goal, funds = _WEEKLY_GOALS[level]
            action = '，使用「宗门周常」接取' if leader == account else '，待宗主接取'
            lines.append(f'本周未接全宗周常{action}。目标 {goal} 劳绩，达标宗门得贡献 {funds}。')
        pending = db.execute(
            'SELECT target, points FROM sect_task_weekly WHERE sect_id = ? AND week < ? '
            'AND outcome IS NULL ORDER BY week DESC LIMIT 1', (sect_id, week),
        ).fetchone()
        if pending:
            lines.append(f'上期周委托正等待结算（{pending[1]}/{pending[0]}）。')
        previous = _previous_settlement(db, sect_id, week)
        if previous:
            previous_week, goal, total, outcome, reward_version = previous
            rank, tier, extra_herbs, extra_copper = db.execute(
                'SELECT MIN(w.settled_rank), COALESCE(SUM(w.reward_tier), 0), '
                'COALESCE(SUM(w.rank_herbs), 0), COALESCE(SUM(w.rank_copper), 0) FROM sect_task_weekly_work w '
                'LEFT JOIN sect_task_departures d ON d.tenure = w.tenure '
                'WHERE w.sect_id = ? AND w.week = ? AND w.account = ? AND COALESCE(d.deleted, 0) = 0',
                (sect_id, previous_week, account),
            ).fetchone()
            if outcome == 'complete':
                reward = _reward_text(tier * 2 + extra_herbs, tier + extra_copper)
                extras = _tier_extras_text(tier) if reward_version else ''
                if extras:
                    reward = f'{reward}、{extras}'
                lines.append(f'最近一期已达标（{total}/{goal}）；你的实际奖励：{reward}。')
            elif outcome == 'missed':
                lines.append(f'最近一期未达标（{total}/{goal}），全宗无奖励。')
            if rank is not None:
                lines.append(f'最近结算第 {rank} 名｜额外奖：{_reward_text(extra_herbs, extra_copper)}。')
        lines.extend((
            '接取后才累计：每份矿物或作物 +1、每枚丹药 +2、每件法器 +4、有效闭关每满 30 分钟 +1。',
            '达到目标仍计劳绩，周一 00:00 切换周期；待补齐离线产出后发奖，全宗未达标则无人获奖。',
            '个人档奖（只发达到的最高一档）：基础为档位 ×2 份灵草、档位 ×1 份赤铜矿，并追加：',
            *(f'{points} 劳绩（第 {tier} 档）：{_tier_extras_text(tier)}。'
              for tier, points in enumerate(_REWARD_THRESHOLDS, 1)),
            '个人须保持贡献时的会员任期直到周一 00:00；此前退宗则该任期无奖励，销号重建不补发。',
            '「周委托排行」查看本宗榜；同分按入宗先后，达标时前三额外发放灵草 6/4/2、赤铜矿 3/2/1。',
        ))
    return '\n'.join(lines)


def record(store, db: sqlite3.Connection, account: str, event: str, key: str, amount: int, at: float) -> None:
    """由玩法在写事务中上报一次成功事件；at 为事件完成秒而非补发时钟。"""
    if event not in _EVENT_WEIGHTS or not key or amount <= 0 or (event == 'retreat' and amount < 30):
        return
    # 优先查当期会员；其次用退出快照给迟到的周常事件找到历史任期。
    current = db.execute('SELECT sect_id, joined_order FROM sect_members WHERE account = ? AND joined_at <= ?',
                         (account, at)).fetchone()
    if current:
        sect_id, tenure = current
    else:
        prior = db.execute('SELECT sect_id, tenure FROM sect_task_departures '
                           'WHERE account = ? AND joined_at <= ? AND left_at > ? '
                           'ORDER BY joined_at DESC, tenure DESC LIMIT 1', (account, at, at)).fetchone()
        if not prior:
            return
        sect_id, tenure = prior
    daily = None
    if current:
        daily = db.execute('SELECT progress, target, tier FROM sect_task_daily WHERE account = ? AND day = ? '
                           'AND tenure = ? AND state = \'active\' AND event = ? AND accepted_at < ?',
                           (account, _day(at), tenure, event, at)).fetchone()
    week = _week(at)
    weekly = db.execute('SELECT 1 FROM sect_task_weekly WHERE sect_id = ? AND week = ? '
                        'AND outcome IS NULL AND accepted_at < ?', (sect_id, week, at)).fetchone()
    if daily is None and weekly is None:
        return
    # 保留已使用的稳定键：record 允许历史周补发，没有可证明安全的事件水位可据以清理。
    inserted = db.execute('INSERT INTO sect_task_events VALUES (?, ?, ?) ON CONFLICT DO NOTHING',
                          (account, event, key)).rowcount
    if not inserted:
        return
    if daily:
        progress, target, tier = daily
        progress = min(target, progress + amount)
        completed = progress == target
        db.execute('UPDATE sect_task_daily SET progress = ?, state = ? WHERE account = ? AND day = ?',
                   (progress, 'complete' if completed else 'active', account, _day(at)))
        if completed:
            from . import sect
            sect.credit(db, sect_id, tier)
    if weekly:
        points = amount // 30 if event == 'retreat' else amount * _EVENT_WEIGHTS[event]
        db.execute('UPDATE sect_task_weekly SET points = points + ? WHERE sect_id = ? AND week = ?',
                   (points, sect_id, week))
        db.execute('INSERT INTO sect_task_weekly_work (sect_id, week, tenure, account, points) VALUES (?, ?, ?, ?, ?) '
                   'ON CONFLICT (sect_id, week, tenure) DO UPDATE SET points = points + excluded.points',
                   (sect_id, week, tenure, account, points))


def settle(store, now: float) -> int:
    """终结所有已结束的周常。应在生产成功补发后调用；结算后迟到事件不重开周期。"""
    from . import sect

    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        due = db.execute('SELECT w.sect_id, w.week, w.target, w.funds, w.points, s.id '
                         'FROM sect_task_weekly w LEFT JOIN sects s ON s.id = w.sect_id '
                         'WHERE w.outcome IS NULL AND w.week < ? ORDER BY w.week, w.sect_id', (_week(now),)).fetchall()
        for sect_id, week, target, funds, points, live_sect in due:
            if live_sect is None:
                outcome = 'disbanded'
            elif points < target:
                outcome = 'missed'
            else:
                outcome = 'complete'
                sect.credit(db, sect_id, funds)
            if live_sect is not None:
                eligible = db.execute(
                    'SELECT w.account, w.points, w.tenure FROM sect_task_weekly_work w '
                    'JOIN characters c ON c.account = w.account '
                    'LEFT JOIN sect_members m ON m.account = w.account AND m.sect_id = w.sect_id '
                    'AND m.joined_order = w.tenure '
                    'LEFT JOIN sect_task_departures d ON d.tenure = w.tenure '
                    'WHERE w.sect_id = ? AND w.week = ? AND w.points > 0 AND COALESCE(d.deleted, 0) = 0 '
                    f'AND (m.joined_order IS NOT NULL OR d.left_at >= ?) ORDER BY {_RANK_SORT}',
                    (sect_id, week, week + _WEEK),
                ).fetchall()
                for rank, (recipient, effort, tenure) in enumerate(eligible, 1):
                    tier = _reward_tier(effort) if outcome == 'complete' else 0
                    extra_herbs, extra_copper = _rank_reward(rank) if outcome == 'complete' else (0, 0)
                    if tier or extra_herbs or extra_copper:
                        player = store._load(db, recipient)
                        bag = player.stacks.setdefault('材料', {})
                        bag['灵草'] = bag.get('灵草', 0) + 2 * tier + extra_herbs
                        bag['赤铜矿'] = bag.get('赤铜矿', 0) + tier + extra_copper
                        for category, name, amount in WEEKLY_TIER_EXTRAS.get(tier, ()):
                            stack = player.stacks.setdefault(category, {})
                            stack[name] = stack.get(name, 0) + amount
                        db.execute('UPDATE characters SET payload = ? WHERE account = ?',
                                   (store._encode(player), recipient))
                    db.execute('UPDATE sect_task_weekly_work SET reward_tier = ?, settled_rank = ?, '
                               'rank_herbs = ?, rank_copper = ? WHERE sect_id = ? AND week = ? AND tenure = ?',
                               (tier, rank, extra_herbs, extra_copper, sect_id, week, tenure))
            db.execute('UPDATE sect_task_weekly SET outcome = ?, reward_version = ? WHERE sect_id = ? AND week = ?',
                       (outcome, int(outcome == 'complete'), sect_id, week))
    return len(due)
