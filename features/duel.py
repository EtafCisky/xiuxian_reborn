"""同适配器切磋：邀约、战斗和 Elo 结算共享角色库事务，不写角色存档。"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from . import alchemy, combat, team, trials
from .character import display_dao

if TYPE_CHECKING:
    import sqlite3

    from ..storage import CharacterStore
    from .character import Character


INVITE_SECONDS = 5 * 60
DAILY_LIMIT = 5
INITIAL_RATING = 1000
ELO_K = 32
RANK_LIMIT = 10
_Clock = int | float | Callable[[], float]


def init(db: sqlite3.Connection) -> None:
    """安装切磋表，不提交调用者的事务。"""
    db.execute('''CREATE TABLE IF NOT EXISTS duel_invites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inviter TEXT NOT NULL, invitee TEXT NOT NULL,
        account_low TEXT NOT NULL, account_high TEXT NOT NULL,
        expires_at INTEGER NOT NULL, UNIQUE (account_low, account_high))''')
    db.execute('CREATE INDEX IF NOT EXISTS duel_invites_inviter ON duel_invites (inviter)')
    db.execute('CREATE INDEX IF NOT EXISTS duel_invites_invitee ON duel_invites (invitee)')
    db.execute('CREATE INDEX IF NOT EXISTS duel_invites_expiry ON duel_invites (expires_at)')
    db.execute('''CREATE TABLE IF NOT EXISTS duel_ratings (
        account TEXT PRIMARY KEY NOT NULL, scope TEXT NOT NULL,
        rating INTEGER NOT NULL, games INTEGER NOT NULL, wins INTEGER NOT NULL, draws INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS duel_ratings_rank ON duel_ratings '
               '(scope, rating DESC, games DESC, account)')
    # 计分资格按账号而非角色计算；销号不能重置当天的对手或场数限制。
    db.execute('''CREATE TABLE IF NOT EXISTS duel_scored_pairs (
        beijing_day INTEGER NOT NULL, account_low TEXT NOT NULL, account_high TEXT NOT NULL,
        PRIMARY KEY (beijing_day, account_low, account_high))''')
    db.execute('CREATE INDEX IF NOT EXISTS duel_scored_pairs_high ON duel_scored_pairs (beijing_day, account_high)')


def _valid_qq(qq: object) -> bool:
    return isinstance(qq, str) and 0 < len(qq) <= 20 and qq.isascii() and qq.isdecimal() and qq[0] != '0'


def _identity(account: str) -> tuple[str, str]:
    try:
        identity = json.loads(account)
    except (TypeError, ValueError):
        identity = None
    if not (isinstance(identity, list) and len(identity) == 2 and
            isinstance(identity[0], str) and identity[0] and _valid_qq(identity[1])):
        raise ValueError('切磋仅支持当前适配器中的 QQ 账号。')
    return identity[0], json.dumps(identity)


def _duel_number(value: int | str) -> int:
    if isinstance(value, str):
        value = value.strip()
        if 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
            value = int(value)
    if type(value) is not int or not 0 < value <= (1 << 63) - 1:
        raise ValueError('请输入有效的切磋编号。')
    return value


def _now(now: _Clock) -> int:
    return int(now() if callable(now) else now)


def _require_idle(db: sqlite3.Connection, account: str, player: Character, now: int) -> None:
    # 延迟导入以免双修与切磋模块相互依赖；这里只检查状态，不结算双修收益。
    from . import dual

    if player.secret_run is not None:
        raise ValueError(f'{player.name} 尚在秘境中。')
    if player.team_id is not None or (team._initialized(db) and team._has_membership(db, account, player)):
        raise ValueError(f'{player.name} 尚在队伍中，请先退队。')
    if player.retreat_since is not None:
        raise ValueError(f'{player.name} 尚在闭关，请先「出关」。')
    if player.adventure_route is not None:
        raise ValueError(f'{player.name} 尚在历练途中。')
    if dual.is_active(db, account, now=now):
        raise ValueError(f'{player.name} 正在双修，暂不能切磋。')


def invite(store: CharacterStore, account: str, target_qq: str, now: _Clock) -> str:
    scope, account = _identity(account)
    target_qq = target_qq.strip() if isinstance(target_qq, str) else target_qq
    if not _valid_qq(target_qq):
        raise ValueError('请输入有效的 QQ 号。')
    target = json.dumps([scope, target_qq])
    if target == account:
        raise ValueError('不能邀请自己切磋。')
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        timestamp = _now(now)
        player = store._load(db, account)
        if not db.execute('SELECT 1 FROM characters WHERE account = ?', (target,)).fetchone():
            raise ValueError('此 QQ 在当前适配器尚未建号。')
        opponent = store._load(db, target)
        _require_idle(db, account, player, timestamp)
        _require_idle(db, target, opponent, timestamp)
        db.execute('DELETE FROM duel_invites WHERE expires_at <= ?', (timestamp,))
        low, high = sorted((account, target))
        if db.execute('SELECT 1 FROM duel_invites WHERE account_low = ? AND account_high = ?', (low, high)).fetchone():
            raise ValueError('双方已有待处理的切磋邀请，请用「切磋」查看。')
        duel_id = db.execute('INSERT INTO duel_invites (inviter, invitee, account_low, account_high, expires_at) '
                             'VALUES (?, ?, ?, ?, ?)', (account, target, low, high, timestamp + INVITE_SECONDS)).lastrowid
        return (f'已邀请 {opponent.name} 切磋（#{duel_id}）。对方可在 {INVITE_SECONDS // 60} 分钟内发送'
                f'「接受切磋 {duel_id}」或「拒绝切磋 {duel_id}」。')


def _pending_inviter(db: sqlite3.Connection, account: str, duel_id: int, now: int) -> str:
    row = db.execute('SELECT inviter FROM duel_invites WHERE id = ? AND invitee = ? AND expires_at > ?',
                     (duel_id, account, now)).fetchone()
    if row is None:
        raise ValueError('没有这条有效切磋邀请，可能已过期或已处理。')
    return row[0]


def _rating(db: sqlite3.Connection, account: str) -> int:
    row = db.execute('SELECT rating FROM duel_ratings WHERE account = ?', (account,)).fetchone()
    return INITIAL_RATING if row is None else row[0]


def _rated_result(db: sqlite3.Connection, scope: str, low: str, high: str, now: int, winner: int | None,
                  left_name: str, right_name: str) -> str:
    day = (now + 8 * 3600) // 86400
    if db.execute('SELECT 1 FROM duel_scored_pairs WHERE beijing_day = ? AND account_low = ? AND account_high = ?',
                  (day, low, high)).fetchone():
        return '休闲切磋｜今日双方已经有一场计分，本场不计分。'
    for account in (low, high):
        count = db.execute('SELECT COUNT(*) FROM duel_scored_pairs '
                           'WHERE beijing_day = ? AND (account_low = ? OR account_high = ?)',
                           (day, account, account)).fetchone()[0]
        if count >= DAILY_LIMIT:
            return f'休闲切磋｜已有一方达到每日 {DAILY_LIMIT} 场上限，本场不计分。'

    left_rating, right_rating = (_rating(db, account) for account in (low, high))
    # 用同一整数差额增减双方积分；避免分别舍入造成积分凭空增减。
    gap = right_rating - left_rating
    odds = 10 ** (-abs(gap) / 400)
    expected = (odds if gap >= 0 else 1) / (1 + odds)
    actual = 0.5 if winner is None else float(winner == 0)
    delta = round(ELO_K * (actual - expected))
    db.execute('INSERT INTO duel_scored_pairs VALUES (?, ?, ?)', (day, low, high))
    for side, account, rating in ((0, low, left_rating + delta), (1, high, right_rating - delta)):
        db.execute('INSERT INTO duel_ratings (account, scope, rating, games, wins, draws) VALUES (?, ?, ?, 1, ?, ?) '
                   'ON CONFLICT(account) DO UPDATE SET rating = excluded.rating, games = games + 1, '
                   'wins = wins + excluded.wins, draws = draws + excluded.draws',
                   (account, scope, rating, int(winner == side), int(winner is None)))
    return (f'计分切磋｜{left_name} {left_rating + delta}（{delta:+d}），'
            f'{right_name} {right_rating - delta}（{-delta:+d}）。')


def accept(store: CharacterStore, account: str, duel_id: int | str, now: _Clock, rng: combat._Rng) -> str:
    scope, account = _identity(account)
    duel_id = _duel_number(duel_id)
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        timestamp = _now(now)
        inviter = _pending_inviter(db, account, duel_id, timestamp)
        low, high = sorted((inviter, account))
        left, right = (store._load(db, key) for key in (low, high))
        _require_idle(db, low, left, timestamp)
        _require_idle(db, high, right, timestamp)
        db.execute('DELETE FROM duel_invites WHERE id = ?', (duel_id,))
        # 使用接受时的养成/配装与完整气血；战斗内耗尽不等于角色死亡，不持久化战斗状态。
        fighters, effects = [], []
        for key, player in ((low, left), (high, right)):
            prepared = alchemy.snapshot_battle_pill(player)
            fighters.append(trials.fighter(player, key, battle_bonus=prepared['stats'] if prepared else None))
            if prepared and alchemy.consume_battle_pill(player, prepared):
                db.execute('UPDATE characters SET payload = ? WHERE account = ?', (store._encode(player), key))
                effects.append(f'{player.name}的{prepared["name"]}药力已用于此战。')
        result = combat.fight((fighters[0],), (fighters[1],), rng)
        outcome = ('平局' if result.winner is None else f'{(left, right)[result.winner].name} 获胜')
        score = _rated_result(db, scope, low, high, timestamp, result.winner, left.name, right.name)
        log = result.log if len(result.log) <= 10 else (*result.log[:4], '……', *result.log[-6:])
        return '\n'.join((f'切磋战报 #{duel_id}｜{left.name} 对阵 {right.name}｜{outcome}',
                          *effects, *log, score, '点到为止，不保留战损，不发放修为或资产。'))


def decline(store: CharacterStore, account: str, duel_id: int | str, now: _Clock) -> str:
    _, account = _identity(account)
    duel_id = _duel_number(duel_id)
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        _pending_inviter(db, account, duel_id, _now(now))
        db.execute('DELETE FROM duel_invites WHERE id = ?', (duel_id,))
        return f'已拒绝切磋邀请 #{duel_id}。'


def status(store: CharacterStore, account: str, now: _Clock) -> str:
    _, account = _identity(account)
    with store._connection() as db:
        db.execute('BEGIN')
        timestamp = _now(now)
        store._load(db, account)
        rows = db.execute('SELECT id, inviter, invitee, expires_at FROM duel_invites WHERE expires_at > ? '
                          'AND (inviter = ? OR invitee = ?) ORDER BY id', (timestamp, account, account)).fetchall()
        if not rows:
            return '暂无待处理的切磋邀请。发送「切磋 <QQ>」向对方发起邀约。'
        lines = ['切磋邀约']
        for duel_id, inviter, invitee, expires in rows:
            remaining = f'剩余 {expires - timestamp} 秒'
            if invitee == account:
                name = store._load(db, inviter).name
                lines.append(f'#{duel_id}｜{name} 邀你切磋｜{remaining}｜'
                             f'「接受切磋 {duel_id}」或「拒绝切磋 {duel_id}」')
            else:
                name = store._load(db, invitee).name
                lines.append(f'#{duel_id}｜已邀 {name}，等待接受｜{remaining}')
        return '\n'.join(lines)


def ranked(store: CharacterStore, account: str) -> str:
    scope, account = _identity(account)
    with store._connection() as db:
        db.execute('BEGIN')
        rows = db.execute('SELECT r.account, r.rating, r.games, r.wins, r.draws '
                          'FROM duel_ratings AS r JOIN characters AS c ON c.account = r.account '
                          'WHERE r.scope = ? AND r.games > 0 ORDER BY r.rating DESC, r.games DESC, r.account LIMIT ?',
                          (scope, RANK_LIMIT)).fetchall()
        lines = [f'战力榜｜切磋 Elo（前 {RANK_LIMIT} 名，仅计分场次）']
        for place, (key, rating, games, wins, draws) in enumerate(rows, 1):
            name = display_dao(store._load(db, key)) + ('（你）' if key == account else '')
            lines.append(f'{place}. {name}｜{rating} 分｜{games} 场（{wins} 胜/{games - wins - draws} 负/{draws} 平）')
        if not rows:
            lines.append('暂无有计分场次的角色。')
        return '\n'.join(lines)


def on_character_deleted(db: sqlite3.Connection, account: str) -> None:
    """随销号清理评级和邀约，不清理账号级日计分限制，由调用者提交。"""
    db.execute('DELETE FROM duel_invites WHERE inviter = ? OR invitee = ?', (account, account))
    db.execute('DELETE FROM duel_ratings WHERE account = ?', (account,))
