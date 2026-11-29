"""四海商会：按账号与 UTC 六小时周期生成货架；仅显式购买才扣灵石。"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from hmac import digest
from random import Random

from . import farming, forging, gear_catalog, loadout, secret
from .materials import EXTRA_HERBS, EXTRA_MINERALS
from .character import Character, REALMS
from .quality import (FORGE_MATERIAL, FORGE_MATERIAL_QUALITY, GEAR, GEAR_QUALITY,
                      HERB, HERB_QUALITY, MANUAL, MANUAL_QUALITY, SEED, SEED_QUALITY,
                      Quality, quality_name)

CYCLE_SECONDS = 6 * 60 * 60
QUALITY_WEIGHTS = dict(zip(Quality, (7000, 2200, 650, 120, 25, 5, 1), strict=True))


@dataclass(frozen=True)
class Product:
    number: str
    category: str
    key: str
    quality: Quality
    price: int
    limit: int
    other_source: str = ''

    @property
    def name(self) -> str:
        if self.category == GEAR:
            return loadout.GEAR[self.key].name
        if self.category == MANUAL:
            return loadout.MANUALS[self.key].name
        return self.key


_HERBS = (
    ('401', '灵草', 50, 5, '灵田、历练·青竹山麓、悬赏'),
    ('402', '紫须草', 240, 3, ''),
    ('403', '月露芝', 850, 2, ''),
    ('404', '九叶还魂草', 2750, 1, ''),
    ('405', '白露草', 180, 5, ''),
    ('406', '百年灵芝', 525, 3, ''),
    ('407', '幽魂草', 1150, 2, ''),
    ('408', '千年灵芝', 3100, 1, ''),
    ('409', '太古龙血草', 12500, 1, ''),
    ('410', '混沌青莲', 18500, 1, ''),
)
_MINERALS = (
    ('501', '赤铜矿', 350, 5, '赤铜矿脉、历练·落霞古道、悬赏'),
    ('502', '铁矿', 650, 3, '铁矿脉'),
    ('503', '灵砂', 1650, 2, '灵砂矿脉'),
    ('504', '天陨玄晶', 8000, 1, '灵砂矿脉概率额外产出'),
    ('505', '寒铁精', 400, 5, ''),
    ('506', '玄铁', 825, 3, ''),
    ('507', '紫金沙', 2050, 2, ''),
    ('508', '玄冰之核', 12500, 1, ''),
    ('509', '星辰陨铁', 20500, 1, ''),
    ('510', '混沌神石', 52000, 1, ''),
)
MINERAL_PRICES = {name: price for _, name, price, _, _ in (*_MINERALS, *EXTRA_MINERALS)}
# 非炼器装备只以等价矿材核价；不代表可以按此清单开炉。
EQUIVALENT_MINERALS = {
    'iron_sword': (('赤铜矿', 2), ('铁矿', 1)),
    'wood_staff': (('赤铜矿', 2), ('寒铁精', 1)),
    'cloth': (('赤铜矿', 1),),
    'swift_boots': (('赤铜矿', 2), ('寒铁精', 2)),
    'jade_armor': (('铁矿', 3), ('灵砂', 1)),
}
GEAR_MINERALS = EQUIVALENT_MINERALS | {r.gear_key: r.ingredients for r in forging.RECIPES}


def mineral_cost(ingredients: tuple[tuple[str, int], ...]) -> int:
    return sum(MINERAL_PRICES[name] * amount for name, amount in ingredients)


def _gear(number: str, key: str, other_source: str) -> Product:
    cost = mineral_cost(GEAR_MINERALS[key])
    return Product(number, GEAR, key, GEAR_QUALITY[key], (cost * 11 + 9) // 10, 1, other_source)


def _materials(category: str, grades, rows):
    secret_sources = {}
    for place in secret.MAPS:
        for source in (*place.guards, place.final, *(event for event in place.events if event)):
            for name, _ in source.drops:
                names = secret_sources.setdefault(name, {})
                names[place.name] = f'秘境·{place.name}'
    return tuple(Product(number, category, name, grades[name], price, limit,
                         '、'.join(filter(None, (source, *secret_sources.get(name, {}).values()))))
                 for number, name, price, limit, source in rows)


# 编号属于商品，不属于货位；删下架商品也不要把旧编号复用给其他商品。
CATALOG = (
    _gear('101', 'iron_sword', '试炼·石傀儡首胜'),
    _gear('102', 'wood_staff', '试炼·石傀儡首胜'),
    _gear('103', 'cloth', '试炼·石傀儡首胜'),
    _gear('104', 'swift_boots', '试炼·石傀儡首胜'),
    _gear('105', 'jade_armor', '试炼·玄灯影首胜'),
    _gear('106', 'forge_tempered', '炼器'),
    _gear('107', 'forge_inkplate', '炼器'),
    _gear('108', 'forge_starward', '炼器'),
    Product('201', MANUAL, 'crack', MANUAL_QUALITY['crack'], 14, 1, '试炼·石傀儡首胜'),
    Product('202', MANUAL, 'flame', MANUAL_QUALITY['flame'], 14, 1, '试炼·石傀儡首胜'),
    Product('203', MANUAL, 'shield', MANUAL_QUALITY['shield'], 24, 1, '试炼·石傀儡首胜'),
    Product('204', MANUAL, 'return', MANUAL_QUALITY['return'], 32, 1, '试炼·玄灯影首胜'),
    Product('205', MANUAL, 'crit', MANUAL_QUALITY['crit'], 56, 1, '试炼·玄灯影首胜'),
    Product('301', SEED, farming.SEED_NAME, SEED_QUALITY[farming.SEED_NAME], 75, 5, '收获时概率返还'),
    *(_gear(number, key, '炼器') for number, key in gear_catalog.NEW_SHOP_CODES.items()),
    *_materials(HERB, HERB_QUALITY, (*_HERBS, *EXTRA_HERBS)),
    *_materials(FORGE_MATERIAL, FORGE_MATERIAL_QUALITY, (*_MINERALS, *EXTRA_MINERALS)),
)
_CATEGORIES = (GEAR, MANUAL, SEED, HERB, FORGE_MATERIAL)
_BY_NUMBER = {item.number: item for item in CATALOG}


def _roll(seed: bytes, domain: str, stop: int) -> int:
    # 每个类别/阶段各用一个随机流；商品数量不会改变品级抽签。
    return Random(digest(seed, domain.encode('utf-8'), 'sha256')).randrange(stop)


def _pick(seed: bytes, domain: str, candidates: list[Product]) -> Product:
    groups = {quality: [] for quality in Quality}
    for item in candidates:
        groups[item.quality].append(item)
    weighted = [(quality, weight) for quality, weight in QUALITY_WEIGHTS.items()
                if weight > 0 and groups[quality]]
    roll = _roll(seed, f'{domain}:quality', sum(weight for _, weight in weighted))
    for quality, weight in weighted:
        if roll < weight:
            items = groups[quality]
            return items[_roll(seed, f'{domain}:item', len(items))]
        roll -= weight
    raise AssertionError('品级权重未覆盖有效抽签范围')


def _offers(account: str, cycle: int) -> dict[str, Product]:
    seed = sha256(f'npc-shop-v1:{cycle}:{account}'.encode('utf-8')).digest()
    offers = {}
    for category in _CATEGORIES:
        candidates = [item for item in CATALOG if item.category == category and QUALITY_WEIGHTS[item.quality] > 0]
        if category == SEED:
            # 灵草种统一后，种子栏固定保留一项；其余分类仍轮换 2～4 项。
            standard = _BY_NUMBER['301']
            offers[standard.number] = standard
            continue
        # 通常开放两格，偶尔三至四格；少量货池不会强行塞满。
        count_roll = _roll(seed, f'{category}:count', 100)
        count = 2 if count_roll < 75 else 3 if count_roll < 98 else 4
        for slot in range(min(count, len(candidates))):
            # 首格沿用旧抽签域；额外货位从尚未上架的商品中抽取。
            domain = category if slot == 0 else f'{category}:slot:{slot}'
            item = _pick(seed, domain, candidates)
            offers[item.number] = item
            candidates.remove(item)
    return offers


def _bought(p: Character, cycle: int, item: Product) -> int:
    return p.shop_bought.get(item.number, 0) if p.shop_cycle == cycle else 0


def _owned(p: Character, item: Product) -> bool:
    return item.category == GEAR and item.key in p.uniques.get('装备', ())


def list_offers(p: Character, account: str, now: int) -> str:
    cycle = now // CYCLE_SECONDS
    refresh = datetime.fromtimestamp((cycle + 1) * CYCLE_SECONDS, timezone.utc)
    balance = p.stacks.get('灵石', {}).get('灵石', 0)
    lines = [f'四海商会｜下次刷新 {refresh:%Y-%m-%d %H:%M} UTC｜灵石 {balance}',
             '掌柜把算盘轻轻一拨：「慢慢挑，不急。」',
             '每日 UTC 00:00、06:00、12:00、18:00 刷新。使用「购买 <编号>」购买 1 件。']
    previous_category = None
    for item in _offers(account, cycle).values():
        if item.category != previous_category:
            lines.append(f'【{item.category}】')
            previous_category = item.category
        left = max(0, item.limit - _bought(p, cycle, item))
        status = '｜已拥有' if _owned(p, item) else '｜已售罄' if not left else ''
        source = '四海商会' + (f'、{item.other_source}' if item.other_source else '')
        restriction = ''
        if item.category == GEAR:
            restriction = f'｜装备境界：{REALMS[loadout.GEAR[item.key].realm]}'
        elif item.category == MANUAL:
            manual = loadout.MANUALS[item.key]
            restriction = f'｜研习：{REALMS[manual.realm]}／{manual.path or "通用"}'
        lines.append(f'{item.number}. {item.name}｜{item.category}·{quality_name(item.category, item.quality)}'
                     f'｜{item.price} 灵石／件｜限购 {item.limit}，剩余 {left}'
                     f'{restriction}｜来源：{source}{status}')
    return '\n'.join(lines)


def buy(p: Character, account: str, name: str, now: int) -> str:
    number = name.strip()
    if number not in _BY_NUMBER:
        raise ValueError('无效的商品编号，请查看商店后使用「购买 <编号>」。')
    cycle = now // CYCLE_SECONDS
    item = _offers(account, cycle).get(number)
    if item is None:
        raise ValueError('该商品本期未上架，请查看商店。')
    count = _bought(p, cycle, item)
    if count >= item.limit:
        raise ValueError(f'{item.name}已达到本期限购，请等商店刷新。')
    if _owned(p, item):
        raise ValueError(f'已拥有{item.name}，不重复购买。')
    wallet = p.stacks.get('灵石', {})
    balance = wallet.get('灵石', 0)
    if balance < item.price:
        raise ValueError(f'灵石不足，购买{item.name}需要 {item.price} 灵石。')

    if item.category == GEAR:
        p.uniques.setdefault('装备', []).append(item.key)
        p.gear_affixes.pop(item.key, None)  # 商会不生成或继承随机词条。
    else:
        bag_category = '实体秘籍' if item.category == MANUAL else SEED if item.category == SEED else '材料'
        bag = p.stacks.setdefault(bag_category, {})
        bag[item.key] = bag.get(item.key, 0) + 1
    wallet['灵石'] = balance - item.price
    if p.shop_cycle != cycle:
        p.shop_cycle = cycle
        p.shop_bought = {}
    p.shop_bought[number] = count + 1
    return f'花费 {item.price} 灵石，买入{item.name} ×1（本期剩余 {item.limit - count - 1}）。'
