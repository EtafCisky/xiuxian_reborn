"""适配器共享拍卖；拍品、NPC 预算、玩家托管与交割都保存在角色库。"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from random import Random, SystemRandom
from typing import TYPE_CHECKING, Callable
from unicodedata import category

from . import shop
from .quality import FORGE_MATERIAL, GEAR, HERB, MANUAL, SEED, Quality, quality_name

if TYPE_CHECKING:
    from ..storage import CharacterStore
    from .character import Character

CYCLE_SECONDS = 6 * 60 * 60
NPC_INTERVAL = 30 * 60
LOT_COUNT = (4, 6)
NPC_COUNT = (2, 4)
NPC_WISHLIST_SIZE = (2, 4)
# 全局名单与每人整场预算固定；数据库保存抽中的 NPC 及预算快照。
NPC_ROSTER = (
    ('玄衣商客', 2400), ('白鹿散人', 5400), ('听雨仙子', 8800),
    ('青灯道人', 12000), ('赤霞剑客', 18000), ('白芷药师', 24000),
    ('沧浪钓叟', 36000), ('照影居士', 48000), ('烟波客', 62000),
    ('玉笙仙子', 78000), ('枯竹翁', 3400), ('鸣泉道人', 6200),
    ('抱朴散人', 9600), ('桐花医仙', 14000), ('青锋剑客', 21000),
    ('百炼匠师', 28000), ('渡月客', 40000), ('金栗商客', 51000),
    ('松风长老', 66000), ('玲珑阁主', 85000), ('守拙道人', 4100),
    ('鹤归剑客', 7200), ('慧照居士', 10800), ('清漪仙子', 16000),
    ('孤鸿散人', 22500), ('赤炉匠师', 31000), ('素问药师', 43000),
    ('玄砂客', 56000), ('天衡掌柜', 71000), ('云渊真人', 94000),
)
NPC_NAMES = tuple(name for name, _ in NPC_ROSTER)
QUALITY_WEIGHTS = dict(zip(Quality, (6, 12, 24, 36, 42, 50, 60), strict=True))
_BAG_CATEGORY = {MANUAL: '实体秘籍', SEED: '种子', HERB: '材料', FORGE_MATERIAL: '材料'}
_LEGACY_MINERAL = '炼器材料'


def _item_category(category: str) -> str:
    return FORGE_MATERIAL if category == _LEGACY_MINERAL else category
_MAX_BID = (1 << 63) - 1


@dataclass(frozen=True)
class LotPlan:
    product: shop.Product
    opening: int
    step: int


@dataclass(frozen=True)
class NpcPlan:
    name: str
    budget: int
    numbers: tuple[str, ...]


@dataclass(frozen=True)
class RoundPlan:
    lots: tuple[LotPlan, ...]
    npcs: tuple[NpcPlan, ...]


def plan_round(rng: Random) -> RoundPlan:
    """从现有商会目录抽取独立拍卖库存，不触碰商会个人货架或限购。"""
    pool = [p for p in shop.CATALOG if p.limit > 0 and p.price > 0
            and (p.category == GEAR or p.category in _BAG_CATEGORY)]
    plans = []
    for _ in range(rng.randint(*LOT_COUNT)):
        item = rng.choices(pool, weights=[QUALITY_WEIGHTS[p.quality] for p in pool])[0]
        pool = [p for p in pool if (p.category, p.key) != (item.category, item.key)]
        opening = max(1, (item.price * 8 + 9) // 10)
        step = max(1, (item.price + 9) // 10)
        plans.append(LotPlan(item, opening, step))
    numbers = [plan.product.number for plan in plans]
    npcs = tuple(NpcPlan(name, budget, tuple(rng.sample(numbers, rng.randint(*NPC_WISHLIST_SIZE))))
                 for name, budget in rng.sample(NPC_ROSTER, rng.randint(*NPC_COUNT)))
    return RoundPlan(tuple(plans), npcs)


def _ensure_schema(db: sqlite3.Connection) -> None:
    # 不使用 executescript：它会隐式提交已有事务。
    db.execute('CREATE TABLE IF NOT EXISTS auction_markets (scope TEXT PRIMARY KEY, cycle INTEGER NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS auction_lots (
        scope TEXT NOT NULL, cycle INTEGER NOT NULL, number TEXT NOT NULL,
        category TEXT NOT NULL, item_key TEXT NOT NULL, item_name TEXT NOT NULL, grade TEXT NOT NULL,
        opening INTEGER NOT NULL, step INTEGER NOT NULL,
        npc_turn INTEGER NOT NULL DEFAULT 0, npc_price INTEGER NOT NULL DEFAULT 0, npc_slot INTEGER,
        player TEXT, player_name TEXT, escrow INTEGER NOT NULL DEFAULT 0,
        outcome TEXT, final_price INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, cycle, number),
        CHECK ((player IS NULL AND escrow = 0) OR (player IS NOT NULL AND escrow > 0)))''')
    db.execute('''CREATE TABLE IF NOT EXISTS auction_npcs (
        scope TEXT NOT NULL, cycle INTEGER NOT NULL, number TEXT NOT NULL,
        slot INTEGER NOT NULL, budget INTEGER NOT NULL, PRIMARY KEY (scope, cycle, number, slot))''')
    db.execute('''CREATE TABLE IF NOT EXISTS auction_round_npcs (
        scope TEXT NOT NULL, cycle INTEGER NOT NULL, slot INTEGER NOT NULL,
        name TEXT NOT NULL, budget INTEGER NOT NULL CHECK (budget > 0),
        PRIMARY KEY (scope, cycle, slot))''')
    db.execute('''CREATE TABLE IF NOT EXISTS auction_npc_interest (
        scope TEXT NOT NULL, cycle INTEGER NOT NULL, number TEXT NOT NULL, slot INTEGER NOT NULL,
        PRIMARY KEY (scope, cycle, number, slot))''')
    db.execute('CREATE INDEX IF NOT EXISTS auction_escrow ON auction_lots (player) WHERE player IS NOT NULL')


def _initialized(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'auction_lots'").fetchone() is not None


def has_escrow(db: sqlite3.Connection, account: str) -> bool:
    """供角色存储在同一写事务内检查是否仍有冻结中的玩家报价。"""
    return _initialized(db) and db.execute(
        'SELECT 1 FROM auction_lots WHERE player = ? AND outcome IS NULL LIMIT 1', (account,),
    ).fetchone() is not None


def on_character_deleted(db: sqlite3.Connection, account: str) -> None:
    """实际销号事务内调用。不保留角色的托管金，也不撤销旧玩家已经到账的退款。"""
    if _initialized(db):
        db.execute('UPDATE auction_lots SET player = NULL, player_name = NULL, escrow = 0 '
                   'WHERE player = ? AND outcome IS NULL', (account,))


def _open(db: sqlite3.Connection, scope: str, cycle: int) -> None:
    db.execute('INSERT INTO auction_markets (scope, cycle) VALUES (?, ?) '
               'ON CONFLICT(scope) DO UPDATE SET cycle = excluded.cycle', (scope, cycle))
    round_plan = plan_round(SystemRandom())
    for plan in round_plan.lots:
        item = plan.product
        db.execute('''INSERT INTO auction_lots
            (scope, cycle, number, category, item_key, item_name, grade, opening, step)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                   (scope, cycle, item.number, item.category, item.key, item.name,
                    quality_name(item.category, item.quality), plan.opening, plan.step))
    for slot, npc in enumerate(round_plan.npcs):
        db.execute('INSERT INTO auction_round_npcs (scope, cycle, slot, name, budget) VALUES (?, ?, ?, ?, ?)',
                   (scope, cycle, slot, npc.name, npc.budget))
        db.executemany('INSERT INTO auction_npc_interest (scope, cycle, number, slot) VALUES (?, ?, ?, ?)',
                       ((scope, cycle, number, slot) for number in npc.numbers))


def _key(lot: sqlite3.Row) -> tuple[str, int, str]:
    return lot['scope'], lot['cycle'], lot['number']


def _minimum(opening: int, step: int, leading: int) -> int:
    return leading + step if leading else opening


def _display_name(name: str) -> str:
    # 过滤控制字符（含双向文字控制符），压平空白与榜单分隔符。
    visible = ''.join(' ' if ch.isspace() or ch in '｜：' else ch
                      for ch in name if ch.isspace() or category(ch) not in ('Cc', 'Cf', 'Cs'))
    return ' '.join(visible.split())[:24] or '无名道友'


def _balance(p: Character) -> int:
    return p.stacks.get('灵石', {}).get('灵石', 0)


def _save(store: CharacterStore, db: sqlite3.Connection, account: str, player: Character) -> None:
    db.execute('UPDATE characters SET payload = ? WHERE account = ?', (store._encode(player), account))


def _load_existing(store: CharacterStore, db: sqlite3.Connection, account: str) -> Character | None:
    if db.execute('SELECT 1 FROM characters WHERE account = ?', (account,)).fetchone():
        return store._load(db, account)
    return None


def _refund(store: CharacterStore, db: sqlite3.Connection, account: str, amount: int) -> None:
    player = _load_existing(store, db, account)
    if player is not None:
        player.stacks.setdefault('灵石', {})['灵石'] = _balance(player) + amount
        _save(store, db, account, player)


def _round_npcs(db: sqlite3.Connection, scope: str, cycle: int) -> dict[int, str]:
    return dict(db.execute('SELECT slot, name FROM auction_round_npcs WHERE scope = ? AND cycle = ?',
                           (scope, cycle)))


def _npc_turn(store: CharacterStore, db: sqlite3.Connection, lot: sqlite3.Row, turn: int,
              shared: bool) -> None:
    key = _key(lot)
    if shared:
        candidates = db.execute('''SELECT n.slot, n.budget FROM auction_round_npcs n
            JOIN auction_npc_interest i USING (scope, cycle, slot)
            WHERE i.scope = ? AND i.cycle = ? AND i.number = ? ORDER BY n.slot''', key).fetchall()
    else:
        # 已经开场的旧版拍卖仍按原报价计划结算玩家托管；新场绝不使用逐件预算。
        candidates = db.execute('''SELECT slot, budget FROM auction_npcs
            WHERE scope = ? AND cycle = ? AND number = ? ORDER BY slot''', key).fetchall()
    db.execute('UPDATE auction_lots SET npc_turn = ? WHERE scope = ? AND cycle = ? AND number = ?', (turn, *key))
    if not candidates:
        return
    slot, budget = candidates[(turn - 1) % len(candidates)]
    if lot['player'] is None and slot == lot['npc_slot']:
        return  # 不自己抬价。
    if shared:
        # 拍品中只保留当前领先的 NPC；这个求和就是该 NPC 的整场冻结款。
        reserved = db.execute('''SELECT COALESCE(SUM(npc_price), 0) FROM auction_lots
            WHERE scope = ? AND cycle = ? AND npc_slot = ? AND player IS NULL AND outcome IS NULL''',
                              (*key[:2], slot)).fetchone()[0]
        budget -= reserved
    offer = _minimum(lot['opening'], lot['step'], max(lot['escrow'], lot['npc_price']))
    if offer > budget:
        return
    if lot['player'] is not None:
        _refund(store, db, lot['player'], lot['escrow'])
    db.execute('UPDATE auction_lots SET npc_price = ?, npc_slot = ?, player = NULL, player_name = NULL, escrow = 0 '
               'WHERE scope = ? AND cycle = ? AND number = ?', (offer, slot, *key))


def _owns_gear(player: Character, lot: sqlite3.Row) -> bool:
    return lot['category'] == GEAR and lot['item_key'] in player.uniques.get('装备', ())


def _npc_name(npcs: dict[int, str], slot: int) -> str:
    return npcs[slot] if npcs else NPC_NAMES[slot]


def _settle(store: CharacterStore, db: sqlite3.Connection, lot: sqlite3.Row, npcs: dict[int, str]) -> None:
    account, escrow = lot['player'], lot['escrow']
    price = 0
    if account is None:
        price = lot['npc_price']
        outcome = f'{_npc_name(npcs, lot["npc_slot"])} 拍得' if price else '流拍'
    else:
        player = _load_existing(store, db, account)
        if player is None:
            outcome = '流拍（角色已不存在）'
        elif _owns_gear(player, lot):
            player.stacks.setdefault('灵石', {})['灵石'] = _balance(player) + escrow
            _save(store, db, account, player)
            outcome = '流拍（胜者已有装备，已退款）'
        else:
            if lot['category'] == GEAR:
                player.uniques.setdefault('装备', []).append(lot['item_key'])
                player.gear_affixes.pop(lot['item_key'], None)  # 拍卖行发放普通装备。
            else:
                bag = player.stacks.setdefault(_BAG_CATEGORY[_item_category(lot['category'])], {})
                item = lot['item_key']
                bag[item] = bag.get(item, 0) + 1
            _save(store, db, account, player)
            price = escrow
            outcome = f'{lot["player_name"]} 拍得'
    db.execute('UPDATE auction_lots SET outcome = ?, final_price = ?, player = NULL, player_name = NULL, escrow = 0 '
               'WHERE scope = ? AND cycle = ? AND number = ? AND outcome IS NULL',
               (outcome, price, *_key(lot)))


def _lots(db: sqlite3.Connection, scope: str, cycle: int) -> list[sqlite3.Row]:
    return db.execute('SELECT * FROM auction_lots WHERE scope = ? AND cycle = ? ORDER BY number',
                      (scope, cycle)).fetchall()


def _run_scope(store: CharacterStore, db: sqlite3.Connection, scope: str, now: int) -> int:
    desired = now // CYCLE_SECONDS
    market = db.execute('SELECT cycle FROM auction_markets WHERE scope = ?', (scope,)).fetchone()
    cycle = market[0] if market else desired
    if market is None:
        _open(db, scope, cycle)
    npcs = _round_npcs(db, scope, cycle)
    turn = min((now - cycle * CYCLE_SECONDS) // NPC_INTERVAL, CYCLE_SECONDS // NPC_INTERVAL - 1)
    active = [lot for lot in _lots(db, scope, cycle) if lot['outcome'] is None]
    # 若服务离线错过几次报价，按时间片、再按货号补齐，跨拍品的抢占顺序保持一致。
    first = min((lot['npc_turn'] for lot in active), default=turn) + 1
    for tick in range(first, turn + 1):
        for lot in _lots(db, scope, cycle):
            if lot['outcome'] is None and lot['npc_turn'] < tick:
                _npc_turn(store, db, lot, tick, bool(npcs))
    if desired > cycle:
        for lot in _lots(db, scope, cycle):
            if lot['outcome'] is None:
                _settle(store, db, lot, npcs)
        # 只清理已交割的旧记录；不能丢弃未结算拍品、押金或配套 NPC 预算。
        db.execute('DELETE FROM auction_lots WHERE scope = ? AND cycle < ? AND outcome IS NOT NULL',
                   (scope, cycle))
        db.execute('''DELETE FROM auction_npcs WHERE scope = ? AND cycle < ? AND NOT EXISTS (
            SELECT 1 FROM auction_lots AS l WHERE l.scope = auction_npcs.scope
            AND l.cycle = auction_npcs.cycle AND l.number = auction_npcs.number)''', (scope, cycle))
        for table in ('auction_npc_interest', 'auction_round_npcs'):
            db.execute(f'''DELETE FROM {table} WHERE scope = ? AND cycle < ? AND NOT EXISTS (
                SELECT 1 FROM auction_lots l WHERE l.scope = {table}.scope AND l.cycle = {table}.cycle)''',
                       (scope, cycle))
        _open(db, scope, desired)
        return _run_scope(store, db, scope, now)
    return cycle


def advance(store: CharacterStore, now: int) -> None:
    """后台只为到时的适配器加写锁；单个适配器交割失败不影响其他适配器。"""
    cycle, elapsed = divmod(now, CYCLE_SECONDS)
    with store._connection() as db:
        if not _initialized(db):
            return
        scopes = db.execute('''SELECT m.scope FROM auction_markets m WHERE m.cycle < ? OR
            (m.cycle = ? AND EXISTS (SELECT 1 FROM auction_lots l WHERE l.scope = m.scope
             AND l.cycle = m.cycle AND l.outcome IS NULL AND l.npc_turn < ?))''',
                            (cycle, cycle, elapsed // NPC_INTERVAL)).fetchall()
    failures = []
    for (scope,) in scopes:
        try:
            with store._connection() as db:
                db.row_factory = sqlite3.Row
                db.execute('BEGIN IMMEDIATE')
                _ensure_schema(db)
                _run_scope(store, db, scope, now)
        except Exception as exc:
            exc.add_note(f'拍卖推进失败：适配器 {scope!r}')
            failures.append(exc)
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise ExceptionGroup('多个适配器拍卖推进失败', failures)


def list_offers(store: CharacterStore, scope: str, now: int) -> str:
    with store._connection() as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        _ensure_schema(db)
        cycle = _run_scope(store, db, scope, now)
        closes = datetime.fromtimestamp((cycle + 1) * CYCLE_SECONDS, timezone.utc)
        lines = [f'四海拍卖行｜本场落槌 {closes:%Y-%m-%d %H:%M} UTC',
                 '每 6 小时开一场；诸位商客每半小时有机会加价，落槌后拍品自动入囊。',
                 '使用「竞拍 <拍品号> <总价>」；领先时暂押灵石，被超过则全数奉还。']
        npcs = _round_npcs(db, scope, cycle)
        if npcs:
            lines.append(f'本场商客：{"、".join(npcs[slot] for slot in sorted(npcs))}。')
        active = [lot for lot in _lots(db, scope, cycle) if lot['outcome'] is None]
        if not active:
            lines.append('本场暂无在拍拍品，敬候下一场。')
        for lot in active:
            leading = max(lot['escrow'], lot['npc_price'])
            leader = lot['player_name'] or (_npc_name(npcs, lot['npc_slot']) if lot['npc_slot'] is not None else None)
            price = f'{leader}：{leading} 灵石' if leader else '无人出价'
            minimum = _minimum(lot['opening'], lot['step'], leading)
            category_name = _item_category(lot['category'])
            product = shop._BY_NUMBER.get(lot['number'])
            grade = (quality_name(product.category, product.quality)
                     if not npcs and product and (product.category, product.key) == (category_name, lot['item_key'])
                     else lot['grade'])
            lines.append(f'{cycle}-{lot["number"]}．{lot["item_name"]}｜{category_name}·{grade}'
                         f'｜{price}｜最低报价 {minimum} 灵石')
        latest = db.execute('SELECT MAX(cycle) FROM auction_lots WHERE scope = ? AND cycle < ? '
                            'AND outcome IS NOT NULL', (scope, cycle)).fetchone()[0]
        if latest is not None:
            lines.append('上场落槌榜：')
            for lot in _lots(db, scope, latest):
                if lot['outcome'] is None:
                    continue
                price = f'（{lot["final_price"]} 灵石）' if lot['final_price'] else ''
                lines.append(f'{lot["item_name"]}：{lot["outcome"]}{price}')
        return '\n'.join(lines)


def _place_bid(store: CharacterStore, db: sqlite3.Connection, scope: str, account: str, cycle: int,
               lot_code: str, amount: int, now: int) -> str:
    if not cycle * CYCLE_SECONDS <= now < (cycle + 1) * CYCLE_SECONDS:
        raise ValueError('当前不在拍卖出价时段。')
    prefix = f'{cycle}-'
    if not lot_code.startswith(prefix):
        raise ValueError('该拍品不在本期，请查看「拍卖行」。')
    lot = db.execute('SELECT * FROM auction_lots WHERE scope = ? AND cycle = ? AND number = ? AND outcome IS NULL',
                     (scope, cycle, lot_code[len(prefix):])).fetchone()
    if lot is None:
        raise ValueError('该拍品不在本期，请查看「拍卖行」。')
    player = store._load(db, account)
    if _owns_gear(player, lot):
        raise ValueError('你已拥有该装备，不能重复竞拍。')
    minimum = _minimum(lot['opening'], lot['step'], max(lot['escrow'], lot['npc_price']))
    if amount < minimum:
        raise ValueError(f'报价不足，最低 {minimum} 灵石。')
    old_account, old_escrow = lot['player'], lot['escrow']
    debit = amount - old_escrow if old_account == account else amount
    if _balance(player) < debit:
        raise ValueError(f'灵石不足，还需支付 {debit} 灵石。')
    # 所有业务校验已完成；报价、转入托管及旧玩家退款同事务提交。
    if old_account is not None and old_account != account:
        _refund(store, db, old_account, old_escrow)
    player.stacks.setdefault('灵石', {})['灵石'] = _balance(player) - debit
    _save(store, db, account, player)
    # 替换当前领先者即释放 NPC 的全额托管（不再计入整场冻结额）。
    db.execute('UPDATE auction_lots SET player = ?, player_name = ?, escrow = ?, npc_slot = NULL, npc_price = 0 '
               'WHERE scope = ? AND cycle = ? AND number = ?', (account, _display_name(player.name), amount, *_key(lot)))
    return f'{lot["item_name"]}出价成功，已冻结 {amount} 灵石，当前领先。'


def bid(store: CharacterStore, scope: str, account: str, lot: str, amount: int,
        now: int | Callable[[], float]) -> str:
    try:
        identity = json.loads(account)
    except (TypeError, ValueError):
        identity = None
    if not (scope and isinstance(identity, list) and len(identity) == 2 and identity[0] == scope
            and isinstance(identity[1], str) and identity[1]):
        raise ValueError('账号不属于当前拍卖行。')
    if type(amount) is not int or not 0 < amount <= _MAX_BID:
        raise ValueError('报价必须是有效的正整数。')
    with store._connection() as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        timestamp = int(now()) if callable(now) else now
        _ensure_schema(db)
        cycle = _run_scope(store, db, scope, timestamp)
        db.execute('SAVEPOINT auction_bid')
        try:
            result = _place_bid(store, db, scope, account, cycle, lot.strip(), amount, timestamp)
        except ValueError as exc:
            # 拒绝玩家报价不撤销已处理的 NPC 退款或到期交割。
            db.execute('ROLLBACK TO auction_bid')
            failure = exc
        else:
            failure = None
        db.execute('RELEASE auction_bid')
    if failure is not None:
        raise failure
    return result
