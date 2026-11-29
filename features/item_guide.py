"""只读道具图鉴：不读取角色存档、当期货架或拍卖记录。"""
from dataclasses import dataclass, field
from unicodedata import normalize

from . import adventure, alchemy, auction, bounty, farming, forging, loadout, mining, secret, sect_tasks, shop, trials
from .character import REALMS
from .legacy_catalog import (FRAGMENT_CATEGORY, LEGACY_GEAR_ITEMS, LEGACY_ITEMS,
                             LEGACY_RELICS, RELIC_CATEGORY)
from .quality import (FORGE_MATERIAL, FORGE_MATERIAL_QUALITY, GEAR, GEAR_QUALITY,
                      HERB, HERB_QUALITY, LEGACY_GEAR_QUALITY, LEGACY_MANUAL_QUALITY,
                      MANUAL, MANUAL_QUALITY,
                      MATERIAL as _MATERIAL, MATERIAL_QUALITY,
                      MINERAL_TYPES, PILL, PILL_QUALITY,
                      SEED, SEED_QUALITY, canonical_equipment_name, canonical_material_name,
                      quality_name)

_MONEY = '货币'
_STONES = '灵石'
_GROUPS = (_MONEY, _MATERIAL, HERB, FORGE_MATERIAL, SEED, PILL, GEAR, MANUAL, FRAGMENT_CATEGORY, RELIC_CATEGORY)


@dataclass
class _Entry:
    name: str
    category: str
    identifier: str
    intro: str
    grade: str = ''
    use: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    selectors: list[str] = field(default_factory=list)
    number: str = ''
    pricing: str = ''
    legacy: list[str] = field(default_factory=list)
    legacy_only: bool = False


def _selector(text: str) -> str:
    return normalize('NFKC', text).strip().casefold()


def _duration(seconds: int) -> str:
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return ' '.join(f'{value} {unit}' for value, unit in
                    ((hours, '小时'), (minutes, '分钟'), (seconds, '秒')) if value)


def _ingredients(items: tuple[tuple[str, int], ...]) -> str:
    return '、'.join(f'{name} ×{amount}' for name, amount in items)


def _quantity(amount: tuple[int, int]) -> str:
    low, high = amount
    return str(low) if low == high else f'{low}～{high}'


def _bonuses(items: tuple[tuple[str, int], ...]) -> str:
    return '、'.join(f'{stat}+{amount}{"%" if stat in ("暴击率", "暴击伤害") else ""}' for stat, amount in items)


def _build_entries() -> tuple[_Entry, ...]:
    entries: dict[tuple[str, str], _Entry] = {}

    def add(category: str, key: str, name: str, intro: str, grades=None) -> _Entry:
        grade = quality_name(category, grades[key]) if grades is not None and key in grades else ''
        entry = _Entry(name, category, key, intro, grade)
        entries[category, key] = entry
        return entry

    def material(name: str) -> _Entry:
        for category in (HERB, FORGE_MATERIAL, SEED, _MATERIAL):
            if (category, name) in entries:
                return entries[category, name]
        entry = add(_MATERIAL, name, name, '可收入背包的材料。', MATERIAL_QUALITY)
        # 图鉴编号不取决于路线、掉落或配方的排列顺序。
        entry.identifier = 'mist_crystal' if name == '雾晶' else f'material:{name}'
        return entry

    stones = add(_MONEY, 'spirit_stone', _STONES, '四海商会和拍卖行使用的货币。')
    stones.use.append('在四海商会购买物品；在拍卖行出价，领先时暂扣，成交后结算。')
    for name in HERB_QUALITY:
        add(HERB, name, name, '可收入材料背包的药草。', HERB_QUALITY)
    for name in FORGE_MATERIAL_QUALITY:
        add(FORGE_MATERIAL, name, name, f'{MINERAL_TYPES[name]}，可收入材料背包。', FORGE_MATERIAL_QUALITY)
    for name in SEED_QUALITY:
        add(SEED, name, name, '可收入种子背包的种子。', SEED_QUALITY)
    seed = entries[SEED, farming.SEED_NAME]
    seed.intro = f'可在灵田种植，成熟后收获{farming.CROP_NAME}。'
    seed.selectors.extend((farming.CROP_KEY, '青灵草种子'))
    seed.use.append(f'每次消耗 1 粒在灵田种植；基础耗时 {_duration(farming.GROW_SECONDS)}，'
                    f'手动收获可得{farming.CROP_NAME} ×{farming.HARVEST_AMOUNT}。')
    seed.sources.append(f'灵田收获：{farming.SEED_RETURN_PERCENT}% 概率返还种子 ×1。')
    crop = material(farming.CROP_NAME)
    crop.selectors.append('青灵草')
    crop.sources.append(f'灵田收获：种植{seed.name}，基础产出 ×{farming.HARVEST_AMOUNT}。')

    for key, gear in loadout.GEAR.items():
        entry = add(GEAR, key, gear.name, f'可穿戴在「{gear.slot}」部位的装备。', GEAR_QUALITY)
        entry.use.append(f'达到{REALMS[gear.realm]}可装备；装备后获得{_bonuses(gear.bonus)}。')
    for key, manual in loadout.MANUALS.items():
        entry = add(MANUAL, key, manual.name, '可用于研习功法的实体秘籍。', MANUAL_QUALITY)
        entry.use.append(f'达到{REALMS[manual.realm]}、{manual.path or "不限流派"}可消耗 1 本研习；'
                         f'生效时获得{_bonuses(manual.bonus)}。')
        if manual.description:
            entry.use.append(f'被动：{manual.description}。')

    for recipe in alchemy.RECIPES:
        pill = add(PILL, recipe.name, recipe.name, '丹炉里温着的一炉药香。', PILL_QUALITY)
        pill.identifier = recipe.key
        effect = alchemy.pill_effect(recipe.key)
        if effect:
            pill.use.append(effect)
        pill.sources.append(f'炼丹：达到{REALMS[recipe.realm]}，耗材 {_ingredients(recipe.ingredients)}，'
                            f'基础耗时 {_duration(recipe.seconds)}，成丹 ×{recipe.amount}。')
        for name, amount in recipe.ingredients:
            material(name).use.append(f'炼丹：每炉{pill.name}消耗 ×{amount}。')
    for recipe in forging.RECIPES:
        gear = entries[GEAR, recipe.gear_key]
        gear.selectors.append(recipe.key)
        gear.sources.append(f'炼器：达到{REALMS[recipe.gear.realm]}，耗材 {_ingredients(recipe.ingredients)}，'
                            f'基础耗时 {_duration(recipe.seconds)}，产出 ×1。')
        for name, amount in recipe.ingredients:
            material(name).use.append(f'炼器：每炉{gear.name}消耗 ×{amount}。')

    for route in adventure.ROUTES:
        source = f'历练·{route.name}（{REALMS[route.realm]}，{route.minutes} 分钟）'
        material(route.material).sources.append(f'{source}：每趟 ×{route.minutes // route.material_interval}。')
        stones.sources.append(f'{source}：每趟 ×{route.stones}。')
    for order in bounty.BOUNTIES:
        source = f'悬赏·{order.name}（{REALMS[order.realm]}）交差'
        material(order.material).sources.append(f'{source}：×{_quantity(order.quantity)}。')
        stones.sources.append(f'{source}：×{_quantity(order.stones)}。')
    for tier, rewards in sect_tasks.WEEKLY_TIER_EXTRAS.items():
        for category, name, amount in rewards:
            reward = stones if category == '灵石' else entries[SEED, name] if category == SEED else material(name)
            reward.sources.append(f'宗门周常委托：第 {tier} 档额外奖励 ×{amount}。')
    for vein in mining.VEINS:
        source = f'采矿·{vein.name}（{REALMS[vein.realm]}，基础每轮 {_duration(vein.seconds)}）'
        ore = material(vein.material)
        ore.selectors.extend((vein.key, *vein.aliases))
        ore.sources.append(f'{source}：基础产出 ×{vein.amount}。')
        if vein.rare_percent:
            material(mining.RARE_MATERIAL).sources.append(
                f'{source}：每轮 {vein.rare_percent}% 概率额外获得 ×1。')

    for trial in trials.TRIALS.values():
        source = f'试炼·{trial.name}（{REALMS[trial.realm]}）首胜奖励。'
        for category, keys in ((GEAR, trial.gear), (MANUAL, trial.books)):
            for key in keys:
                entries[category, key].sources.append(source)
    for place in secret.MAPS:
        source = f'秘境·{place.name}（{secret.requirement_label(place)}，单人或组队）'
        for boss in (*place.guards, place.final):
            access = '（先击败任一守门首领）' if boss == place.final else ''
            boss_source = f'{source}：击败{boss.name}{access}'
            for name, amount in boss.drops:
                material(name).sources.append(
                    f'{boss_source}，材料池抽 {secret.BOSS_DROP_KINDS} 种，抽中掉落 ×{_quantity(amount)}。')
            if boss.stones:
                stones.sources.append(f'{boss_source}，另得 ×{_quantity(boss.stones)}。')
        for event in place.events:
            event_source = f'{source}：通过探索事件「{event.name}」'
            if isinstance(event, secret.Challenge):
                event_source += f'（{event.stat}检定成功）'
            for name, amount in event.drops:
                material(name).sources.append(f'{event_source}获得 ×{_quantity(amount)}。')
            if event.stones:
                stones.sources.append(f'{event_source}获得 ×{_quantity(event.stones)}。')

        chest = f'{source}：通关宝箱（每位战后存活者 {secret.CLEAR_CHEST_PERCENT}% 概率）'
        stones.sources.append(f'{chest}，开箱必得 ×{_quantity(secret.clear_chest_stones(place))}。')
        entries[SEED, secret.CLEAR_CHEST_SEED].sources.append(
            f'{chest}，可抽中种子 ×{_quantity(secret.CLEAR_CHEST_SEED_QUANTITY)}，重复装备也改发种子。')
        for key in secret.clear_chest_equipment(place):
            entries[GEAR, key].sources.append(f'{chest}，可抽中此无词条装备。')
        for name, amount in secret.clear_chest_materials(place):
            material(name).sources.append(f'{chest}，材料分支抽中时得 ×{_quantity(amount)}。')

    for product in shop.CATALOG:
        entry = entries[product.category, product.key]
        entry.number = product.number
        if product.category == GEAR:
            ingredients = shop.GEAR_MINERALS[product.key]
            basis = '等价矿料（非配方）' if product.key in shop.EQUIVALENT_MINERALS else '现有炼器配方'
            details = '、'.join(f'{name} ×{amount}（单价 {shop.MINERAL_PRICES[name]}）' for name, amount in ingredients)
            entry.pricing = (f'商会定价基准：{basis}：{details}；矿料成本 {shop.mineral_cost(ingredients)} 灵石'
                             f' ×1.1 向上取整 = {product.price} 灵石。商会与拍卖取得的是普通装备，无随机词条。')
        if shop.QUALITY_WEIGHTS.get(product.quality, 0) > 0 and product.limit > 0:
            shelf = '种子栏常驻' if product.key == farming.SEED_NAME else '轮换上架时'
            entry.sources.append(f'四海商会（{shelf}）：{product.price} 灵石／件，每期限购 {product.limit}。')
        if product.price > 0 and product.limit > 0 and auction.QUALITY_WEIGHTS.get(product.quality, 0) > 0:
            entry.sources.append('拍卖行：轮换拍品，中拍后获得。')
    def legacy_details(entry, item):
        if item.old_name != item.name and item.strategy in ('existing', 'fragment'):
            entry.selectors.append(item.old_name)
        if item.old_id and not item.key.startswith(('legacy:duplicate:', 'legacy:learned:')):
            entry.selectors.append(f'旧:{item.old_id}')
            if item.strategy != 'existing':
                entry.selectors.append(item.old_id)
        label = f'旧档物品「{item.old_name}」'
        if item.old_id:
            label += f'（旧 ID {item.old_id}）'
        entry.legacy.append(f'{label}｜旧类型：{item.old_type}｜依据：{item.source}｜{item.note}')
        if item.historical:
            entry.legacy.append(f'旧属性（只供查阅）：{item.historical}')

    from . import fragments
    for key, manual in loadout.LEGACY_MANUALS.items():
        entry = add(MANUAL, key, manual.name, '可研习登记的旧版实体秘籍。', LEGACY_MANUAL_QUALITY)
        entry.use.append('可消耗 1 本研习登记，旧功法的属性与被动均不激活。')
        entry.sources.append(f'合成：{fragments.fragment_name(manual.name)} ×{fragments.REQUIRED}。')
        entry.sources.append('秘境：击败首领时有机会取得。')
    for name, (key, manual) in fragments.catalog().items():
        entry = add(FRAGMENT_CATEGORY, name, name, f'「{manual.name}」的秘籍残篇。')
        entry.identifier = f'fragment:{key}'
        entry.use.append(f'集齐 {fragments.REQUIRED} 份可合成「{manual.name}」×1。')
        entry.sources.append('秘境：击败首领时有机会取得。')
    for item in LEGACY_ITEMS:
        if item.strategy in ('manual', 'fragment'):
            legacy_details(entries[MANUAL if item.strategy == 'manual' else FRAGMENT_CATEGORY, item.key], item)
        elif item.strategy == 'existing':
            if item.category == '材料':
                entry = material(item.key)
            else:
                entry = entries[item.category, item.key]
            legacy_details(entry, item)
    for key, gear in loadout.LEGACY_GEAR.items():
        entry = add(GEAR, key, gear.name, f'可穿戴在「{gear.slot}」部位的旧档装备。', LEGACY_GEAR_QUALITY)
        entry.legacy_only = True
        entry.use.append(f'达到{loadout.gear_requirement_label(key, gear)}可装备；装备后获得{_bonuses(gear.bonus)}。')
        legacy_details(entry, LEGACY_GEAR_ITEMS[key])
    for key, item in LEGACY_RELICS.items():
        entry = add(RELIC_CATEGORY, key, item.name, '来自旧档的历史收藏。')
        entry.legacy_only = True
        entry.use.append('仅收藏与查阅。不提供装备、用药、种植、研习或生产效果。')
        legacy_details(entry, item)
    return tuple(entries.values())


_ENTRIES = _build_entries()
_BY_SELECTOR = {_selector(selector): entry for entry in _ENTRIES
                for selector in (entry.name, entry.identifier, entry.number, *entry.selectors) if selector}
# 图鉴仅提供退役种子的用户查询提示，不转换存档。
_RETIRED = frozenset(('速生灵草种子', '丰产灵草种子', 'qingling-quick', 'qingling-abundant', '302', '303'))


_PAGE_SIZE = 12


def list_entries(category: str, page: int = 1, grade: str = '') -> str:
    category = {'草药': HERB, '矿物': FORGE_MATERIAL, '炼器材料': FORGE_MATERIAL}.get(category, category)
    if category not in _GROUPS or type(page) is not int or page < 1:
        raise ValueError('用法：道具 列表 <类别> [页码] [凡/黄/玄/地/天/圣/帝]。')
    grade = grade.removesuffix('品')
    if grade and grade not in ('凡', '黄', '玄', '地', '天', '圣', '帝'):
        raise ValueError('品阶请选择凡、黄、玄、地、天、圣、帝。')
    rows = [entry for entry in _ENTRIES if entry.category == category and (not grade or entry.grade == grade + '品')]
    if not rows:
        return f'图鉴｜{category}暂无符合条件的条目。'
    pages = (len(rows) + _PAGE_SIZE - 1) // _PAGE_SIZE
    if page > pages:
        raise ValueError(f'此分类共有 {pages} 页，请换个页码。')
    lines = [f'道具图鉴｜{category}{" · " + grade + "品" if grade else ""}｜第 {page}/{pages} 页，共 {len(rows)} 种']
    for entry in rows[(page - 1) * _PAGE_SIZE:page * _PAGE_SIZE]:
        lines.append(f'{entry.name}（{entry.number or entry.identifier}）' + (f'｜{entry.grade}' if entry.grade else ''))
    return '\n'.join(lines)


def _index() -> str:
    lines = ['道具图鉴｜输入名称、商会货号或图鉴编号查询。',
             '书页有些厚，慢慢翻。「道具 列表 <类别> [页码] [品阶]」，如「道具 列表 药草 1 帝」。']
    for group in _GROUPS:
        entries = [entry for entry in _ENTRIES if entry.category == group]
        if entries:
            names = '、'.join(f'{entry.name}（{entry.number or entry.identifier}）' for entry in entries[:2])
            lines.append(f'{group}（{len(entries)} 种）：{names}' + ('等' if len(entries) > 2 else ''))
    return '\n'.join(lines)


def describe(name: str) -> str:
    """按名称、稳定编号或旧别名返回纯文本图鉴；留空查看索引。"""
    selector = _selector(name)
    if not selector:
        return _index()
    retired = selector in _RETIRED
    if retired:
        selector = _selector(farming.SEED_NAME)
    canonical = canonical_material_name(canonical_equipment_name(selector))
    entry = _BY_SELECTOR.get(canonical)
    if entry is None:
        return '未找到此道具。留空查看图鉴索引，再按物品名称或编号查询。'

    grade = f'·{entry.grade}' if entry.grade else ''
    number = f'｜商会货号 {entry.number}' if entry.number else ''
    lines = [f'道具图鉴｜{entry.name}｜{entry.category}{grade}',
             f'图鉴编号：{entry.identifier}{number}']
    if retired:
        lines.append(f'旧条目已退役，不再单独提供；当前可获取{entry.name}。')
    status = '仅旧档继承' if entry.legacy_only else '获取已开放' if entry.sources else '获取尚未开放'
    lines.extend((f'状态：{status}', f'介绍：{entry.intro}',
                  '用途：' + (' '.join(entry.use) or '尚未开放（暂无已实装的配方或直接使用效果）。')))
    if entry.pricing:
        lines.append(entry.pricing)
    lines.extend(entry.legacy)
    lines.append('来源：')
    fallback = '旧档导入，不进入现行商会、拍卖或掉落。' if entry.legacy_only else '尚无已开放的获取途径。'
    lines.extend(f'· {source}' for source in (entry.sources or (fallback,)))
    return '\n'.join(lines)
