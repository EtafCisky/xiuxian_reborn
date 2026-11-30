"""同适配器组队秘境：队伍进度、成员快照和角色变化在同一事务内提交。"""
from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from time import time
from typing import TYPE_CHECKING, Callable

from . import combat, fragments, secret, trials

if TYPE_CHECKING:
    import sqlite3

    from ..storage import CharacterStore
    from .character import Character


MAX_MEMBERS = 3
Clock = int | float | Callable[[], float]
_MAX_TEAM_ID = (1 << 63) - 1


@dataclass
class _Team:
    id: int
    scope: str
    leader: str
    run: dict | None


@dataclass(frozen=True)
class InvitationBatch:
    team_id: int
    invited: tuple[str, ...]
    skipped: tuple[str, ...]
    created: bool

    def message(self) -> str:
        action = '已创建队伍' if self.created else '队伍'
        text = (f'{action} #{self.team_id}，已记录 {len(self.invited)} 位队友的邀请。'
                f'被邀请者直接发送「/同意 {self.team_id}」入队。')
        return text + ('\n未邀请：' + '；'.join(self.skipped) if self.skipped else '')


def _account(scope: str, account: str) -> str:
    try:
        identity = json.loads(account)
    except (TypeError, ValueError):
        identity = None
    if not (isinstance(scope, str) and scope and isinstance(identity, list) and len(identity) == 2
            and identity[0] == scope and isinstance(identity[1], str) and identity[1]):
        raise ValueError('账号不属于当前适配器。')
    return json.dumps(identity)


def _number(value: int | str) -> int:
    if isinstance(value, str):
        value = value.strip()
        if 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
            value = int(value)
    if type(value) is not int or not 0 < value <= _MAX_TEAM_ID:
        raise ValueError('请输入有效的队号。')
    return value


def _ensure_schema(db: sqlite3.Connection) -> None:
    # 不使用 executescript，它会提前提交调用方事务。
    db.execute('''CREATE TABLE IF NOT EXISTS secret_teams (
        id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, leader TEXT NOT NULL, run TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS secret_team_members (
        account TEXT PRIMARY KEY NOT NULL, team_id INTEGER NOT NULL, snapshot TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS secret_team_members_team ON secret_team_members (team_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS secret_team_invites (
        team_id INTEGER NOT NULL, invitee TEXT NOT NULL, PRIMARY KEY (team_id, invitee))''')
    db.execute('CREATE INDEX IF NOT EXISTS secret_team_invites_inbox ON secret_team_invites (invitee)')
    db.execute('''CREATE TABLE IF NOT EXISTS secret_team_recruitment (
        team_id INTEGER PRIMARY KEY, map_key TEXT NOT NULL)''')


def _table_exists(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _initialized(db: sqlite3.Connection) -> bool:
    return _table_exists(db, 'secret_teams')


@contextmanager
def _write(store: CharacterStore):
    with store._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        _ensure_schema(db)
        yield db


def _save(store: CharacterStore, db: sqlite3.Connection, account: str, player: Character) -> None:
    db.execute('UPDATE characters SET payload = ? WHERE account = ?', (store._encode(player), account))


def _get_team(db: sqlite3.Connection, team_id: int, scope: str) -> _Team | None:
    row = db.execute('SELECT leader, run FROM secret_teams WHERE id = ? AND scope = ?',
                     (team_id, scope)).fetchone()
    return _Team(team_id, scope, row[0], json.loads(row[1]) if row[1] is not None else None) if row else None


def _require_team(store: CharacterStore, db: sqlite3.Connection, scope: str, account: str,
                  *, leader_only: bool = False) -> _Team:
    player = store._load(db, account)
    if player.team_id is None or not _initialized(db):
        raise ValueError('你当前不在队伍中。')
    team = _get_team(db, player.team_id, scope)
    if team is None or not db.execute('SELECT 1 FROM secret_team_members WHERE account = ? AND team_id = ?',
                                      (account, team.id)).fetchone():
        raise ValueError('你当前不在队伍中。')
    if leader_only and account != team.leader:
        raise ValueError('只有队长可以执行此操作。')
    return team


def _has_membership(db: sqlite3.Connection, account: str, player: Character) -> bool:
    return player.team_id is not None or db.execute(
        'SELECT 1 FROM secret_team_members WHERE account = ?', (account,)).fetchone() is not None


def _require_free(db: sqlite3.Connection, account: str, player: Character) -> None:
    if _has_membership(db, account, player):
        raise ValueError('此账号已在队伍中。')


def _require_idle(player: Character, db: sqlite3.Connection, account: str, now: float) -> None:
    from . import dual

    if dual.is_active(db, account, now=now):
        raise ValueError(f'{player.name} 正在双修，暂不能组队。')
    if player.secret_run is not None:
        raise ValueError(f'{player.name} 尚在单人秘境中。')
    if player.retreat_since is not None:
        raise ValueError(f'{player.name} 尚在闭关，请先「出关」。')
    if player.adventure_route is not None:
        raise ValueError(f'{player.name} 尚在历练途中。')


def _timestamp(now: Clock) -> float:
    return now() if callable(now) else now


def _cooldown_error(player: Character, now: float) -> str | None:
    remaining = player.secret_cooldown_until - int(now)
    if remaining > 0:
        return f'{player.name} 的秘境入场冷却还需 {secret._cooldown(remaining)}。'
    return None


def _require_cooldown_ready(player: Character, now: float) -> None:
    if error := _cooldown_error(player, now):
        raise ValueError(error)


def _withdraw_recruitment(db: sqlite3.Connection, team_id: int) -> bool:
    # 销号也会直接调用这里；旧存档可能还没有招募表。
    if not _table_exists(db, 'secret_team_recruitment'):
        return False
    return db.execute('DELETE FROM secret_team_recruitment WHERE team_id = ?', (team_id,)).rowcount > 0


def _join(store: CharacterStore, db: sqlite3.Connection, account: str, player: Character, team_id: int,
          *, fills_team: bool = False) -> None:
    db.execute('INSERT INTO secret_team_members (account, team_id) VALUES (?, ?)', (account, team_id))
    player.team_id = team_id
    _save(store, db, account, player)
    db.execute('DELETE FROM secret_team_invites WHERE invitee = ?', (account,))
    if fills_team:
        _withdraw_recruitment(db, team_id)


def _members(db: sqlite3.Connection, team: _Team) -> list[tuple[str, dict | None]]:
    # 按入队顺序站位（队长第一）；战斗引擎优先攻击首位存活对手。
    return [(account, json.loads(snapshot) if snapshot is not None else None)
            for account, snapshot in db.execute('SELECT account, snapshot FROM secret_team_members '
                                                'WHERE team_id = ? ORDER BY rowid', (team.id,))]


def _living(db: sqlite3.Connection, team: _Team) -> list[tuple[str, dict]]:
    return [(member, snap) for member, snap in _members(db, team) if snap is not None and snap['hp'] > 0]


def _detach(store: CharacterStore, db: sqlite3.Connection, team_id: int, account: str) -> None:
    player = store._load(db, account)
    if player.team_id == team_id:
        player.team_id = None
        _save(store, db, account, player)
    db.execute('DELETE FROM secret_team_members WHERE team_id = ? AND account = ?', (team_id, account))


def _disband(store: CharacterStore, db: sqlite3.Connection, team_id: int, *, deleting: str | None = None) -> None:
    for (account,) in db.execute('SELECT account FROM secret_team_members WHERE team_id = ?', (team_id,)).fetchall():
        if account != deleting:
            _detach(store, db, team_id, account)
    db.execute('DELETE FROM secret_team_members WHERE team_id = ?', (team_id,))
    db.execute('DELETE FROM secret_team_invites WHERE team_id = ?', (team_id,))
    _withdraw_recruitment(db, team_id)
    db.execute('DELETE FROM secret_teams WHERE id = ?', (team_id,))


def on_character_deleted(store: CharacterStore, db: sqlite3.Connection, account: str) -> None:
    """实际销号前、调用方同一写事务内调用；调用方负责删除该角色。"""
    if not _initialized(db):
        return
    row = db.execute('SELECT t.id, t.scope FROM secret_teams AS t JOIN secret_team_members AS m '
                     'ON m.team_id = t.id WHERE m.account = ?', (account,)).fetchone()
    if row is not None:
        team = _get_team(db, *row)
        if team.leader == account:
            _disband(store, db, team.id, deleting=account)
        else:
            _withdraw_recruitment(db, team.id)
            db.execute('DELETE FROM secret_team_members WHERE account = ?', (account,))
            if team.run is not None and not _living(db, team):
                _disband(store, db, team.id)
    db.execute('DELETE FROM secret_team_invites WHERE invitee = ?', (account,))


def _create_team(store: CharacterStore, db: sqlite3.Connection, scope: str, account: str, player: Character) -> int:
    team_id = db.execute('INSERT INTO secret_teams (scope, leader) VALUES (?, ?)', (scope, account)).lastrowid
    _join(store, db, account, player, team_id)
    return team_id


def create(store: CharacterStore, scope: str, account: str, *, now: Clock = time) -> str:
    account = _account(scope, account)
    with _write(store) as db:
        player = store._load(db, account)
        _require_free(db, account, player)
        _require_idle(player, db, account, _timestamp(now))
        team_id = _create_team(store, db, scope, account, player)
        return (f'队伍 #{team_id} 已创建（1/{MAX_MEMBERS}）。'
                '可发送「/组队 @队友」「邀请 <QQ>」或直接「组队秘境 <名称>」。')


class _InvalidInvitee(ValueError):
    pass


def _invitee(scope: str, account: str, qq: str) -> str:
    if qq == 'all':
        raise _InvalidInvitee('不能艾特全体成员。')
    if not (0 < len(qq) <= 20 and qq.isascii() and qq.isdecimal() and qq[0] != '0'):
        raise _InvalidInvitee('请输入有效的 QQ 号。')
    target = json.dumps([scope, qq])
    if target == account:
        raise _InvalidInvitee('不能邀请自己。')
    return target


def _check_invitee(store: CharacterStore, db: sqlite3.Connection, target: str, now: float) -> None:
    if not db.execute('SELECT 1 FROM characters WHERE account = ?', (target,)).fetchone():
        raise _InvalidInvitee('此 QQ 在当前适配器尚未建号。')
    player = store._load(db, target)
    if _has_membership(db, target, player):
        raise _InvalidInvitee('此账号已在队伍中。')
    if error := _cooldown_error(player, now):
        raise _InvalidInvitee(error)


def _record_invite(db: sqlite3.Connection, team_id: int, target: str) -> None:
    db.execute('INSERT INTO secret_team_invites (team_id, invitee) VALUES (?, ?) ON CONFLICT DO NOTHING',
               (team_id, target))


def invite(store: CharacterStore, scope: str, account: str, qq: str, *, now: Clock = time) -> str:
    account = _account(scope, account)
    qq = qq.strip()
    target = _invitee(scope, account, qq)
    with _write(store) as db:
        team = _require_team(store, db, scope, account, leader_only=True)
        _open_slots(db, team)
        timestamp = _timestamp(now)
        _require_cooldown_ready(store._load(db, account), timestamp)
        _check_invitee(store, db, target, timestamp)
        _record_invite(db, team.id, target)
        return f'已记录队伍 #{team.id} 的邀请；对方可直接发送「/同意 {team.id}」入队。'


def invite_many(store: CharacterStore, scope: str, account: str, qqs: tuple[str, ...],
                *, now: Clock = time) -> InvitationBatch:
    """按艾特顺序邀请，单次按当前空位截断；待同意邀请不占位。"""
    account = _account(scope, account)
    with _write(store) as db:
        player = store._load(db, account)
        timestamp = _timestamp(now)
        if player.team_id is None:
            _require_free(db, account, player)
            _require_idle(player, db, account, timestamp)
            remaining = MAX_MEMBERS - 1
            existing = None
        else:
            existing = _require_team(store, db, scope, account, leader_only=True)
            remaining = _open_slots(db, existing)
        _require_cooldown_ready(player, timestamp)
        invitees, skipped = [], []
        for qq in dict.fromkeys(qqs):
            try:
                target = _invitee(scope, account, qq)
                if len(invitees) >= remaining:
                    raise _InvalidInvitee('超过当前队伍空位。')
                _check_invitee(store, db, target, timestamp)
            except _InvalidInvitee as exc:
                skipped.append(f'{qq}：{exc}' if qq.isascii() and qq.isdecimal() and len(qq) <= 20 else str(exc))
            else:
                invitees.append((qq, target))
        if not invitees:
            raise ValueError('未发送邀请。' + ('\n' + '；'.join(skipped) if skipped else '请艾特队友。'))
        team_id = existing.id if existing else _create_team(store, db, scope, account, player)
        for _, target in invitees:
            _record_invite(db, team_id, target)
        return InvitationBatch(team_id, tuple(qq for qq, _ in invitees), tuple(skipped), existing is None)


def invitations(store: CharacterStore, scope: str, account: str) -> str:
    account = _account(scope, account)
    with store._connection() as db:
        db.execute('BEGIN')
        store._load(db, account)
        rows = db.execute('''SELECT t.id, t.leader FROM secret_team_invites AS i
            JOIN secret_teams AS t ON t.id = i.team_id
            WHERE i.invitee = ? AND t.scope = ? AND t.run IS NULL ORDER BY t.id''',
                          (account, scope)).fetchall() if _initialized(db) else []
        if not rows:
            return '暂无队伍邀请。'
        return '\n'.join(f'队伍 #{team_id}｜队长 {store._load(db, leader).name}｜发送「/同意 {team_id}」或「入队 {team_id}」。'
                         for team_id, leader in rows)


def _open_slots(db: sqlite3.Connection, team: _Team) -> int:
    if team.run is not None:
        raise ValueError('队伍已进入秘境，不能再加入成员。')
    slots = MAX_MEMBERS - db.execute('SELECT COUNT(*) FROM secret_team_members WHERE team_id = ?', (team.id,)).fetchone()[0]
    if slots <= 0:
        raise ValueError('队伍已满。')
    return slots


def accept(store: CharacterStore, scope: str, account: str, team_id: int | str, *, now: Clock = time) -> str:
    account, team_id = _account(scope, account), _number(team_id)
    with _write(store) as db:
        player = store._load(db, account)
        timestamp = _timestamp(now)
        _require_free(db, account, player)
        _require_idle(player, db, account, timestamp)
        _require_cooldown_ready(player, timestamp)
        team = _get_team(db, team_id, scope)
        if team is None or not db.execute('SELECT 1 FROM secret_team_invites WHERE team_id = ? AND invitee = ?',
                                          (team_id, account)).fetchone():
            raise ValueError('没有此队伍的有效邀请。')
        slots = _open_slots(db, team)
        _require_cooldown_ready(store._load(db, team.leader), timestamp)
        _join(store, db, account, player, team_id, fills_team=slots == 1)
        return f'已加入队伍 #{team_id}。发送「组队」查看队伍。'


def _find_map(name: str) -> secret.Secret:
    name = name.strip()
    for i, place in enumerate(secret.MAPS, 1):
        if name in (str(i), place.key, place.name):
            return place
    raise ValueError('未找到这处秘境，单发「秘境」查看名称和编号。')


def publish_recruitment(store: CharacterStore, scope: str, account: str, name: str = '', *, now: Clock = time) -> str:
    """公开招募；已有招募时更新目标，未组队的队长自动建队。"""
    account = _account(scope, account)
    place = _find_map(name.strip() or 'stone_cave')
    with _write(store) as db:
        player = store._load(db, account)
        timestamp = _timestamp(now)
        if player.team_id is None:
            _require_free(db, account, player)
            team = None
        else:
            team = _require_team(store, db, scope, account, leader_only=True)
            _open_slots(db, team)
        _require_idle(player, db, account, timestamp)
        _require_cooldown_ready(player, timestamp)
        team_id = team.id if team else _create_team(store, db, scope, account, player)
        db.execute('''INSERT INTO secret_team_recruitment (team_id, map_key) VALUES (?, ?)
            ON CONFLICT(team_id) DO UPDATE SET map_key = excluded.map_key''', (team_id, place.key))
        return f'队伍 #{team_id} 已发布招募｜目标：{place.name}。队友可发送「加入招募 {team_id}」入队。'


def list_recruitment(store: CharacterStore, scope: str, account: str) -> str:
    account = _account(scope, account)
    with store._connection() as db:
        db.execute('BEGIN')
        store._load(db, account)
        if not _table_exists(db, 'secret_team_recruitment'):
            return '当前招募板暂无公开招募。'
        rows = db.execute('''SELECT t.id, t.leader, r.map_key, COUNT(m.account)
            FROM secret_team_recruitment AS r JOIN secret_teams AS t ON t.id = r.team_id
            JOIN secret_team_members AS m ON m.team_id = t.id
            WHERE t.scope = ? AND t.run IS NULL GROUP BY t.id HAVING COUNT(m.account) < ? ORDER BY t.id''',
                          (scope, MAX_MEMBERS)).fetchall()
        if not rows:
            return '当前招募板暂无公开招募。'
        return '\n'.join(['公开招募板｜发送「加入招募 <队号>」直接加入', *(
            f'队伍 #{team_id}｜队长 {store._load(db, leader).name}｜{_find_map(map_key).name}｜{count}/{MAX_MEMBERS}'
            for team_id, leader, map_key, count in rows
        )])


def join_recruitment(store: CharacterStore, scope: str, account: str, team_id: int | str, *, now: Clock = time) -> str:
    account, team_id = _account(scope, account), _number(team_id)
    with _write(store) as db:
        player = store._load(db, account)
        timestamp = _timestamp(now)
        _require_free(db, account, player)
        _require_idle(player, db, account, timestamp)
        _require_cooldown_ready(player, timestamp)
        team = _get_team(db, team_id, scope)
        if team is None or not db.execute('SELECT 1 FROM secret_team_recruitment WHERE team_id = ?',
                                          (team_id,)).fetchone():
            raise ValueError('没有此队伍的有效公开招募。')
        slots = _open_slots(db, team)
        _require_cooldown_ready(store._load(db, team.leader), timestamp)
        _join(store, db, account, player, team_id, fills_team=slots == 1)
        return f'已加入队伍 #{team_id}。发送「组队」查看队伍。'


def cancel_recruitment(store: CharacterStore, scope: str, account: str) -> str:
    account = _account(scope, account)
    with _write(store) as db:
        team = _require_team(store, db, scope, account, leader_only=True)
        if not _withdraw_recruitment(db, team.id):
            raise ValueError('本队当前没有公开招募。')
        return f'队伍 #{team.id} 已撤销招募，队伍仍保留。'


def status(store: CharacterStore, scope: str, account: str) -> str:
    account = _account(scope, account)
    with store._connection() as db:
        db.execute('BEGIN')
        # 无队伍也是正常状态；仍校验角色存在。
        if store._load(db, account).team_id is None:
            return '你当前不在队伍中。群内可发送「/组队 @队友」，也可发送「建队」或「队伍邀请」。'
        team = _require_team(store, db, scope, account)
        roster = _members(db, team)
        lines = [f'队伍 #{team.id}｜{len(roster)}/{MAX_MEMBERS}']
        for member, snapshot in roster:
            role = '队长' if member == team.leader else '成员'
            name = store._load(db, member).name if snapshot is None else snapshot['name']
            lines.append(f'{role}：{name}' + (f'｜{_hp(snapshot)}' if snapshot is not None else ''))
        if team.run is None:
            lines.append('等待出发；队长可发送「组队秘境 <名称或编号>」。')
        else:
            run, place = team.run, secret._map(team.run)
            lines.append(place.name)
            if run['target'] is None:
                lines.append(f'队长可发送「组队选择 <名称或编号>」：{secret._options(place, run)}。')
            else:
                boss = _target(place, run)
                turns = run['turns']
                hint = '下一次组队探索开始首领战' if turns == secret.EXPLORATION_TURNS else '队长可继续组队探索'
                lines.append(f'目标：{boss.name}｜探索 {turns}/{secret.EXPLORATION_TURNS}｜{hint}。')
        lines.append('发送「退队」可离队；队长退队将解散全队。')
        return '\n'.join(lines)


def _save_snapshot(db: sqlite3.Connection, account: str, snapshot: dict) -> None:
    db.execute('UPDATE secret_team_members SET snapshot = ? WHERE account = ?',
               (json.dumps(snapshot, ensure_ascii=False), account))


def _save_run(db: sqlite3.Connection, team: _Team) -> None:
    db.execute('UPDATE secret_teams SET run = ? WHERE id = ?', (json.dumps(team.run), team.id))


def start(store: CharacterStore, scope: str, account: str, name: str, now: Clock = time) -> str:
    account = _account(scope, account)
    place = _find_map(name)
    with _write(store) as db:
        team = _require_team(store, db, scope, account, leader_only=True)
        if team.run is not None:
            raise ValueError('队伍已进入秘境。')
        timestamp = int(_timestamp(now))
        for member, _ in _members(db, team):
            player = store._load(db, member)
            _require_idle(player, db, member, timestamp)
            if not secret.meets_requirement(player, place):
                raise ValueError(f'{player.name} 须达{secret.requirement_label(place)}境界方可进入{place.name}。')
            _require_cooldown_ready(player, timestamp)
            _save_snapshot(db, member, secret._snapshot(player))
            player.secret_cooldown_until = timestamp + secret.COOLDOWN_SECONDS
            _save(store, db, member, player)
        team.run = {'map': place.key, 'target': None, 'turns': 0, 'defeated': []}
        _save_run(db, team)
        _withdraw_recruitment(db, team.id)
        db.execute('DELETE FROM secret_team_invites WHERE team_id = ?', (team.id,))
        return (f'队伍 #{team.id} 已进入{place.name}；每位成员开始计各自的 {secret.COOLDOWN_HOURS} 小时共享入场冷却。\n'
                f'队长可发送「组队选择 <名称或编号>」：{secret._options(place, team.run)}。')


def _require_run(team: _Team) -> dict:
    if team.run is None:
        raise ValueError('队伍还未进入秘境。')
    return team.run


def _target(place: secret.Secret, run: dict) -> secret.Boss:
    return next(boss for boss in secret._bosses(place) if boss.key == run['target'])


def choose(store: CharacterStore, scope: str, account: str, name: str) -> str:
    account, name = _account(scope, account), name.strip()
    with _write(store) as db:
        team = _require_team(store, db, scope, account, leader_only=True)
        run = _require_run(team)
        place = secret._map(run)
        if run['target'] is not None:
            raise ValueError('已选定首领，请继续「组队探索」，不能中途更换。')
        boss = next((boss for i, boss in enumerate(secret._bosses(place), 1) if name in (str(i), boss.key, boss.name)), None)
        if boss is None:
            raise ValueError(f'未找到该首领。当前可选：{secret._options(place, run)}。')
        if boss.key in run['defeated']:
            raise ValueError(f'已击败{boss.name}，本次不能重复挑战。')
        if boss == place.final and not run['defeated']:
            raise ValueError('请先击败任意一名守门首领。')
        run['target'], run['turns'] = boss.key, 0
        _save_run(db, team)
        return f'选定目标：{boss.name}。先「组队探索」{secret.EXPLORATION_TURNS} 回合，再探索一次开始首领战。'


def _hp(snapshot: dict) -> str:
    return secret._hp(snapshot) + ('（已倒下）' if snapshot['hp'] <= 0 else '')


def _reward(store: CharacterStore, db: sqlite3.Connection, account: str,
            drops: secret.Rewards) -> str:
    player = store._load(db, account)
    text = secret._give(player, drops)
    _save(store, db, account, player)
    return text


def _finish(store: CharacterStore, db: sqlite3.Connection, team: _Team, reason: str) -> str:
    _disband(store, db, team.id)
    return f'{reason} 队伍已解散，已得奖励保留。'


def _event(store: CharacterStore, db: sqlite3.Connection, team: _Team, run: dict, place: secret.Secret,
           boss: secret.Boss, living: list[tuple[str, dict]], rng) -> str:
    run['turns'] += 1
    lines = [f"探索 {run['turns']}/{secret.EXPLORATION_TURNS}"]
    for member, snapshot in living:
        previous_hp = snapshot['hp']
        detail = secret._explore(place, snapshot, rng, lambda drops: _reward(store, db, member, drops))
        if snapshot['hp'] != previous_hp:
            _save_snapshot(db, member, snapshot)
        lines.append(f"{snapshot['name']}｜{detail} {_hp(snapshot)}。")
    if not any(snapshot['hp'] > 0 for _, snapshot in living):
        lines.append(_finish(store, db, team, '全队气血耗尽。'))
    else:
        _save_run(db, team)
        if run['turns'] == secret.EXPLORATION_TURNS:
            lines.append(f'队长再「组队探索」一次开始与{boss.name}交手。')
    return '\n'.join(lines)


def _battle(store: CharacterStore, db: sqlite3.Connection, team: _Team, run: dict, place: secret.Secret,
            boss: secret.Boss, living: list[tuple[str, dict]], rng, fragment_rng) -> str:
    heroes, used_pills = [], []
    for member, snapshot in living:
        pill = None
        if snapshot.get('battle_pill'):
            player = store._load(db, member)
            pill = secret._take_battle_pill(player, snapshot)
            if pill:
                _save(store, db, member, player)
                used_pills.append(f"{snapshot['name']} 的战斗丹药生效：{pill['name']}（仅本场）。")
        heroes.append(secret._snapshot_fighter(snapshot, f'member:{member}', pill['stats'] if pill else None))
    enemy = combat.Fighter(boss.key, boss.name, boss.path, dict(zip(trials.STAT_NAMES, boss.stats, strict=True)))
    result = combat.fight(tuple(heroes), (enemy,), rng, defense_scale=place.defense_scale)
    outcome = '战胜' if result.winner == 0 else '战败' if result.winner == 1 else '平局，按战败处理'
    lines = [f'组队秘境战报｜{boss.name}｜{outcome}', *used_pills]
    for hero, (member, snapshot) in zip(heroes, living, strict=True):
        secret._record_battle_hp(snapshot, result.remaining_hp[hero.key])
        _save_snapshot(db, member, snapshot)
        lines.append(f'{hero.name}｜{_hp(snapshot)}')
    lines.extend(result.log if len(result.log) <= 10 else (*result.log[:4], '……', *result.log[-6:]))
    if result.winner != 0:
        lines.append(_finish(store, db, team, '未能击败首领。'))
    else:
        for member, snapshot in living:
            if snapshot['hp'] > 0:
                drops = secret._boss_rewards(boss, rng)
                player = store._load(db, member)
                text = secret._give(player, drops)
                bonus = fragments.award_boss_drop(player, place.realm, place.stage, rng=fragment_rng)
                _save(store, db, member, player)
                lines.append(f"{snapshot['name']} 获得首领掉落：{text}。")
                if bonus:
                    lines.append(f"{snapshot['name']} 获得首领额外掉落：{bonus}。")
        if boss == place.final:
            # Chest draws follow every normal reward, independently per survivor.
            for member, snapshot in living:
                if snapshot['hp'] > 0:
                    player = store._load(db, member)
                    if chest := secret._clear_chest(player, place, rng):
                        _save(store, db, member, player)
                        lines.append(f"{snapshot['name']} 获得通关宝箱：{chest}。")
            lines.append(_finish(store, db, team, f'已完成{place.name}。'))
        else:
            run['defeated'].append(boss.key)
            run['target'], run['turns'] = None, 0
            _save_run(db, team)
            lines.append(f'队长可发送「组队选择 <名称或编号>」继续：{secret._options(place, run)}。')
    return '\n'.join(lines)


def advance(store: CharacterStore, scope: str, account: str, rng, *, fragment_rng=None) -> str:
    account = _account(scope, account)
    with _write(store) as db:
        team = _require_team(store, db, scope, account, leader_only=True)
        run = _require_run(team)
        place = secret._map(run)
        if run['target'] is None:
            raise ValueError(f'请先「组队选择」一名首领：{secret._options(place, run)}。')
        boss = _target(place, run)
        living = _living(db, team)
        if not living:
            return _finish(store, db, team, '全队气血耗尽。')
        if run['turns'] < secret.EXPLORATION_TURNS:
            return _event(store, db, team, run, place, boss, living, rng)
        return _battle(store, db, team, run, place, boss, living, rng, fragment_rng)


def leave(store: CharacterStore, scope: str, account: str) -> str:
    account = _account(scope, account)
    with _write(store) as db:
        team = _require_team(store, db, scope, account)
        if account == team.leader:
            return _finish(store, db, team, '队长已终止组队秘境。' if team.run is not None else '队长已退队。')
        _detach(store, db, team.id, account)
        if team.run is not None and not _living(db, team):
            return _finish(store, db, team, '你已离队；队内已无可战斗成员。')
        return '你已离队；其他成员不受影响，已得奖励保留。'
