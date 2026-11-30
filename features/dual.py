"""同适配器、自愿的双修与道侣；扣费、冷却、锁定收益和状态均由 SQLite 事务保护。"""
from __future__ import annotations

import json
import math
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterator

from . import progression, sect
from .character import Character, XP_PER_RETREAT_MINUTE, display_dao, format_xp, specialties

if TYPE_CHECKING:
    import sqlite3

    from ..storage import CharacterStore

DURATION_MINUTES = (30, 60, 90, 120)
DEFAULT_DURATION_MINUTES = DURATION_MINUTES[-1]
DURATION_SECONDS = DEFAULT_DURATION_MINUTES * 60
INVITE_SECONDS = 10 * 60
COOLDOWN_SECONDS = 6 * 3600
PARTNER_THUNDER_COOLDOWN_SECONDS = 60
FEE_PER_30_MINUTES = 750
_LEGACY_DURATION_SECONDS = 30 * 60
_LEGACY_REWARD_XP = 30 * XP_PER_RETREAT_MINUTE * 110 // 100
Clock = float | Callable[[], float]
_MAX_ID = (1 << 63) - 1


@dataclass(frozen=True)
class DualQuote:
    number: int
    minutes: int
    fee_per_person: int

    @property
    def text(self) -> str:
        return _price_text(self.minutes, self.fee_per_person)


def init(db: sqlite3.Connection) -> None:
    """初始化或升级业务表，不提交调用方事务。旧已启动会话保留原到期和奖励。"""
    db.execute('''CREATE TABLE IF NOT EXISTS dual_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inviter TEXT NOT NULL, invitee TEXT NOT NULL, expires_at REAL NOT NULL,
        ends_at INTEGER, state TEXT NOT NULL CHECK (state IN ('pending', 'active', 'completed', 'cancelled')),
        minutes INTEGER NOT NULL, fee_per_person INTEGER NOT NULL, reward_xp INTEGER,
        CHECK (inviter <> invitee))''')
    db.execute('''CREATE TABLE IF NOT EXISTS dual_cooldowns (
        account TEXT PRIMARY KEY NOT NULL, ready_at REAL NOT NULL)''')
    columns = {row[1] for row in db.execute('PRAGMA table_info(dual_sessions)')}
    if 'reward_xp' not in columns:
        db.execute('ALTER TABLE dual_sessions ADD COLUMN minutes INTEGER NOT NULL DEFAULT 30')
        db.execute('ALTER TABLE dual_sessions ADD COLUMN fee_per_person INTEGER NOT NULL DEFAULT 0')
        db.execute('ALTER TABLE dual_sessions ADD COLUMN reward_xp INTEGER')
        db.execute('UPDATE dual_sessions SET reward_xp = ? WHERE ends_at IS NOT NULL', (_LEGACY_REWARD_XP,))
        db.execute('''INSERT INTO dual_cooldowns (account, ready_at)
            SELECT account, MAX(ends_at) - ? + ? FROM (
                SELECT inviter AS account, ends_at FROM dual_sessions WHERE ends_at IS NOT NULL
                UNION ALL SELECT invitee, ends_at FROM dual_sessions WHERE ends_at IS NOT NULL
            ) GROUP BY account''', (_LEGACY_DURATION_SECONDS, COOLDOWN_SECONDS))
        # 旧邀请没有收费同意，无法转换为新的合欢阁订单。
        db.execute("DELETE FROM dual_sessions WHERE state = 'pending'")
    db.execute('CREATE INDEX IF NOT EXISTS dual_by_inviter ON dual_sessions (inviter, state)')
    db.execute('CREATE INDEX IF NOT EXISTS dual_by_invitee ON dual_sessions (invitee, state)')
    db.execute('CREATE INDEX IF NOT EXISTS dual_due ON dual_sessions (state, ends_at)')
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS dual_pending_pair ON dual_sessions (inviter, invitee) "
               "WHERE state = 'pending'")
    db.execute('''CREATE TABLE IF NOT EXISTS dual_active (
        account TEXT PRIMARY KEY NOT NULL, session_id INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS dual_active_session ON dual_active (session_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS dual_partners (
        account TEXT PRIMARY KEY NOT NULL, partner TEXT NOT NULL UNIQUE, CHECK (account <> partner))''')
    db.execute('''CREATE TABLE IF NOT EXISTS dual_partner_invites (
        id INTEGER PRIMARY KEY AUTOINCREMENT, inviter TEXT NOT NULL, invitee TEXT NOT NULL,
        expires_at REAL NOT NULL, UNIQUE (inviter, invitee), CHECK (inviter <> invitee))''')
    db.execute('CREATE INDEX IF NOT EXISTS dual_partner_invite_target ON dual_partner_invites (invitee)')
    db.execute('''CREATE TABLE IF NOT EXISTS dual_partner_thunder (
        account TEXT PRIMARY KEY NOT NULL, ready_at REAL NOT NULL)''')


@contextmanager
def _write(store: CharacterStore) -> Iterator[sqlite3.Connection]:
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        yield db


def _timestamp(now: Clock) -> float:
    value = now() if callable(now) else now
    if not math.isfinite(value):
        raise ValueError('双修时间无效。')
    return value


def _qq(value: str) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 20 and value.isascii() and value.isdecimal() and value[0] != '0'


def _identity(account: str) -> tuple[str, str]:
    try:
        identity = json.loads(account)
    except (TypeError, ValueError):
        identity = None
    if not (isinstance(identity, list) and len(identity) == 2 and isinstance(identity[0], str)
            and identity[0] and _qq(identity[1]) and json.dumps(identity) == account):
        raise ValueError('双修仅支持当前 QQ 适配器的账号。')
    return identity[0], identity[1]


def _target(account: str, target_qq: str) -> str:
    scope, sender = _identity(account)
    target_qq = target_qq.strip() if isinstance(target_qq, str) else target_qq
    if not _qq(target_qq):
        raise ValueError('请输入有效的 QQ 号。')
    if target_qq == sender:
        raise ValueError('不能邀请自己。')
    return json.dumps([scope, target_qq])


def _number(value: int | str, *, kind: str = '双修') -> int:
    if isinstance(value, str):
        value = value.strip()
        if 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
            value = int(value)
    if type(value) is not int or not 0 < value <= _MAX_ID:
        raise ValueError(f'请输入有效的{kind}编号。')
    return value


def _exists(db: sqlite3.Connection, account: str) -> bool:
    return db.execute('SELECT 1 FROM characters WHERE account = ?', (account,)).fetchone() is not None


def is_active(db: sqlite3.Connection, account: str, *, now: float | None = None) -> bool:
    """待接受不占用。传入 now 时，已到期但尚未补发的局不拦玩法；此函数不发奖。"""
    if now is None:
        return db.execute('SELECT 1 FROM dual_active WHERE account = ?', (account,)).fetchone() is not None
    return db.execute('''SELECT 1 FROM dual_active AS a JOIN dual_sessions AS s ON a.session_id = s.id
        WHERE a.account = ? AND s.ends_at > ?''', (account, now)).fetchone() is not None


def _finish(db: sqlite3.Connection, number: int, state: str) -> None:
    db.execute('UPDATE dual_sessions SET state = ? WHERE id = ?', (state, number))
    db.execute('DELETE FROM dual_active WHERE session_id = ?', (number,))


def _save(store: CharacterStore, db: sqlite3.Connection, account: str, player: Character) -> None:
    saved = db.execute('UPDATE characters SET payload = ? WHERE account = ?', (store._encode(player), account))
    if saved.rowcount != 1:
        raise RuntimeError('双修角色记录写入失败。')


def _pay(store: CharacterStore, db: sqlite3.Connection, number: int, first: str, second: str, reward_xp: int) -> bool:
    if not (_exists(db, first) and _exists(db, second)):
        # 正常销号会先调用清理钩子。若记录不一致，也绝不单边发奖或永久占用。
        _finish(db, number, 'cancelled')
        return False
    for account in (first, second):
        player = store._load(db, account)
        player.cultivation += reward_xp
        _save(store, db, account, player)
    _finish(db, number, 'completed')
    return True


def settle_in_transaction(store: CharacterStore, db: sqlite3.Connection, now: Clock, *,
                          account: str | None = None) -> int:
    """补发已到期双修并释放双方。调用方须持有 BEGIN IMMEDIATE，且在加载角色快照前调用。"""
    if not db.in_transaction:
        raise RuntimeError('双修结算须在调用方的写事务内执行。')
    timestamp = _timestamp(now)
    if account is None:
        rows = db.execute("SELECT id, inviter, invitee, reward_xp FROM dual_sessions "
                          "WHERE state = 'active' AND ends_at <= ? ORDER BY ends_at, id", (timestamp,)).fetchall()
        db.execute("DELETE FROM dual_sessions WHERE state = 'pending' AND expires_at <= ?", (timestamp,))
        db.execute('DELETE FROM dual_partner_invites WHERE expires_at <= ?', (timestamp,))
    else:
        rows = db.execute('''SELECT s.id, s.inviter, s.invitee, s.reward_xp FROM dual_active AS a
            JOIN dual_sessions AS s ON a.session_id = s.id WHERE a.account = ? AND s.ends_at <= ?''',
                          (account, timestamp)).fetchall()
    return sum(_pay(store, db, *row) for row in rows)


def settle(store: CharacterStore, now: Clock) -> int:
    """后台可重复调用；返回本次成功结算的局数，不依赖通知是否送达。"""
    with _write(store) as db:
        return settle_in_transaction(store, db, now)


def on_character_deleted(db: sqlite3.Connection, account: str) -> None:
    """实际销号前在同一写事务中调用；如要保留已到期的奖励，应先结算该账号。"""
    active = db.execute('SELECT session_id FROM dual_active WHERE account = ?', (account,)).fetchone()
    if active is not None:
        _finish(db, active[0], 'cancelled')
    db.execute("DELETE FROM dual_sessions WHERE state = 'pending' AND (inviter = ? OR invitee = ?)", (account, account))
    db.execute('DELETE FROM dual_partner_invites WHERE inviter = ? OR invitee = ?', (account, account))
    db.execute('DELETE FROM dual_partners WHERE account = ? OR partner = ?', (account, account))
    # 冷却绑定账号而非角色，销号不得重置双方冷却。


def _minutes(value: int | str) -> int:
    if isinstance(value, str) and value.strip() in ('30', '60', '90', '120'):
        value = int(value)
    if type(value) is not int or value not in DURATION_MINUTES:
        raise ValueError('双修时长仅可选 30、60、90 或 120 分钟，默认 120 分钟。')
    return value


def _partner(db: sqlite3.Connection, account: str) -> str | None:
    row = db.execute('SELECT partner FROM dual_partners WHERE account = ?', (account,)).fetchone()
    return row[0] if row else None


def partner_display(store: CharacterStore, db: sqlite3.Connection, account: str) -> str | None:
    """在调用方的读取事务内查询道侣姓名和道号，不显示账号。"""
    row = db.execute('''SELECT c.payload FROM dual_partners AS p
        JOIN characters AS c ON c.account = p.partner WHERE p.account = ?''', (account,)).fetchone()
    if row is None:
        return None
    player = store._decode(row[0])
    return f'姓名：{player.name}｜道号：{display_dao(player)}'


def _fee(db: sqlite3.Connection, account: str, target: str, minutes: int) -> int:
    return 0 if _partner(db, account) == target else minutes // 30 * FEE_PER_30_MINUTES


def _price_text(minutes: int, fee: int) -> str:
    if fee == 0:
        return f'{minutes} 分钟｜道侣免费'
    return f'{minutes} 分钟｜合欢阁每人 {fee} 灵石，合计 {2 * fee} 灵石（接受时扣费）'


def _require_target(db: sqlite3.Connection, target: str) -> None:
    if not _exists(db, target):
        raise ValueError('此 QQ 在当前适配器尚未建号。')


def quote(store: CharacterStore, account: str, target_qq: str, *, minutes: int | str = DEFAULT_DURATION_MINUTES) -> str:
    """只查询费用，不发送邀请也不扣费。"""
    target = _target(account, target_qq)
    duration = _minutes(minutes)
    with store._connection() as db:
        db.execute('BEGIN')
        store._load(db, account)
        _require_target(db, target)
        return _price_text(duration, _fee(db, account, target, duration))


def invite_quote(store: CharacterStore, account: str, target_qq: str, now: Clock, *,
                 minutes: int | str = DEFAULT_DURATION_MINUTES) -> DualQuote:
    """同适配器号发出十分钟的邀请和报价；不占玩法状态，不扣费。"""
    target = _target(account, target_qq)
    duration = _minutes(minutes)
    with _write(store) as db:
        timestamp = _timestamp(now)
        store._load(db, account)
        _require_target(db, target)
        fee = _fee(db, account, target, duration)
        pending = db.execute("SELECT id, expires_at, minutes, fee_per_person FROM dual_sessions WHERE state = 'pending' "
                             'AND inviter = ? AND invitee = ?', (account, target)).fetchone()
        if pending is not None:
            number, expires_at, old_duration, old_fee = pending
            if expires_at > timestamp and (old_duration, old_fee) == (duration, fee):
                return DualQuote(number, duration, fee)
            db.execute('DELETE FROM dual_sessions WHERE id = ?', (number,))
        number = db.execute('''INSERT INTO dual_sessions (inviter, invitee, expires_at, state, minutes, fee_per_person)
            VALUES (?, ?, ?, 'pending', ?, ?)''', (account, target, timestamp + INVITE_SECONDS, duration, fee)).lastrowid
        return DualQuote(number, duration, fee)


def invite(store: CharacterStore, account: str, target_qq: str, now: Clock, *,
           minutes: int | str = DEFAULT_DURATION_MINUTES) -> int:
    return invite_quote(store, account, target_qq, now, minutes=minutes).number


def _cooldown(db: sqlite3.Connection, account: str, timestamp: float) -> int:
    row = db.execute('SELECT ready_at FROM dual_cooldowns WHERE account = ?', (account,)).fetchone()
    return max(0, math.ceil(row[0] - timestamp)) if row else 0


def _time_text(seconds: int) -> str:
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return (f'{hours} 小时 ' if hours else '') + f'{minutes} 分 {seconds} 秒'


def _require_available(db: sqlite3.Connection, account: str, player: Character, timestamp: float) -> None:
    if player.retreat_since is not None:
        raise ValueError(f'{player.name}尚在闭关，不能开始双修。')
    if player.adventure_route is not None:
        raise ValueError(f'{player.name}尚在历练，不能开始双修。')
    if player.secret_run is not None:
        raise ValueError(f'{player.name}尚在秘境，不能开始双修。')
    has_team_table = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                "AND name = 'secret_team_members'").fetchone() is not None
    if player.team_id is not None or (has_team_table and db.execute(
            'SELECT 1 FROM secret_team_members WHERE account = ?', (account,)).fetchone() is not None):
        raise ValueError(f'{player.name}尚在组队，不能开始双修。')
    if is_active(db, account):
        raise ValueError(f'{player.name}正在双修，不能开始新的双修。')
    remaining = _cooldown(db, account, timestamp)
    if remaining:
        raise ValueError(f'{player.name}双修冷却中，还需 {_time_text(remaining)}。')


def _reward(db: sqlite3.Connection, members: list[tuple[str, Character]], minutes: int) -> int:
    total_rate = sum(progression.retreat_rate(player, sect_bonus=sect.bonus(db, key, 'retreat'))
                     for key, player in members)
    water = sum(specialties(player.root).get('双修收益', 0) for _, player in members)
    # 百分位定点：先对整场做乘法，最后仅舍弃不足 0.01 修为的余数。
    return minutes * total_rate * 11 * (100 + water) // (2 * 10 * 100)


def accept(store: CharacterStore, account: str, id: int | str, now: Clock) -> int:
    """仅受邀者可接受；一并锁定收益、扣费并启动双方冷却。返回整秒到期时间。"""
    _identity(account)
    number = _number(id)
    with _write(store) as db:
        timestamp = _timestamp(now)
        pending = db.execute("SELECT inviter, minutes, fee_per_person FROM dual_sessions WHERE id = ? AND invitee = ? "
                             "AND state = 'pending' AND expires_at > ?", (number, account, timestamp)).fetchone()
        if pending is None:
            raise ValueError('没有此编号的有效双修邀请。')
        inviter, minutes, fee = pending
        pair = (inviter, account)
        if _fee(db, inviter, account, minutes) != fee:
            raise ValueError('房价或道侣关系有变，原报价失效。请重新邀请，分文未扣。')
        for member in pair:
            settle_in_transaction(store, db, timestamp, account=member)
        members = [(member, store._load(db, member)) for member in pair]
        for member, player in members:
            _require_available(db, member, player, timestamp)
            if player.stacks.get('灵石', {}).get('灵石', 0) < fee:
                raise ValueError(f'{player.name}灵石不足，合欢阁需要每人 {fee} 灵石，双方均未扣费。')
        reward_xp = _reward(db, members, minutes)
        if fee:
            for member, player in members:
                player.stacks['灵石']['灵石'] -= fee
                _save(store, db, member, player)
        ends_at = math.ceil(timestamp) + minutes * 60
        db.execute("UPDATE dual_sessions SET state = 'active', ends_at = ?, reward_xp = ? WHERE id = ?",
                   (ends_at, reward_xp, number))
        db.executemany('INSERT INTO dual_active (account, session_id) VALUES (?, ?)',
                       ((member, number) for member in pair))
        db.executemany('INSERT INTO dual_cooldowns (account, ready_at) VALUES (?, ?) '
                       'ON CONFLICT(account) DO UPDATE SET ready_at = excluded.ready_at',
                       ((member, timestamp + COOLDOWN_SECONDS) for member in pair))
        db.execute("DELETE FROM dual_sessions WHERE state = 'pending' AND "
                   '(inviter IN (?, ?) OR invitee IN (?, ?))', (*pair, *pair))
        return ends_at


def decline(store: CharacterStore, account: str, id: int | str, now: Clock) -> None:
    """仅受邀者可拒绝未到期邀请；不扣次数。"""
    _identity(account)
    number = _number(id)
    with _write(store) as db:
        timestamp = _timestamp(now)
        removed = db.execute("DELETE FROM dual_sessions WHERE id = ? AND invitee = ? AND state = 'pending' "
                             'AND expires_at > ?', (number, account, timestamp))
        if removed.rowcount != 1:
            raise ValueError('没有此编号的有效双修邀请。')


def cancel(store: CharacterStore, account: str, now: Clock, *, id: int | str | None = None) -> str:
    """任一方可在到期前取消；带编号也可撤回自己发出的未到期邀请。"""
    _identity(account)
    number = _number(id) if id is not None else None
    with _write(store) as db:
        timestamp = _timestamp(now)
        store._load(db, account)
        if number is None:
            active = db.execute('SELECT session_id FROM dual_active WHERE account = ?', (account,)).fetchone()
            if active is None:
                return '当前没有进行中的双修；撤回邀请请发送「取消双修 <编号>」。'
            number = active[0]
        row = db.execute('SELECT inviter, invitee, state, expires_at, ends_at, reward_xp FROM dual_sessions '
                         'WHERE id = ? AND (inviter = ? OR invitee = ?)', (number, account, account)).fetchone()
        if row is not None:
            inviter, invitee, state, expires_at, ends_at, reward_xp = row
            if state == 'pending' and inviter == account and timestamp < expires_at:
                db.execute('DELETE FROM dual_sessions WHERE id = ?', (number,))
                return f'已撤回双修邀请 #{number}。'
            if state == 'active':
                if timestamp < ends_at:
                    _finish(db, number, 'cancelled')
                    return f'已取消双修 #{number}，双方无奖励，费用不退、冷却不重置。'
                if _pay(store, db, number, inviter, invitee, reward_xp):
                    state = 'completed'
                else:
                    state = 'cancelled'
            if state == 'completed':
                return f'双修 #{number} 已完成，双方各得修为 +{format_xp(reward_xp)}，无法取消。'
            if state == 'cancelled':
                return f'双修 #{number} 已取消。'
        raise ValueError('没有此编号的可取消双修或可撤回邀请。')


def partner_invite(store: CharacterStore, account: str, target_qq: str, now: Clock) -> int | str:
    """返回十分钟道侣邀请的编号，或已婚发起者的天雷／冷却文案。"""
    target = _target(account, target_qq)
    with _write(store) as db:
        timestamp = _timestamp(now)
        player = store._load(db, account)
        _require_target(db, target)
        blocked = _check_partner_attempt(store, db, account, player, target, timestamp)
        if blocked is not None:
            return blocked
        pending = db.execute('SELECT id, expires_at FROM dual_partner_invites WHERE inviter = ? AND invitee = ?',
                             (account, target)).fetchone()
        if pending is not None:
            number, expires_at = pending
            if expires_at > timestamp:
                return number
            db.execute('DELETE FROM dual_partner_invites WHERE id = ?', (number,))
        return db.execute('INSERT INTO dual_partner_invites (inviter, invitee, expires_at) VALUES (?, ?, ?)',
                          (account, target, timestamp + INVITE_SECONDS)).lastrowid


def _check_partner_attempt(store: CharacterStore, db: sqlite3.Connection, account: str, player: Character,
                           target: str, timestamp: float) -> str | None:
    """只检查已验证的道侣请求；主动方已有另一位道侣时拦截并就地结算。"""
    partner = _partner(db, account)
    if partner == target:
        raise ValueError('你们已是道侣，无需再次结缘。')
    if partner is None:
        if _partner(db, target) is not None:
            raise ValueError('对方已有道侣，每人最多一位。')
        return None

    row = db.execute('SELECT ready_at FROM dual_partner_thunder WHERE account = ?', (account,)).fetchone()
    if row is not None and row[0] > timestamp:
        return '你已有道侣，天雷冷却中；本次未结缘，也未扣修为。'

    # 修为以百分位定点保存，只舍去不足 0.01 的扣减；不触发任何战斗或死亡逻辑。
    loss = max(0, player.cultivation // 10)
    if loss:
        player.cultivation -= loss
        _save(store, db, account, player)
    db.execute('INSERT INTO dual_partner_thunder (account, ready_at) VALUES (?, ?) '
               'ON CONFLICT(account) DO UPDATE SET ready_at = excluded.ready_at',
               (account, timestamp + PARTNER_THUNDER_COOLDOWN_SECONDS))
    return f'你已有道侣却另求姻缘，天打雷劈！修为 -{format_xp(loss)}，原道侣关系不变。'


def partner_accept(store: CharacterStore, account: str, id: int | str, now: Clock) -> str:
    """接受有效的道侣邀请；返回成功文案或已婚接收者的天雷／冷却文案。"""
    scope, _ = _identity(account)
    number = _number(id, kind='道侣邀请')
    with _write(store) as db:
        timestamp = _timestamp(now)
        pending = db.execute('SELECT inviter FROM dual_partner_invites WHERE id = ? AND invitee = ? AND expires_at > ?',
                             (number, account, timestamp)).fetchone()
        if pending is None:
            raise ValueError('没有此编号的有效道侣邀请。')
        inviter = pending[0]
        inviter_scope, inviter_qq = _identity(inviter)
        if inviter_scope != scope:
            raise ValueError('没有此编号的有效道侣邀请。')
        player = store._load(db, account)
        _require_target(db, inviter)
        blocked = _check_partner_attempt(store, db, account, player, inviter, timestamp)
        if blocked is not None:
            db.execute('DELETE FROM dual_partner_invites WHERE id = ?', (number,))
            return blocked
        db.executemany('INSERT INTO dual_partners (account, partner) VALUES (?, ?)',
                       ((account, inviter), (inviter, account)))
        # 清掉双方互发的邀请，保留涉及第三人的旧邀请供接受时按最新关系校验。
        db.execute('DELETE FROM dual_partner_invites WHERE id = ? OR (inviter = ? AND invitee = ?)',
                   (number, account, inviter))
        return f'已与 QQ {inviter_qq} 结为道侣，彼此双修免费。'


def partner_decline(store: CharacterStore, account: str, id: int | str, now: Clock) -> None:
    _identity(account)
    number = _number(id, kind='道侣邀请')
    with _write(store) as db:
        timestamp = _timestamp(now)
        removed = db.execute('DELETE FROM dual_partner_invites WHERE id = ? AND invitee = ? AND expires_at > ?',
                             (number, account, timestamp))
        if removed.rowcount != 1:
            raise ValueError('没有此编号的有效道侣邀请。')


def partner_release(store: CharacterStore, account: str) -> str:
    _identity(account)
    with _write(store) as db:
        store._load(db, account)
        partner = _partner(db, account)
        if partner is None:
            raise ValueError('当前没有道侣。')
        db.execute('DELETE FROM dual_partners WHERE account IN (?, ?)', (account, partner))
        return f'已解除与 QQ {_identity(partner)[1]} 的道侣关系，不影响已开始的双修。'


def status(store: CharacterStore, account: str, now: Clock) -> str:
    """先补发此账号到期奖励，再显示进行状态、最新结果及有效邀请。"""
    _identity(account)
    with _write(store) as db:
        timestamp = _timestamp(now)
        store._load(db, account)
        settle_in_transaction(store, db, timestamp, account=account)
        active = db.execute('''SELECT s.id, s.inviter, s.invitee, s.ends_at, s.reward_xp FROM dual_active AS a
            JOIN dual_sessions AS s ON a.session_id = s.id WHERE a.account = ?''', (account,)).fetchone()
        if active is not None:
            number, inviter, invitee, ends_at, reward = active
            other = _identity(invitee if account == inviter else inviter)[1]
            remaining = _time_text(math.ceil(ends_at - timestamp))
            text = [f'双修 #{number} 进行中｜同修 QQ {other}｜剩余 {remaining}｜完成后双方各得修为 +{format_xp(reward)}。'
                    '可发送「取消双修」，取消无奖励，费用不退、冷却不重置。']
        else:
            text = ['当前没有进行中的双修。发送「双修 <QQ> [分钟]」邀请（30/60/90/120 分钟，默认 120）。']
            last = db.execute("SELECT id, state, reward_xp FROM dual_sessions WHERE state IN ('completed', 'cancelled') "
                              'AND (inviter = ? OR invitee = ?) ORDER BY ends_at DESC, id DESC LIMIT 1',
                              (account, account)).fetchone()
            if last is not None:
                number, state, reward = last
                result = f'已完成，修为 +{format_xp(reward)}' if state == 'completed' else '已取消，无奖励'
                text.append(f'上次双修 #{number}：{result}。')
        cooldown = _cooldown(db, account, timestamp)
        if cooldown:
            text.append(f'双修冷却剩余 {_time_text(cooldown)}（从开局起算 6 小时）。')
        partner = _partner(db, account)
        if partner is None:
            text.append('当前无道侣。发送「结为道侣 <QQ>」邀请，须对方同意。')
        else:
            text.append(f'道侣 QQ {_identity(partner)[1]}｜彼此双修免费｜可发送「解除道侣」。')
        for number, inviter, invitee, minutes, fee in db.execute(
                "SELECT id, inviter, invitee, minutes, fee_per_person FROM dual_sessions WHERE state = 'pending' "
                'AND expires_at > ? AND (inviter = ? OR invitee = ?) ORDER BY id', (timestamp, account, account)):
            price = _price_text(minutes, fee) if _fee(db, inviter, invitee, minutes) == fee else '原报价已失效，请重新邀请'
            if invitee == account:
                text.append(f'收到 QQ {_identity(inviter)[1]} 的双修邀请 #{number}（{price}）：'
                            f'「接受双修 {number}」或「拒绝双修 {number}」。')
            else:
                text.append(f'已向 QQ {_identity(invitee)[1]} 发出双修邀请 #{number}（{price}）：'
                            f'「取消双修 {number}」可撤回。')
        for number, inviter, invitee in db.execute('SELECT id, inviter, invitee FROM dual_partner_invites '
                                                  'WHERE expires_at > ? AND (inviter = ? OR invitee = ?) ORDER BY id',
                                                  (timestamp, account, account)):
            if invitee == account:
                text.append(f'收到 QQ {_identity(inviter)[1]} 的道侣邀请 #{number}：'
                            f'「接受道侣 {number}」或「拒绝道侣 {number}」。')
            else:
                text.append(f'已向 QQ {_identity(invitee)[1]} 发出道侣邀请 #{number}。')
        return '\n'.join(text)
