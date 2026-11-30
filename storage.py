"""独立角色存储：每项写操作持有同一 SQLite 事务。"""
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, fields
from pathlib import Path
from typing import Callable, Iterator, TypeVar

from .features import auction, dual, duel, sect, sect_tasks, team
from .features.character import Character

T = TypeVar('T')
DAY_SECONDS = 24 * 60 * 60
DELETION_CONFIRM_SECONDS = 120
_SAVE_APPLICATION_ID = 0x58585242  # XXRB
_SAVE_SCHEMA_VERSION = 1
_CHARACTER_FIELDS = {field.name for field in fields(Character)}
# The same new-format database may predate the additive crafting fields.
_OPTIONAL_FIELDS = {'brew_remaining', 'brew_seconds', 'forge_paid', 'gear_affixes',
                    'retreat_pill', 'retreat_pill_bonus_percent', 'retreat_pill_minutes',
                    'life_pills', 'life_active', 'battle_pill', 'battle_pill_token', 'pill_stats', 'breakthrough_pills', 'dao_name'}
_OLD_SAVE_ERROR = '此数据库不是当前版本的修仙存档。请先备份并保留原库，再另建新库；不会自动迁移或重置。'


def _remaining_time(seconds: int) -> str:
    parts = []
    for unit, size in (('天', DAY_SECONDS), ('小时', 3600), ('分', 60), ('秒', 1)):
        value, seconds = divmod(seconds, size)
        if value:
            parts.append(f'{value} {unit}')
    return ' '.join(parts)


class CharacterStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            # Serialize the empty-database check and stamp the format atomically with its schema.
            db.execute('BEGIN IMMEDIATE')
            application = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            fresh = (application == version == 0
                     and db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone() is None)
            if not fresh and (application, version) != (_SAVE_APPLICATION_ID, _SAVE_SCHEMA_VERSION):
                raise RuntimeError(_OLD_SAVE_ERROR)
            db.execute('CREATE TABLE IF NOT EXISTS characters (account TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS character_deletions ('
                       'account TEXT PRIMARY KEY, count INTEGER NOT NULL, last_deleted_at INTEGER, '
                       'confirm_until INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS admin_character_deletions ('
                       'id INTEGER PRIMARY KEY, actor TEXT NOT NULL, target TEXT NOT NULL, deleted_at INTEGER NOT NULL)')

            db.execute('CREATE TABLE IF NOT EXISTS admin_cultivation_changes ('
                       'id INTEGER PRIMARY KEY, actor TEXT NOT NULL, target TEXT NOT NULL, '
                       'previous_xp INTEGER NOT NULL, new_xp INTEGER NOT NULL, changed_at INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS admin_secret_cooldown_resets ('
                       'id INTEGER PRIMARY KEY, actor TEXT NOT NULL, target TEXT NOT NULL, '
                       'previous_until INTEGER NOT NULL, reset_at INTEGER NOT NULL)')
            sect.init(db)
            sect_tasks.init(db)
            dual.init(db)
            duel.init(db)
            if fresh:
                db.execute(f'PRAGMA application_id = {_SAVE_APPLICATION_ID}')
                db.execute(f'PRAGMA user_version = {_SAVE_SCHEMA_VERSION}')

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _load(db: sqlite3.Connection, account: str) -> Character:
        row = db.execute('SELECT payload FROM characters WHERE account = ?', (account,)).fetchone()
        if row is None:
            raise ValueError('还没有角色，请先使用「建号 灵修」或「建号 体修」。')
        return CharacterStore._decode(row[0])

    @staticmethod
    def _decode(payload: str) -> Character:
        data = json.loads(payload)
        if (not isinstance(data, dict) or data.keys() - _CHARACTER_FIELDS
                or (_CHARACTER_FIELDS - data.keys()) - _OPTIONAL_FIELDS):
            raise RuntimeError('角色存档字段不符合当前版本，未读取该角色。')
        return Character(**data)

    @staticmethod
    def _encode(character: Character) -> str:
        return json.dumps(asdict(character), ensure_ascii=False)

    def add(self, account: str, make: Callable[[], Character]) -> Character:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM characters WHERE account = ?', (account,)).fetchone():
                raise ValueError('此账号已有角色。')
            character = make()
            db.execute('INSERT INTO characters VALUES (?, ?)', (account, self._encode(character)))
            return character

    def delete(self, account: str, confirm: bool, clock: Callable[[], float]) -> str:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM characters WHERE account = ?', (account,)).fetchone():
                raise ValueError('没有角色可以销号。')
            timestamp = clock()
            now = int(timestamp)
            count, last_deleted_at, confirm_until = db.execute(
                'SELECT count, last_deleted_at, confirm_until FROM character_deletions WHERE account = ?',
                (account,),
            ).fetchone() or (0, None, None)
            if count:
                remaining = last_deleted_at + (3 if count == 1 else 7) * DAY_SECONDS - now
                if remaining > 0:
                    raise ValueError(f'第 {count + 1} 次销号还需等待 {_remaining_time(remaining)}。')
            if not confirm:
                db.execute('INSERT INTO character_deletions VALUES (?, 0, NULL, ?) '
                           'ON CONFLICT(account) DO UPDATE SET confirm_until = excluded.confirm_until',
                           (account, now + DELETION_CONFIRM_SECONDS))
                return (f'这是第 {count + 1} 次销号，将永久删除当前角色、资产和所有玩法进度。'
                        '如确定，请在 2 分钟内发送「销号 确认」。')
            if confirm_until is None or now >= confirm_until:
                raise ValueError('请先发送「销号」，再在 2 分钟内确认。')
            dual.settle_in_transaction(self, db, timestamp, account=account)
            dual.on_character_deleted(db, account)
            duel.on_character_deleted(db, account)
            team.on_character_deleted(self, db, account)
            sect.on_character_deleted(self, db, account, timestamp)
            db.execute('DELETE FROM characters WHERE account = ?', (account,))
            auction.on_character_deleted(db, account)
            db.execute('UPDATE character_deletions SET count = ?, last_deleted_at = ?, confirm_until = NULL '
                       'WHERE account = ?', (count + 1, now, account))
            return (f'销号成功（第 {count + 1} 次）。可以立即重新建号；'
                    f'下次销号需从现在起等待 {3 if count == 0 else 7} 天。')

    def force_delete(self, actor: str, target: str, clock: Callable[[], float]) -> bool:
        if actor == target:
            raise ValueError('不能强制注销自己的角色，请使用「销号」。')
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM characters WHERE account = ?', (target,)).fetchone():
                return False
            timestamp = clock()
            dual.settle_in_transaction(self, db, timestamp, account=target)
            dual.on_character_deleted(db, target)
            duel.on_character_deleted(db, target)
            team.on_character_deleted(self, db, target)
            sect.on_character_deleted(self, db, target, timestamp)
            db.execute('DELETE FROM characters WHERE account = ?', (target,))
            auction.on_character_deleted(db, target)
            db.execute('UPDATE character_deletions SET confirm_until = NULL WHERE account = ?', (target,))
            db.execute('INSERT INTO admin_character_deletions (actor, target, deleted_at) VALUES (?, ?, ?)',
                       (actor, target, int(timestamp)))
            return True

    def set_cultivation(self, actor: str, target: str, new_xp: int, clock: Callable[[], float]) -> int:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            player = self._load(db, target)
            previous = player.cultivation
            player.cultivation = new_xp
            db.execute('UPDATE characters SET payload = ? WHERE account = ?', (self._encode(player), target))
            db.execute('INSERT INTO admin_cultivation_changes (actor, target, previous_xp, new_xp, changed_at) '
                       'VALUES (?, ?, ?, ?, ?)', (actor, target, previous, new_xp, int(clock())))
            return previous

    def reset_secret_cooldown(self, actor: str, target: str, clock: Callable[[], float]) -> bool:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM characters WHERE account = ?', (target,)).fetchone():
                raise ValueError('目标 QQ 在当前适配器实例下没有修仙角色。')
            player = self._load(db, target)
            now = int(clock())
            previous = player.secret_cooldown_until
            if previous <= now:
                return False
            player.secret_cooldown_until = 0
            db.execute('UPDATE characters SET payload = ? WHERE account = ?', (self._encode(player), target))
            db.execute('INSERT INTO admin_secret_cooldown_resets (actor, target, previous_until, reset_at) '
                       'VALUES (?, ?, ?, ?)', (actor, target, previous, now))
            return True

    def get(self, account: str) -> Character:
        with self._connection() as db:
            return self._load(db, account)

    def accounts_with_adventure_work(self) -> list[str]:
        with self._connection() as db:
            return [row[0] for row in db.execute(
                "SELECT account FROM characters WHERE json_extract(payload, '$.adventure_route') IS NOT NULL "
                "OR (json_extract(payload, '$.adventure_notice_pending') = 1 "
                "AND json_extract(payload, '$.adventure_dm') IS NOT NULL)"
            )]

    def accounts_with_production_work(self, now: int) -> list[str]:
        with self._connection() as db:
            return [row[0] for row in db.execute(
                "SELECT account FROM characters WHERE json_extract(payload, '$.brew_ready') <= ? "
                "OR json_extract(payload, '$.forge_ready') <= ? OR json_extract(payload, '$.mine_ready') <= ? "
                "OR json_array_length(payload, '$.production_notices') > 0", (now, now, now),
            )]

    def change(self, account: str, action: Callable[[Character], T], *, require_no_auction_escrow: bool = False) -> T:
        return self.change_with_db(account, lambda character, _: action(character),
                                   require_no_auction_escrow=require_no_auction_escrow)

    def change_with_db(self, account: str, action: Callable[[Character, sqlite3.Connection], T], *,
                       require_no_auction_escrow: bool = False,
                       require_no_dual: Callable[[], float] | None = None) -> T:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if require_no_dual is not None:
                now = require_no_dual()
                if dual.is_active(db, account, now=now):
                    raise ValueError('你正在双修，请等双修结束或发送「取消双修」。')
                dual.settle_in_transaction(self, db, now, account=account)
            character = self._load(db, account)
            if require_no_auction_escrow and auction.has_escrow(db, account):
                raise ValueError('道友尚有竞拍押金在拍卖行暂存，待退回或交割后方可突破。')
            result = action(character, db)
            db.execute('UPDATE characters SET payload = ? WHERE account = ?', (self._encode(character), account))
            return result
