"""宗门、分堂及共享仓库；所有写操作使用角色库同一事务。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from time import time
from typing import TYPE_CHECKING, Callable
from unicodedata import category, normalize

from . import item_guide
from .quality import FORGE_MATERIAL, HERB, PILL, SEED

if TYPE_CHECKING:
    from ..storage import CharacterStore

CREATE_COST = 100_000
SECT_COST = {1: 90, 2: 225}
HALL_COST = {0: 5, 1: 12, 2: 25}
HALL_NAMES = {'mine': '矿堂', 'forge': '器堂', 'brew': '丹堂', 'farm': '灵植堂', 'retreat': '修炼堂'}
_HALL_ALIASES = {name: key for key, title in HALL_NAMES.items() for name in (key, title, title[:-1])}
_HALL_ALIASES.update({'采矿': 'mine', '采矿堂': 'mine', '炼器': 'forge', '炼器堂': 'forge', '炼丹': 'brew',
                      '炼丹堂': 'brew', '灵田': 'farm', '灵田堂': 'farm', '田堂': 'farm', '种植': 'farm',
                      '种植堂': 'farm', '闭关': 'retreat', '闭关堂': 'retreat'})
START_SLOTS = 8
STACK_LIMIT = 99
_EXPANSION_COST = {8: 10, 12: 25}
_MAX_INT = (1 << 63) - 1
_LOG_LIMIT = 20
_PUBLIC_LIMIT = 20
_ROSTER_PAGE_SIZE = 14  # 为页外本人预留一行。
_BAG = {HERB: '材料', FORGE_MATERIAL: '材料', '材料': '材料', SEED: '种子', PILL: '丹药'}
Timestamp = int | float | Callable[[], float] | None


def init(db: sqlite3.Connection) -> None:
    """初始化表结构，不提交调用方的事务。"""
    db.execute('''CREATE TABLE IF NOT EXISTS sects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, name TEXT NOT NULL,
        name_key TEXT NOT NULL, leader TEXT NOT NULL, level INTEGER NOT NULL DEFAULT 1 CHECK(level BETWEEN 1 AND 3),
        funds INTEGER NOT NULL DEFAULT 0 CHECK(funds >= 0),
        slots INTEGER NOT NULL DEFAULT 8 CHECK(slots IN (8, 12, 16)), UNIQUE(scope, name_key))''')
    db.execute('''CREATE TABLE IF NOT EXISTS sect_members (
        joined_order INTEGER PRIMARY KEY AUTOINCREMENT, sect_id INTEGER NOT NULL,
        account TEXT NOT NULL UNIQUE, joined_at REAL NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS sect_member_order ON sect_members (sect_id, joined_order)')
    db.execute('CREATE INDEX IF NOT EXISTS sect_scope_id ON sects (scope, id)')
    db.execute('''CREATE TABLE IF NOT EXISTS sect_halls (
        sect_id INTEGER NOT NULL, hall TEXT NOT NULL, level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 3),
        PRIMARY KEY(sect_id, hall))''')
    db.execute('''CREATE TABLE IF NOT EXISTS sect_inventory (
        sect_id INTEGER NOT NULL, item_id TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 1584),
        PRIMARY KEY(sect_id, item_id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS sect_warehouse_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, sect_id INTEGER NOT NULL, actor TEXT NOT NULL, happened_at REAL NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('deposit', 'withdraw', 'expand')), item_id TEXT,
        amount INTEGER NOT NULL CHECK(amount > 0))''')
    db.execute('CREATE INDEX IF NOT EXISTS sect_warehouse_history ON sect_warehouse_logs (sect_id, id)')


def membership(db: sqlite3.Connection, account: str) -> tuple[int, int] | None:
    row = db.execute('SELECT s.id, s.level FROM sect_members m JOIN sects s ON s.id = m.sect_id '
                     'WHERE m.account = ?', (account,)).fetchone()
    return (row[0], row[1]) if row else None


def _hall_key(hall: str) -> str:
    key = _HALL_ALIASES.get(normalize('NFKC', hall).strip().casefold())
    if key is None:
        raise ValueError('分堂名称无效：' + '、'.join(HALL_NAMES.values()) + '。')
    return key


def bonus(db: sqlite3.Connection, account: str, hall: str) -> int:
    """以整数百分点返回当前分堂增益，未入宗或分堂未升级即 0。"""
    key = _hall_key(hall)
    row = db.execute('SELECT h.level FROM sect_members m JOIN sect_halls h ON h.sect_id = m.sect_id '
                     'WHERE m.account = ? AND h.hall = ?', (account, key)).fetchone()
    return 2 * row[0] if row else 0


def credit(db: sqlite3.Connection, sect_id: int, amount: int) -> None:
    """向宗门资金入账；调用方负责在 BEGIN IMMEDIATE 事务中调用。"""
    if type(amount) is not int or not 0 <= amount <= _MAX_INT:
        raise ValueError('宗门贡献必须是有效的非负整数。')
    cursor = db.execute('UPDATE sects SET funds = funds + ? WHERE id = ? AND funds <= ?',
                        (amount, sect_id, _MAX_INT - amount))
    if cursor.rowcount != 1:
        raise ValueError('宗门不存在或宗门资金超出上限。')


@contextmanager
def _write(store):
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        yield db


def _now(value: Timestamp) -> float:
    if value is None:
        return time()
    return value() if callable(value) else value


def _identity(account: str) -> tuple[str, str]:
    try:
        value = json.loads(account)
    except (TypeError, ValueError):
        value = None
    if not (isinstance(value, list) and len(value) == 2 and all(isinstance(s, str) and s for s in value)):
        raise ValueError('无效的适配器账号。')
    return value[0], value[1]


def _own(db, account, *, leader=False):
    scope, _ = _identity(account)
    row = db.execute('SELECT s.id, s.name, s.leader, s.level, s.funds, s.slots FROM sect_members m '
                     'JOIN sects s ON s.id = m.sect_id WHERE m.account = ? AND s.scope = ?',
                     (account, scope)).fetchone()
    if row is None:
        raise ValueError('你尚未加入宗门。')
    if leader and row[2] != account:
        raise ValueError('仅宗主可以执行此操作。')
    return row


def _save(store, db, account, player):
    db.execute('UPDATE characters SET payload = ? WHERE account = ?', (store._encode(player), account))


def _join(db, sect_id: int, account: str, at: float) -> None:
    db.execute('INSERT INTO sect_members (sect_id, account, joined_at) VALUES (?, ?, ?)', (sect_id, account, at))


def _name(name: str) -> str:
    value = normalize('NFKC', name).strip()
    if not 1 <= len(value) <= 16 or any(category(ch)[0] in 'CZ' or ch in '|<>@' for ch in value if ch != ' '):
        raise ValueError('宗门名须为 1～16 个可见字符，不得含控制字符或特殊分隔符。')
    return ' '.join(value.split())


def create(store: CharacterStore, account: str, name: str, now: Timestamp = None) -> str:
    scope, _ = _identity(account)
    name = _name(name)
    with _write(store) as db:
        player = store._load(db, account)
        if membership(db, account):
            raise ValueError('你已加入一个宗门。')
        if db.execute('SELECT 1 FROM sects WHERE scope = ? AND name_key = ?', (scope, name.casefold())).fetchone():
            raise ValueError('该宗门名已被当前适配器中的宗门使用。')
        balance = player.stacks.get('灵石', {}).get('灵石', 0)
        if balance < CREATE_COST:
            raise ValueError(f'灵石不足，创建宗门需要 {CREATE_COST} 灵石。')
        sect_id = db.execute('INSERT INTO sects (scope, name, name_key, leader) VALUES (?, ?, ?, ?)',
                             (scope, name, name.casefold(), account)).lastrowid
        _join(db, sect_id, account, _now(now))
        player.stacks['灵石']['灵石'] = balance - CREATE_COST
        _save(store, db, account, player)
        return f'已花费 {CREATE_COST} 灵石创建「{name}」（宗门 #{sect_id}），你成为宗主。'


def _positive_id(value: int | str) -> int:
    if isinstance(value, str) and 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 1 <= value <= _MAX_INT:
        raise ValueError('宗门编号必须是有效的正整数。')
    return value


def join(store: CharacterStore, account: str, sect_id: int | str, now: Timestamp = None) -> str:
    """凭 ID 加入本适配器宗门；角色存在性、唯一会籍和宗门存在性在同一写事务验证。"""
    scope, _ = _identity(account)
    sid = _positive_id(sect_id)
    with _write(store) as db:
        store._load(db, account)
        if membership(db, account):
            raise ValueError('你已加入一个宗门。')
        row = db.execute('SELECT name FROM sects WHERE id = ? AND scope = ?', (sid, scope)).fetchone()
        if row is None:
            raise ValueError('当前适配器中没有该宗门，请用「宗门列表」查看编号。')
        _join(db, sid, account, _now(now))
        return f'你已加入「{row[0]}」（宗门 #{sid}）。'


def list_public(store: CharacterStore, account: str, query: str = '', *,
                after: int | str | None = None, limit: int = _PUBLIC_LIMIT) -> str:
    """公开发现本适配器宗门；支持精确 ID、规范化名称字面子串、升序 ID 游标。"""
    scope, _ = _identity(account)
    if type(limit) is not int or not 1 <= limit <= _PUBLIC_LIMIT:
        raise ValueError(f'每页数量须为 1～{_PUBLIC_LIMIT} 的整数。')
    cursor = 0 if after is None else _positive_id(after)
    if not isinstance(query, str) or len(query) > 64:
        raise ValueError('请填写宗门名或编号。')
    selector = normalize('NFKC', query).strip()
    number = selector.removeprefix('#')
    clauses, args = ['s.scope = ?', 's.id > ?'], [scope, cursor]
    if number.isascii() and number.isdecimal():
        clauses.append('s.id = ?')
        args.append(_positive_id(number))
    elif selector:
        clauses.append('instr(s.name_key, ?) > 0')
        args.append(' '.join(selector.split()).casefold())
    with store._connection() as db:
        rows = db.execute(
            'SELECT s.id, s.name, s.level, (SELECT COUNT(*) FROM sect_members m WHERE m.sect_id = s.id) '
            f'FROM sects s WHERE {" AND ".join(clauses)} ORDER BY s.id LIMIT ?', (*args, limit + 1),
        ).fetchall()
    lines = ['本适配器公开宗门｜凭编号发送「入宗 <ID>」']
    lines.extend(f'#{sid} 「{name}」｜Lv{level}｜成员 {count} 人' for sid, name, level, count in rows[:limit])
    if not rows:
        lines.append('没有符合条件的宗门。')
    elif len(rows) > limit:
        filter_arg = f' {selector}' if selector else ''
        lines.append(f'还有更多，可发送「宗门列表{filter_arg} 翻页 {rows[limit - 1][0]}」。')
    return '\n'.join(lines)


def _display_name(name: str) -> str:
    # 旧角色的姓名可能来自平台昵称，不信任其中的控制符和排版分隔符。
    visible = ''.join(' ' if ch.isspace() or ch in '｜：' else ch for ch in name
                      if ch.isspace() or category(ch) not in ('Cc', 'Cf', 'Cs'))
    return ' '.join(visible.split())[:24] or '无名道友'


def roster(store: CharacterStore, account: str, page: int | str = 1, *, now: Timestamp = None) -> str:
    """本宗姓名名册；每页最多 15 人（14 名分页成员及必要时补列的本人）。"""
    from . import sect_tasks

    try:
        page = _positive_id(page)
    except ValueError:
        raise ValueError('页码必须是有效的正整数。') from None
    with store._connection() as db:
        db.execute('BEGIN')
        sid, name, leader, _, funds, _ = _own(db, account)
        count = db.execute('SELECT COUNT(*) FROM sect_members WHERE sect_id = ?', (sid,)).fetchone()[0]
        pages = (count + _ROSTER_PAGE_SIZE - 1) // _ROSTER_PAGE_SIZE
        if page > pages:
            raise ValueError(f'名册仅有 {pages} 页，请填写 1～{pages}。')
        # 宗主首列，其余按当前任期入宗顺序；姓名变更不影响稳定分页。
        rows = db.execute(
            'SELECT account FROM sect_members WHERE sect_id = ? '
            'ORDER BY (account = ?) DESC, joined_order ASC LIMIT ? OFFSET ?',
            (sid, leader, _ROSTER_PAGE_SIZE, (page - 1) * _ROSTER_PAGE_SIZE),
        ).fetchall()
        accounts = [row[0] for row in rows]
        if account not in accounts:
            accounts.append(account)
        contributions = sect_tasks.member_contributions(db, sid, accounts, _now(now))
        lines = [f'「{name}」本宗姓名名册｜第 {page}/{pages} 页｜成员 {count} 人',
                 f'宗门公账余额：{funds}（宗门贡献，可用于升级；非个人贡献之和）',
                 f'排序：宗主在前，其余按本次入宗先后；每页 {_ROSTER_PAGE_SIZE} 人，页外本人另列。']
        for member in accounts:
            daily, points = contributions[member]
            who = _display_name(store._load(db, member).name)
            role = '宗主' if member == leader else '成员'
            marker = '｜本人' if member == account else ''
            lines.append(f'姓名：{who}｜{role}{marker}｜本宗累计日常贡献 {daily}｜本周有效劳绩 {points}')
        lines.extend((
            '日常贡献按本宗可追溯的已完成日常累加档位（1/2/3）；换宗分别累计，重入同宗保留，销号重建不继承。',
            '本周劳绩按北京时间，只计当前任期，退宗重入从零累计；旧任期审查及领奖规则不变。',
            '周常达标的宗门贡献只入公账，不按排名分给个人；日常贡献和劳绩不相加。',
        ))
        if page < pages:
            lines.append(f'下一页：宗门名单 {page + 1}')
        return '\n'.join(lines)


def status(store: CharacterStore, account: str) -> str:
    _identity(account)
    with store._connection() as db:
        db.execute('BEGIN')  # 读取成员和分堂时使用同一快照。
        if not membership(db, account):
            return '你尚未加入宗门。可用「宗门列表」查看公开宗门，再发送「入宗 <ID>」。'
        sect_id, name, leader, level, funds, slots = _own(db, account)
        halls = dict(db.execute('SELECT hall, level FROM sect_halls WHERE sect_id = ?', (sect_id,)))
        count = db.execute('SELECT COUNT(*) FROM sect_members WHERE sect_id = ?', (sect_id,)).fetchone()[0]
        return '\n'.join((f'「{name}」#{sect_id}｜宗门 {level} 级｜宗门公账余额：{funds}（宗门贡献）',
                          f'宗主 QQ {_identity(leader)[1]}｜成员 {count} 人｜仓库 {slots} 格',
                          *(f'{title} {halls.get(key, 0)} 级（+{2 * halls.get(key, 0)}%）'
                            for key, title in HALL_NAMES.items())))


def _before_leaving(db, account, now, *, deleted=False):
    # 延迟导入以让委托模块可复用宗门读模型，而不形成初始化循环。
    from . import sect_tasks
    sect_tasks.leave(db, account, _now(now), deleted=deleted)


def leave(store: CharacterStore, account: str, now: Timestamp = None) -> str:
    with _write(store) as db:
        _, name, leader, *_ = _own(db, account)
        if leader == account:
            raise ValueError('宗主不能直接退出；没有其他成员时可解散宗门。')
        _before_leaving(db, account, now)
        db.execute('DELETE FROM sect_members WHERE account = ?', (account,))
        return f'你已退出「{name}」。'


def _disband(db, sect_id):
    # 委托历史不随宗门删除；AUTOINCREMENT 保证这个编号不再被复用。
    for table in ('sect_inventory', 'sect_warehouse_logs', 'sect_halls', 'sect_members'):
        db.execute(f'DELETE FROM {table} WHERE sect_id = ?', (sect_id,))
    db.execute('DELETE FROM sects WHERE id = ?', (sect_id,))


def disband(store: CharacterStore, account: str, now: Timestamp = None) -> str:
    with _write(store) as db:
        sid, name, *_ = _own(db, account, leader=True)
        if db.execute('SELECT 1 FROM sect_members WHERE sect_id = ? AND account <> ? LIMIT 1', (sid, account)).fetchone():
            raise ValueError('宗门仍有其他成员，不能解散。')
        _before_leaving(db, account, now)
        _disband(db, sid)
        return f'已解散「{name}」，宗门资金及仓库存货不退还。'


def on_character_deleted(store: CharacterStore, db: sqlite3.Connection, account: str, now: Timestamp = None) -> None:
    """销号（含强制）写事务内调用；无继任者则解散，否则最早加入者继任。"""
    _before_leaving(db, account, now, deleted=True)
    member = membership(db, account)
    if member is None:
        return
    sid, _ = member
    db.execute('DELETE FROM sect_members WHERE account = ?', (account,))
    leader = db.execute('SELECT leader FROM sects WHERE id = ?', (sid,)).fetchone()[0]
    if account != leader:
        return
    successor = db.execute('SELECT m.account FROM sect_members m JOIN characters c ON c.account = m.account '
                           'WHERE m.sect_id = ? ORDER BY m.joined_order LIMIT 1', (sid,)).fetchone()
    if successor:
        db.execute('UPDATE sects SET leader = ? WHERE id = ?', (successor[0], sid))
    else:
        _disband(db, sid)


def _spend(db, sect_id, funds, cost):
    if funds < cost:
        raise ValueError(f'宗门资金不足，需要 {cost} 贡献。')
    db.execute('UPDATE sects SET funds = funds - ? WHERE id = ?', (cost, sect_id))


def upgrade(store: CharacterStore, account: str) -> str:
    with _write(store) as db:
        sid, name, _, level, funds, _ = _own(db, account, leader=True)
        cost = SECT_COST.get(level)
        if cost is None:
            raise ValueError('宗门已达最高等级。')
        _spend(db, sid, funds, cost)
        db.execute('UPDATE sects SET level = level + 1 WHERE id = ?', (sid,))
        return f'消耗 {cost} 宗门贡献，「{name}」已升至 {level + 1} 级。'


def upgrade_hall(store: CharacterStore, account: str, hall: str) -> str:
    key = _hall_key(hall)
    with _write(store) as db:
        sid, _, _, cap, funds, _ = _own(db, account, leader=True)
        row = db.execute('SELECT level FROM sect_halls WHERE sect_id = ? AND hall = ?', (sid, key)).fetchone()
        level = row[0] if row else 0
        if level == 3:
            raise ValueError('分堂已达最高等级。')
        if level >= cap:
            raise ValueError('分堂等级不能超过宗门等级，请先升级宗门。')
        _spend(db, sid, funds, HALL_COST[level])
        db.execute('INSERT INTO sect_halls (sect_id, hall, level) VALUES (?, ?, ?) '
                   'ON CONFLICT(sect_id, hall) DO UPDATE SET level = excluded.level', (sid, key, level + 1))
        return f'{HALL_NAMES[key]}已升至 {level + 1} 级（+{2 * (level + 1)}%）。'


def _item_id(entry):
    # 商会编号不复用；其余用图鉴的稳定标识（而非显示名/当前库存索引）。
    return f'shop:{entry.number}' if entry.number else f'item:{entry.identifier}'


_ITEMS = {_item_id(entry): entry for entry in item_guide._ENTRIES if entry.category in _BAG and entry.sources}


def _item(selector):
    key = item_guide._selector(selector)
    entry = _ITEMS.get(key) or item_guide._BY_SELECTOR.get(key)
    if entry is None or _ITEMS.get(_item_id(entry)) is not entry:
        raise ValueError('仓库仅接受图鉴中的材料、种子和丹药（不收灵石、装备或秘籍）。')
    return _item_id(entry), entry


def _occupied(quantity):
    return (quantity + STACK_LIMIT - 1) // STACK_LIMIT


def _warehouse_log(db, sid, actor, action, item_id, amount, now):
    db.execute('INSERT INTO sect_warehouse_logs (sect_id, actor, happened_at, action, item_id, amount) '
               'VALUES (?, ?, ?, ?, ?, ?)', (sid, _identity(actor)[1], _now(now), action, item_id, amount))


def _transfer(store, account, item, amount, *, deposit_to_sect, now):
    if type(amount) is not int or not 1 <= amount <= STACK_LIMIT:
        raise ValueError(f'每次存取数量须为 1～{STACK_LIMIT} 的整数。')
    item_id, entry = _item(item)
    with _write(store) as db:
        sid, _, _, _, _, limit = _own(db, account)
        player = store._load(db, account)
        bag = player.stacks.setdefault(_BAG[entry.category], {})
        bag_key = entry.name
        bag_count = bag.get(bag_key, 0)
        row = db.execute('SELECT quantity FROM sect_inventory WHERE sect_id = ? AND item_id = ?',
                         (sid, item_id)).fetchone()
        stored = row[0] if row else 0
        if deposit_to_sect:
            if bag_count < amount:
                raise ValueError('背包物品数量不足。')
            remaining, new_count, action = bag_count - amount, stored + amount, 'deposit'
            occupied = db.execute('SELECT COALESCE(SUM((quantity + ?) / ?), 0) '
                                  'FROM sect_inventory WHERE sect_id = ?',
                                  (STACK_LIMIT - 1, STACK_LIMIT, sid)).fetchone()[0]
            if occupied - _occupied(stored) + _occupied(new_count) > limit:
                raise ValueError('宗门仓库格数不足。')
        else:
            if stored < amount:
                raise ValueError('宗门仓库中该物品数量不足。')
            remaining, new_count, action = bag_count + amount, stored - amount, 'withdraw'
        if remaining:
            bag[bag_key] = remaining
        else:
            bag.pop(bag_key, None)
        if new_count:
            db.execute('INSERT INTO sect_inventory (sect_id, item_id, quantity) VALUES (?, ?, ?) '
                       'ON CONFLICT(sect_id, item_id) DO UPDATE SET quantity = excluded.quantity',
                       (sid, item_id, new_count))
        else:
            db.execute('DELETE FROM sect_inventory WHERE sect_id = ? AND item_id = ?', (sid, item_id))
        _save(store, db, account, player)
        _warehouse_log(db, sid, account, action, item_id, amount, now)
        return f'{"存入" if deposit_to_sect else "取出"} {entry.name} ×{amount}，本宗库存 ×{new_count}。'


def deposit(store: CharacterStore, account: str, item: str, amount: int, now: Timestamp = None) -> str:
    return _transfer(store, account, item, amount, deposit_to_sect=True, now=now)


def withdraw(store: CharacterStore, account: str, item: str, amount: int, now: Timestamp = None) -> str:
    return _transfer(store, account, item, amount, deposit_to_sect=False, now=now)


def expand(store: CharacterStore, account: str, now: Timestamp = None) -> str:
    with _write(store) as db:
        sid, _, _, _, funds, slots = _own(db, account, leader=True)
        cost = _EXPANSION_COST.get(slots)
        if cost is None:
            raise ValueError('宗门仓库已达最大容量。')
        _spend(db, sid, funds, cost)
        db.execute('UPDATE sects SET slots = slots + 4 WHERE id = ?', (sid,))
        _warehouse_log(db, sid, account, 'expand', None, 4, now)
        return f'消耗 {cost} 宗门贡献，仓库已扩至 {slots + 4} 格。'


def _display_item(item_id):
    entry = _ITEMS.get(item_id)
    return entry.name if entry else item_id


def warehouse(store: CharacterStore, account: str) -> str:
    with store._connection() as db:
        db.execute('BEGIN')
        sid, name, _, _, _, slots = _own(db, account)
        rows = db.execute('SELECT item_id, quantity FROM sect_inventory WHERE sect_id = ? ORDER BY item_id',
                          (sid,)).fetchall()
        used = sum(_occupied(count) for _, count in rows)
        lines = [f'「{name}」共享仓库｜{used}/{slots} 格｜每格至多 {STACK_LIMIT} 件']
        lines.extend(f'{_display_item(item)}（{item}）×{count}｜{_occupied(count)} 格' for item, count in rows)
        return '\n'.join(lines if rows else [*lines, '仓库为空。'])


def logs(store: CharacterStore, account: str, before: int | str | None = None) -> str:
    """对宗门成员公开存取与扩容流水，可传入 before 从记录编号向前翻页。"""
    if before is not None:
        before = _positive_id(before)
    with store._connection() as db:
        db.execute('BEGIN')
        sid, name, *_ = _own(db, account)
        rows = db.execute('SELECT id, actor, happened_at, action, item_id, amount FROM sect_warehouse_logs '
                          'WHERE sect_id = ? AND (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?',
                          (sid, before, before, _LOG_LIMIT + 1)).fetchall()
        lines = [f'「{name}」仓库流水（UTC）']
        for number, actor, at, action, item, amount in rows[:_LOG_LIMIT]:
            date = datetime.fromtimestamp(at, timezone.utc)
            detail = f'扩容 +{amount} 格' if action == 'expand' else (
                f'{"存入" if action == "deposit" else "取出"} {_display_item(item)} ×{amount}')
            lines.append(f'#{number} {date:%Y-%m-%d %H:%M:%S}｜QQ {actor}｜{detail}')
        if len(rows) > _LOG_LIMIT:
            lines.append(f'还有更早记录，可发送「仓库流水 {rows[_LOG_LIMIT - 1][0]}」向前翻页。')
        return '\n'.join(lines if rows else [*lines, '没有流水记录。'])
