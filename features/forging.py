"""一座器炉：开炉扣料，到期结算唯一装备。"""
from dataclasses import dataclass
from random import Random
from uuid import uuid4

from . import bounty, combat, loadout
from .character import Character, REALMS, SuccessRecorder, harvest_bonus, record_success, specialties
from .gear_catalog import NEW_CRAFT_GEAR
from .quality import GEAR, GEAR_QUALITY, canonical_equipment_name, quality_name


@dataclass(frozen=True)
class Recipe:
    key: str
    gear_key: str
    seconds: int
    ingredients: tuple[tuple[str, int], ...]

    @property
    def gear(self) -> loadout.Gear:
        return loadout.GEAR[self.gear_key]

    @property
    def main_material(self) -> str:
        # 首项是主材；灵根额外产出返还一份主材，不复制装备。
        return self.ingredients[0][0]


_NUMBERED_RECIPES = {
    1: Recipe('tempered', 'forge_tempered', 6000, (('赤铜矿', 15),)),
    2: Recipe('inkplate', 'forge_inkplate', 12000, (('铁矿', 15), ('赤铜矿', 10))),
    3: Recipe('starward', 'forge_starward', 24000, (('天陨玄晶', 5), ('灵砂', 10), ('铁矿', 5))),
    **{entry.recipe_number: Recipe(entry.key, entry.key, entry.seconds, entry.ingredients)
       for entry in NEW_CRAFT_GEAR},
}
RECIPES = tuple(_NUMBERED_RECIPES[number] for number in sorted(_NUMBERED_RECIPES))
_BY_KEY = {recipe.key: recipe for recipe in RECIPES}
_BY_SELECTOR = {value: recipe for number, recipe in _NUMBERED_RECIPES.items()
                for value in (str(number), recipe.key, recipe.gear_key, recipe.gear.name)}
PAGE_SIZE = 12
# Unfinished v0.9.1 jobs have no payment snapshot and must never refund today's costs.
_LEGACY_PAID = {
    'tempered': (('赤铜矿', 3),),
    'inkplate': (('铁矿', 3), ('赤铜矿', 2)),
    'starward': (('天陨玄晶', 1), ('灵砂', 2), ('铁矿', 1)),
}
AFFIX_CHANCE = 30
_AFFIX_POOL = tuple(combat.AFFIX_NAMES)


def _roll_affix(gear: loadout.Gear, rng: Random) -> tuple[str, int] | None:
    if rng.randrange(100) >= AFFIX_CHANCE:
        return None
    _, lower, upper = loadout.affix_tier(gear.realm)
    return _AFFIX_POOL[rng.randrange(len(_AFFIX_POOL))], lower + rng.randrange(upper - lower + 1)


def _duration(recipe: Recipe, discount: int) -> int:
    return max(1, recipe.seconds * (100 - discount) // 100)


def _ingredients(ingredients) -> str:
    return '、'.join(f'{item} ×{amount}' for item, amount in ingredients)


def _clear(player: Character) -> None:
    player.forge_recipe = player.forge_ready = player.forge_token = None
    player.forge_paid.clear()
    player.life_active.pop('forge', None)


def _recipe_page(realm: int | str | None, page: int) -> tuple[str, int, list[tuple[int, Recipe]]]:
    if isinstance(realm, str) and realm.strip() in REALMS:
        realm = REALMS.index(realm.strip())
    if realm is not None and (type(realm) is not int or not 0 <= realm < len(REALMS)):
        raise ValueError(f'器方境界可选：{"、".join(REALMS)}。')
    rows = [(number, recipe) for number, recipe in sorted(_NUMBERED_RECIPES.items())
            if realm is None or recipe.gear.realm == realm]
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    if type(page) is not int or not 1 <= page <= pages:
        raise ValueError(f'器方页码须为 1–{pages} 的整数。')
    label = '全部境界' if realm is None else REALMS[realm]
    return label, pages, rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]


def status(player: Character, now: int, *, sect_bonus: int = 0,
           realm: int | str | None = None, page: int = 1) -> str:
    """器炉状态＋一页器方；境界精确匹配，器方号不随翻页或筛选改变。"""
    from .alchemy import life_effect

    label, pages, rows = _recipe_page(realm, page)
    active = _BY_KEY.get(player.forge_recipe)
    if player.forge_recipe is None and player.forge_ready is None:
        state = '炉火未起，候君投矿开炉'
    elif active is None or player.forge_ready is None:
        state = '炼器记录无效'
    elif now < player.forge_ready:
        state = f'{active.gear.name}炼制中，距炼成还有 {player.forge_ready - now} 秒'
    else:
        state = f'{active.gear.name}已炼成，等待自动入包'
    lines = [f'器炉 1：{state}。',
             f'器方｜{label}｜第 {page}/{pages} 页',
             '发送「炼器 列表 [境界] [页码]」查阅；「炼器 <编号或名称>」开炉。']
    talents = specialties(player.root)
    discount = talents.get('炼器耗时', 0) + sect_bonus
    bonus = talents.get('炼器收获', 0)
    for number, recipe in rows:
        gear = recipe.gear
        if player.realm < gear.realm:
            access = '未解锁'
        elif recipe.gear_key in player.uniques.get('装备', ()):
            access = '已持有，不可重复炼制'
        else:
            access = '已掌握'
        quality = quality_name(GEAR, GEAR_QUALITY[recipe.gear_key])
        remainder = f'｜有缘多得余材：{recipe.main_material} ×1' if bonus else ''
        lines.append(f'{number}. {gear.name}（{gear.slot}｜{quality}｜需达{REALMS[gear.realm]}｜{access}）：'
                     f'{loadout.describe_bonus(gear.bonus)}｜耗时 {_duration(recipe, discount)} 秒｜'
                     f'耗材 {_ingredients(recipe.ingredients)}{remainder}。')
    lines.append(f'炼成时有 {AFFIX_CHANCE}% 概率获得一个随机战斗词条；同类词条只取最强。')
    if bonus:
        lines.append(f'灵根天赋｜结算成功时有 {bonus}% 概率多得余材，不额外产出装备。')
    if active is not None and player.forge_ready is not None and 'forge' in player.life_active:
        lines.append('本炉已使用生活丹，药效将在本炉结算后结束。')
    pending = life_effect(player, 'forge')
    if pending:
        lines.append(f'待用丹｜下次开炉耗时 -{pending.get("speed", 0)}%'
                     f'｜返主材概率 +{pending.get("yield", 0)} 个百分点；不改变装备与词条。')
    return '\n'.join(lines)


def start(player: Character, name: str, now: int, *, sect_bonus: int = 0) -> str:
    from .alchemy import take

    if player.forge_recipe is not None or player.forge_ready is not None:
        raise ValueError('器炉 1 仍有一炉装备，请等待本炉结算后再开炉。')
    selector = canonical_equipment_name(name.strip())
    recipe = _BY_SELECTOR.get(selector)
    if recipe is None:
        raise ValueError('未寻到此器方，单发「炼器」查看。')
    gear = recipe.gear
    if player.realm < gear.realm:
        raise ValueError(f'须达{REALMS[gear.realm]}境界，方可炼制{gear.name}。')
    if recipe.gear_key in player.uniques.get('装备', ()):
        raise ValueError(f'已持有{gear.name}，不可重复炼制，未消耗材料。')
    bag = player.stacks.get('材料', {})
    if any(bag.get(item, 0) < amount for item, amount in recipe.ingredients):
        raise ValueError(f'炼器材料未备齐：炼制{gear.name}须备 {_ingredients(recipe.ingredients)}。')
    seconds = _duration(recipe, specialties(player.root).get('炼器耗时', 0) + sect_bonus)
    for item, amount in recipe.ingredients:
        remaining = bag[item] - amount
        if remaining:
            bag[item] = remaining
        else:
            del bag[item]
    effect = take(player, 'forge')
    if effect:
        player.life_active['forge'] = effect.get('yield', 0)
        seconds = max(1, seconds * (100 - effect.get('speed', 0)) // 100)
    else:
        player.life_active.pop('forge', None)
    player.forge_recipe, player.forge_ready = recipe.key, now + seconds
    player.forge_token = uuid4().hex
    player.forge_paid = dict(recipe.ingredients)
    used = '已消耗待用丹，仅本炉生效。' if effect else ''
    return f'已开炉炼制{gear.name}。炉红矿化，静候 {seconds} 秒，炼成后自动收入背包。{used}'


def collect(player: Character, now: int, rng: Random, *, record: SuccessRecorder | None = None) -> str:
    if player.forge_recipe is None and player.forge_ready is None:
        raise ValueError('器炉 1 还是空炉，无器可取。可发送「炼器」查看器方。')
    recipe = _BY_KEY.get(player.forge_recipe)
    if recipe is None or player.forge_ready is None:
        raise ValueError('炼器记录无效。')
    gear = recipe.gear
    ready, token = player.forge_ready, player.forge_token
    if not token:
        raise ValueError('炼器记录无效。')
    if now < ready:
        raise ValueError(f'{gear.name}尚未炼成，请再候 {player.forge_ready - now} 秒。')

    owned = player.uniques.get('装备', ())
    if recipe.gear_key in owned:
        paid = tuple(player.forge_paid.items()) or _LEGACY_PAID.get(recipe.key)
        if not paid:
            raise ValueError('炼器记录缺少已扣材料，无法核对退款。')
        bag = player.stacks.setdefault('材料', {})
        for item, amount in paid:
            bag[item] = bag.get(item, 0) + amount
        _clear(player)
        return (f'已持有{gear.name}，未重复发放；已退回 {_ingredients(paid)}，'
                '器炉已清空，本炉不计悬赏进度。')

    pill_yield = player.life_active.get('forge', 0)
    extra = harvest_bonus(player.root, '炼器收获', 1, rng, extra_percent=pill_yield)
    affix = _roll_affix(gear, rng)
    player.uniques.setdefault('装备', []).append(recipe.gear_key)
    player.gear_affixes.pop(recipe.gear_key, None)
    if affix is not None:
        player.gear_affixes[recipe.gear_key] = affix
    _clear(player)
    # 悬赏统计任意配方的成功领取次数；tempered 是该目标的稳定键。
    bounty.record(player, 'forge', 'tempered')
    remainder = ''
    if extra:
        bag = player.stacks.setdefault('材料', {})
        bag[recipe.main_material] = bag.get(recipe.main_material, 0) + extra
        remainder = f'有缘多得余材：{recipe.main_material} ×{extra}。'
    record_success(record, 'forge', recipe.key, token, 1, ready)
    affix_note = f'附带词条｜{loadout.describe_affix(affix)}。' if affix else ''
    return f'炉烟敛去，器炉开盖，已取出{gear.name}，收入背包。{affix_note}{remainder}'
