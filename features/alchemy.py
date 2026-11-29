"""单炉串行炼制同一张丹方；到期由后台逐炉结算。"""
from dataclasses import dataclass
from random import Random
from uuid import uuid4

from . import bounty
from .character import (Character, PILL_STAT_CAPS, REALMS, XP_SCALE, SuccessRecorder, harvest_bonus,
                        record_success, specialties, stage_label)
from .farming import CROP_NAME
from .quality import PILL, Quality, quality_name

QI_PILL = '聚气丹'
BREAKTHROUGH_PILL = '破境丹'
QI_PILL_XP = 10 * XP_SCALE
BREAKTHROUGH_PILL_BONUS = 3
MAX_BATCH = 99
PAGE_SIZE = 5


@dataclass(frozen=True)
class Recipe:
    key: str
    name: str
    realm: int
    seconds: int
    ingredients: tuple[tuple[str, int], ...]
    amount: int = 1
    quality: Quality = Quality.COMMON
    xp: int = 0  # 整点修为，结算时乘 XP_SCALE。
    retreat_percent: int = 0
    retreat_minutes: int = 0
    stone_cost: int = 0
    breakthrough_bonus: int = 0
    breakthrough_targets: tuple[tuple[int, int], ...] = ()  # 可冲击的目标境界与小阶段。
    life_kind: str | None = None
    life_speed: int = 0
    life_yield: int = 0
    battle_stats: tuple[tuple[str, int], ...] = ()
    permanent_stat: tuple[str, int] | None = None


_LEGACY_RECIPES = (
    # 旧炉次、丹方序号与背包名称均沿用；新增丹方只追加在后面。
    Recipe('qi', QI_PILL, 0, 5 * 60, ((CROP_NAME, 2),), xp=QI_PILL_XP // XP_SCALE),
    Recipe('breakthrough', BREAKTHROUGH_PILL, 1, 15 * 60, ((CROP_NAME, 5), ('紫须草', 2)),
           quality=Quality.UNCOMMON, breakthrough_bonus=BREAKTHROUGH_PILL_BONUS,
           breakthrough_targets=((2, 0), (3, 0))),
    Recipe('dew-breath', '凝露丹', 0, 8 * 60, ((CROP_NAME, 2), ('绣雾芹', 2)), xp=30),
    Recipe('sitting-mind', '静心丹', 0, 10 * 60, ((CROP_NAME, 2), ('纸灯苔', 2)),
           retreat_percent=25, retreat_minutes=60),
    Recipe('stove-yang', '暖阳丹', 0, 12 * 60, (('石灶蒿', 2), ('鼠灯蕨', 1)),
           xp=20, retreat_percent=50, retreat_minutes=30),
    Recipe('spirit-ignition', '引灵丹', 0, 18 * 60, ((CROP_NAME, 3), ('抱火葵', 1)),
           quality=Quality.UNCOMMON, xp=90, stone_cost=40),
    Recipe('jade-marrow', '玉髓丹', 1, 20 * 60, (('紫须草', 2), ('银唇丁香', 2)),
           quality=Quality.UNCOMMON, xp=135),
    Recipe('spring-breath', '听泉丹', 1, 25 * 60, (('听泉藿', 2), ('绣雾芹', 2)),
           quality=Quality.UNCOMMON, retreat_percent=45, retreat_minutes=180),
    Recipe('dragon-rest', '伏龙丹', 1, 30 * 60, (('伏蛰菖蒲', 2), ('抱火葵', 1), (CROP_NAME, 3)),
           quality=Quality.UNCOMMON, retreat_percent=110, retreat_minutes=70),
    Recipe('vein-light', '照脉丹', 1, 35 * 60, (('照脉藤', 1), ('紫须草', 2)),
           quality=Quality.RARE, xp=80, retreat_percent=60, retreat_minutes=140),
    Recipe('moon-marrow', '月魄丹', 1, 40 * 60, (('月露芝', 2), ('夜潮海乳', 1)),
           quality=Quality.RARE, xp=280, stone_cost=120),
    Recipe('dream-tortoise', '梦龟丹', 2, 50 * 60, (('羚梦芝', 2), ('听泉藿', 2)),
           quality=Quality.RARE, retreat_percent=65, retreat_minutes=360),
    Recipe('bone-renewal', '醒骨丹', 2, 55 * 60, (('醒骨芦', 2), ('照脉藤', 2)),
           quality=Quality.RARE, xp=450),
    Recipe('cloud-stillness', '泊云丹', 2, 65 * 60, (('泊云桫椤', 1), ('夜潮海乳', 2)),
           quality=Quality.EPIC, xp=220, retreat_percent=140, retreat_minutes=120),
    Recipe('tide-turning', '回潮丹', 2, 75 * 60, (('回潮雪藕', 1), ('雨母姜', 1), ('照脉藤', 2)),
           quality=Quality.EPIC, retreat_percent=100, retreat_minutes=420),
    Recipe('golden-crow', '金乌丹', 2, 90 * 60, (('牵曜扶桑', 1), ('九叶还魂草', 1)),
           quality=Quality.LEGENDARY, xp=1050, stone_cost=450),
    Recipe('dipper-watch', '守斗丹', 3, 100 * 60, (('北斗沉香', 1), ('泊云桫椤', 1), ('羚梦芝', 2)),
           quality=Quality.LEGENDARY, retreat_percent=95, retreat_minutes=900),
    Recipe('hanging-sun', '悬阳丹', 3, 120 * 60, (('悬日桂蕊', 1), ('雨母姜', 1), ('抱火葵', 3)),
           quality=Quality.LEGENDARY, xp=600, retreat_percent=210, retreat_minutes=270),
    Recipe('nine-calamities', '九劫丹', 3, 180 * 60, (('九劫息壤芝', 1), ('醒骨芦', 2), ('紫须草', 4)),
           quality=Quality.SACRED, xp=2400, stone_cost=1000),
    Recipe('eternal-spring', '长生丹', 3, 240 * 60, (('一念枯荣椿', 1), ('回潮雪藕', 1), ('月露芝', 2)),
           quality=Quality.SACRED, xp=800, retreat_percent=130, retreat_minutes=1440),
)
# 丹方 ID 与药名皆为持久身份；不要因调序而改动。专用冲关丹按目标精确匹配。
_GATE_RECIPES = (
    Recipe('foundation-gate', '筑基丹', 0, 25 * 60, (('灵草', 6), ('紫须草', 2), ('伏蛰菖蒲', 1)),
           quality=Quality.UNCOMMON, breakthrough_bonus=6, breakthrough_targets=((1, 0),)),
    Recipe('gold-core-gate', '凝金丹', 1, 45 * 60, (('照脉藤', 2), ('雨母姜', 1), ('紫须草', 3)),
           quality=Quality.RARE, breakthrough_bonus=7, breakthrough_targets=((2, 0),)),
    Recipe('nascent-soul-gate', '结婴丹', 2, 80 * 60, (('牵曜扶桑', 1), ('泊云桫椤', 2), ('醒骨芦', 2)),
           quality=Quality.LEGENDARY, breakthrough_bonus=8, breakthrough_targets=((3, 0),)),
    Recipe('nascent-nurture-gate', '养婴丹', 3, 90 * 60, (('还魄青鸾蕊', 1), ('北斗沉香', 1), ('羚梦芝', 2)),
           quality=Quality.SACRED, breakthrough_bonus=7, breakthrough_targets=((3, 1),)),
    Recipe('nascent-spirit-gate', '化婴丹', 3, 130 * 60, (('诸天独息兰', 1), ('悬日桂蕊', 1), ('鸣砂钵菇', 2)),
           quality=Quality.IMPERIAL, breakthrough_bonus=9, breakthrough_targets=((3, 2),)),
)

# 每种生活技艺依次有：入门加速、入门增产、三阶兼效。药效不影响装备词条或稀有旁产。
_LIFE_TIERS = ((0, 10, 0, 15, 0), (0, 13, 1, 0, 35), (1, 23, 2, 20, 30),
               (2, 45, 3, 30, 55), (3, 76, 4, 40, 80))
_LIFE_ROWS = {
    'farm': (
        ('spring-bed', '春畦丹', '坪荫罗裙叶', '莲盆小荇'),
        ('lush-shoot', '丰苗丹', '伏蛰菖蒲', '凫脚白菖'),
        ('ripen-grain', '催穗丹', '通月覆盆子', '三梭荸荠'),
        ('hundred-fields', '百畦丹', '叠岭仙龟苔', '茶烟清响叶'),
        ('four-seasons-field', '四时青圃丹', '牵牛饮河桑', '岚眼伏莲根'),
    ),
    'mine': (
        ('read-vein', '行脉丹', '石轮飞廉', '描金井藓'),
        ('gather-ore', '聚矿丹', '石罅皂荚', '砧履青苔'),
        ('tap-rock', '叩岩丹', '鸣砂钵菇', '银唇丁香'),
        ('split-mountain', '开山丹', '壁月金钱蕨', '泥心回音蕈'),
        ('all-veins', '万脉归藏丹', '牧星蓬', '赤汞火萍'),
    ),
    'forge': (
        ('warm-smithy', '煨炉丹', '石灶蒿', '鼠灯蕨'),
        ('save-slag', '凝渣丹', '抱火葵', '铁剪野苋'),
        ('ring-hammer', '振锤丹', '扣弦络石', '落炭凤仙'),
        ('hammer-aurora', '铸霞丹', '烫霞松脂', '星火伏椿芝'),
        ('divine-smithfire', '千锻神火丹', '日珥离壳梨', '灼泉龙葵'),
    ),
    'brew': (
        ('tend-fire', '养火丹', '纸灯苔', '铃口桔梗'),
        ('full-cauldron', '盈炉丹', '飞絮山茶', '绣雾芹'),
        ('part-flames', '分焰丹', '拂烟银耳', '煨香山栀'),
        ('flowing-aurora', '流霞丹', '丹炉蜕香木', '鹘砂灯心茎'),
        ('turning-cauldron', '九转炉心丹', '龙尾朱柿', '炎泽朱笔菇'),
    ),
}
_LIFE_RECIPES = tuple(
    Recipe(key, name, realm, minutes * 60, ((main, 1), (support, 2)), quality=Quality(grade),
           life_kind=kind, life_speed=speed, life_yield=extra)
    for kind, rows in _LIFE_ROWS.items()
    for (key, name, main, support), (realm, minutes, grade, speed, extra) in zip(rows, _LIFE_TIERS, strict=True)
)

# 战斗丹炼制有门槛，药力可由任意境界承受。不占永久属性上限。
_BATTLE_ROWS = (
    ('gather-blood', '聚血丹', 0, 12, 0, '奶釉麦冬', '石灶蒿', (('气血', 20),)),
    ('return-spirit', '还灵丹', 0, 13, 0, '碎竹黄精', '纸灯苔', (('灵力', 10),)),
    ('rouse-force', '振力丹', 0, 14, 0, '白露草', '瓦脊青蓬', (('物攻', 5),)),
    ('chant-flame', '炽咒丹', 0, 16, 1, '立夏灯笼花', '鼠灯蕨', (('法攻', 5),)),
    ('shadow-step', '踏影丹', 1, 20, 1, '啼晓鸢尾', '坪荫罗裙叶', (('速度', 4),)),
    ('ironward', '铁骨丹', 1, 22, 1, '暖炉芙蓉', '绣雾芹', (('物防', 6),)),
    ('ward-mind', '护魄丹', 1, 27, 2, '听潮龙须藻', '听泉藿', (('法防', 6),)),
    ('broken-star', '碎星丹', 1, 35, 2, '裂瓦眠菌', '伏蛰菖蒲', (('物攻', 8), ('速度', 2))),
    ('clear-night-guard', '澄夜丹', 2, 42, 3, '渡夜瓷灯花', '夜潮海乳', (('气血', 32), ('法防', 9))),
    ('thunderheart', '雷心丹', 2, 49, 3, '伏焰乌梅', '醒骨芦', (('法攻', 12), ('灵力', 15))),
    ('rainbow-edge', '贯虹丹', 2, 60, 4, '白虹鹤柰', '雨母姜', (('物攻', 14), ('暴击率', 4))),
    ('warring-soul', '斗魂丹', 3, 90, 5, '照孽赤桦髓', '龙尾朱柿', (('法攻', 18), ('暴击伤害', 12))),
    ('worldseal-guard', '镇界丹', 3, 145, 6, '穹庐负界槲', '九劫息壤芝',
     (('气血', 70), ('物防', 15), ('法防', 15))),
)
_BATTLE_RECIPES = tuple(
    Recipe(key, name, realm, minutes * 60, ((main, 1), (support, 2)), quality=Quality(grade), battle_stats=bonus)
    for key, name, realm, minutes, grade, main, support, bonus in _BATTLE_ROWS
)

# 双档永久丹共享同一项上限，不可用换丹绕过。低阶为入门滋养，高阶为洗炼。
_PERMANENT_ROWS = (
    ('blood', '生元丹', '不灭血髓丹', '银须山药', '无垢琉璃藕', '雨母姜', '气血', 5, 16),
    ('spirit', '汇泉丹', '灵海开潮丹', '河埂苓块', '白昼幽泉盏', '泊云桫椤', '灵力', 3, 8),
    ('physical', '壮筋丹', '擎山丹', '朱檐丹绣球', '一念枯荣椿', '炎泽朱笔菇', '物攻', 1, 4),
    ('spell', '透灵丹', '九霄引雷丹', '黑釉火棘', '寂雷免生蕈', '伏焰乌梅', '法攻', 1, 4),
    ('armor', '淬皮丹', '金刚洗髓丹', '石罅皂荚', '不染蒲根', '壁月金钱蕨', '物防', 1, 3),
    ('ward', '固识丹', '鹤影护元丹', '溪胆茴芹', '澄心鹤影莲', '解梦砧花', '法防', 1, 3),
    ('speed', '轻身丹', '掠天丹', '银丝薄荷', '晷外烛花', '凌霞羽橘', '速度', 1, 3),
    ('critical', '破绽丹', '寸锋穿星丹', '雨线花椒', '未名劫芽', '霄漏银蒺', '暴击率', 1, 3),
    ('critical-power', '截锋丹', '碎界无极丹', '斑鳐藨根', '太初开阖籽', '寒芒天枣', '暴击伤害', 2, 6),
)
_PERMANENT_RECIPES = tuple(
    recipe
    for key, basic, refined, main, rare, support, stat, lower, upper in _PERMANENT_ROWS
    for recipe in (
        Recipe(f'nourish-{key}', basic, 0, 20 * 60, ((CROP_NAME, 4), (main, 2)),
               quality=Quality.UNCOMMON, permanent_stat=(stat, lower)),
        Recipe(f'refine-{key}', refined, 3, 140 * 60, ((rare, 1), (support, 2), (main, 3)),
               quality=Quality.IMPERIAL if stat in ('速度', '暴击率', '暴击伤害') else Quality.SACRED,
               permanent_stat=(stat, upper)),
    )
)

RECIPES = _LEGACY_RECIPES + _GATE_RECIPES + _LIFE_RECIPES + _BATTLE_RECIPES + _PERMANENT_RECIPES
_BY_KEY = {recipe.key: recipe for recipe in RECIPES}
_BY_NAME = {recipe.name: recipe for recipe in RECIPES}
PILL_QUALITY = {recipe.name: recipe.quality for recipe in RECIPES}
PAGE_COUNT = (len(RECIPES) + PAGE_SIZE - 1) // PAGE_SIZE


def pill_recipe(name_or_key: str) -> Recipe | None:
    """查丹药元数据：接受背包名称或丹方 ID，不把序号当物品 ID。"""
    selector = name_or_key.strip()
    return _BY_NAME.get(selector) or _BY_KEY.get(selector)


def _describe_stats(bonuses: tuple[tuple[str, int], ...]) -> str:
    return '、'.join(f'{stat} +{amount}{" 个百分点" if stat.startswith("暴击") else ""}' for stat, amount in bonuses)


def life_effect(player: Character, kind: str) -> dict[str, int]:
    """Read a prepared activity dose, without consuming or checking whether a job can start."""
    name = player.life_pills.get(kind)
    recipe = _BY_NAME.get(name)
    if recipe is None or recipe.life_kind != kind or player.stacks.get('丹药', {}).get(name, 0) < 1:
        return {}
    return {effect: value for effect, value in (('speed', recipe.life_speed), ('yield', recipe.life_yield)) if value}


def consume_pill(player: Character, name: str) -> None:
    pills = player.stacks.get('丹药', {})
    count = pills.get(name, 0)
    if count < 1:
        raise ValueError(f'背包没有{name}。')
    if count == 1:
        del pills[name]
    else:
        pills[name] = count - 1


def take(player: Character, kind: str) -> dict[str, int]:
    """At a validated start, spend the prepared activity dose and return its detached effects."""
    effects = life_effect(player, kind)
    name = player.life_pills.pop(kind, None)
    if effects:
        consume_pill(player, name)
    return effects


def snapshot_battle_pill(player: Character) -> dict | None:
    recipe = _BY_NAME.get(player.battle_pill)
    if recipe is None or not recipe.battle_stats:
        return None
    return {'name': recipe.name, 'token': player.battle_pill_token, 'stats': dict(recipe.battle_stats)}


def consume_battle_pill(player: Character, snapshot: dict | None) -> bool:
    """Commit the same prepared dose after its snapshot was used in a committed battle."""
    if (not snapshot or not player.battle_pill or snapshot.get('name') != player.battle_pill
            or snapshot.get('token') != player.battle_pill_token):
        return False
    player.battle_pill = player.battle_pill_token = None
    return True


def battle_bonus(player: Character, consume: bool = False) -> dict[str, int]:
    """Only battle deltas; never call from the player's standing stat panel."""
    snapshot = snapshot_battle_pill(player)
    if snapshot is None:
        return {}
    if consume:
        consume_battle_pill(player, snapshot)
    return snapshot['stats']


def pill_effect(name_or_key: str) -> str | None:
    """供图鉴、背包等只读界面复用的实际服用效果。"""
    recipe = pill_recipe(name_or_key)
    if recipe is None:
        return None
    if recipe.name == BREAKTHROUGH_PILL:
        return (f'筑基后冲击更高的大境界时，成功率 +{BREAKTHROUGH_PILL_BONUS} 个百分点（小关不可用）。'
                '可先用「服丹 破境丹」叠加，或「突破 用丹」当场再服一枚。冲关后药力清空，不降低死亡率。')
    if recipe.breakthrough_bonus:
        targets = '、'.join(stage_label(*target) for target in recipe.breakthrough_targets)
        return (f'仅用于冲击{targets}，成功率 +{recipe.breakthrough_bonus} 个百分点。'
                f'可先用「服丹 {recipe.name}」叠加，或「突破 {recipe.name}」当场再服一枚。'
                '冲关后药力清空，不降低死亡率。')
    if recipe.battle_stats:
        return f'任意境界可服。下一场战斗{_describe_stats(recipe.battle_stats)}，不叠加，不影响常驻属性。'
    parts = []
    if recipe.name != QI_PILL and recipe.realm:
        parts.append(f'须达{REALMS[recipe.realm]}方可服用。')
    if recipe.life_kind:
        effects = []
        if recipe.life_speed:
            effects.append(f'耗时 −{recipe.life_speed}%')
        if recipe.life_yield:
            effects.append(f'额外返还主材概率 +{recipe.life_yield} 个百分点' if recipe.life_kind == 'forge'
                           else f'主产量 +{recipe.life_yield}%（零头按概率额外产出）')
        scope = {'farm': '下次种植', 'mine': '下次开矿的首轮', 'forge': '下次炼器', 'brew': '下次炼丹整批'}
        parts.append(f'{scope[recipe.life_kind]}：{"，".join(effects)}。同类不叠加，成功开工才扣丹。')
    if recipe.permanent_stat:
        stat, _ = recipe.permanent_stat
        unit = ' 个百分点' if stat.startswith('暴击') else ''
        parts.append(f'永久{_describe_stats((recipe.permanent_stat,))}；同属性合计上限 '
                     f'{PILL_STAT_CAPS[stat]}{unit}，重生后清除。')
    if recipe.stone_cost:
        parts.append(f'服用须消耗 {recipe.stone_cost} 灵石引药。')
    if recipe.xp:
        parts.append(f'服用 1 枚立即增加修为 {recipe.xp}。')
    if recipe.retreat_percent:
        parts.append(f'下次单人闭关前 {recipe.retreat_minutes} 分钟的修为速率 +{recipe.retreat_percent}%；'
                     '药效不叠加，不作用于双修，出关即散。')
    return ''.join(parts)


def _duration(player: Character, recipe: Recipe, sect_bonus: int, speed: int = 0) -> int:
    discount = specialties(player.root).get('炼丹耗时', 0) + sect_bonus
    natural_seconds = max(1, recipe.seconds * (100 - discount) // 100)
    return max(1, natural_seconds * (100 - speed) // 100)


def _ingredients(recipe: Recipe, count: int = 1) -> str:
    return '、'.join(f'{item} ×{amount * count}' for item, amount in recipe.ingredients)


def _pending(player: Character) -> int:
    # 旧存档只有一次预约，不据当前灵根或宗门重新计算期限。
    if type(player.brew_remaining) is int and player.brew_remaining == 0 and player.brew_seconds is None:
        return 1
    if (type(player.brew_remaining) is not int or not 1 <= player.brew_remaining <= MAX_BATCH
            or type(player.brew_seconds) is not int or player.brew_seconds < 1):
        raise ValueError('炼丹批次记录无效。')
    return player.brew_remaining


def status(player: Character, now: int, *, sect_bonus: int = 0, page: int = 1) -> str:
    if type(page) is not int or not 1 <= page <= PAGE_COUNT:
        raise ValueError(f'丹方页码须为 1～{PAGE_COUNT} 的整数。')
    active = _BY_KEY.get(player.brew_recipe)
    if player.brew_recipe is None and player.brew_ready is None:
        state = '炉火未起，可开炉炼丹'
    elif active is None or player.brew_ready is None:
        state = '炼丹记录无效'
    elif now < player.brew_ready:
        state = f'{active.name}炼制中，距丹成还有 {player.brew_ready - now} 秒'
    else:
        state = f'{active.name}已炼成，等待自动收入背包'
    if active is not None and player.brew_ready is not None:
        try:
            pending = _pending(player)
        except ValueError:
            state = '炼丹批次记录无效'
        else:
            if pending > 1:
                last = player.brew_ready + (pending - 1) * player.brew_seconds
                state += f'；尚余 {pending} 炉，末炉预计还需 {max(0, last - now)} 秒'
    lines = [f'丹炉 1：{state}。',
             f'丹方｜第 {page}/{PAGE_COUNT} 页｜「炼丹 页 <页码>」翻阅；'
             f'「炼丹 <丹方> [炉次]」开炉（单批最多 {MAX_BATCH} 炉）。']
    if active is not None and player.brew_ready is not None and 'brew' in player.life_active:
        lines.append('本批开炉时已锁定炼丹药效。')
    effects = life_effect(player, 'brew')
    if effects:
        name = player.life_pills['brew']
        lines.append(f'待用药效｜{name}：{pill_effect(name)}')
    first = (page - 1) * PAGE_SIZE
    for number, recipe in enumerate(RECIPES[first:first + PAGE_SIZE], first + 1):
        realm = REALMS[recipe.realm]
        access = '已掌握' if player.realm >= recipe.realm else f'达{realm}后自动掌握'
        grade = quality_name(PILL, recipe.quality)
        lines.append(f'{number}. {recipe.name}（{grade}·{realm}｜{access}）：'
                     f'耗时 {_duration(player, recipe, sect_bonus, effects.get("speed", 0))} 秒｜耗材 {_ingredients(recipe)}｜成丹 ×{recipe.amount}。')
    bonus = specialties(player.root).get('炼丹收获', 0)
    if bonus:
        lines.append(f'灵根天赋｜成丹产量 +{bonus}%（零头按概率额外成丹）。')
    return '\n'.join(lines)


def start(player: Character, name: str, now: int, *, count: int = 1, sect_bonus: int = 0) -> str:
    if player.brew_recipe is not None or player.brew_ready is not None:
        raise ValueError('丹炉 1 仍有炼制中的炉次，请待本批成丹自动入包。')
    if type(count) is not int or not 1 <= count <= MAX_BATCH:
        raise ValueError(f'炉次须为 1–{MAX_BATCH} 的整数。')
    selector = name.strip()
    recipe = next((recipe for number, recipe in enumerate(RECIPES, 1)
                   if selector in (str(number), recipe.name, recipe.key)), None)
    if recipe is None:
        raise ValueError('未寻到此丹方，单发「炼丹」查看可用丹方。')
    if player.realm < recipe.realm:
        raise ValueError(f'须达{REALMS[recipe.realm]}境界，方能自动掌握{recipe.name}的丹方。')
    bag = player.stacks.get('材料', {})
    if any(bag.get(item, 0) < amount * count for item, amount in recipe.ingredients):
        raise ValueError(f'炼丹材料未备齐：炼制{recipe.name}须备 {_ingredients(recipe, count)}。')
    effects = life_effect(player, 'brew')
    seconds = _duration(player, recipe, sect_bonus, effects.get('speed', 0))
    token = uuid4().hex
    for item, amount in recipe.ingredients:
        remaining = bag[item] - amount * count
        if remaining:
            bag[item] = remaining
        else:
            del bag[item]
    player.brew_recipe, player.brew_ready = recipe.key, now + seconds
    player.brew_token = token
    player.brew_remaining, player.brew_seconds = count, seconds
    effects = take(player, 'brew')
    if effects:
        player.life_active['brew'] = effects.get('yield', 0)
    else:
        player.life_active.pop('brew', None)
    if count == 1:
        return f'已开炉炼制{recipe.name}，静候 {seconds} 秒，丹成后自动入包，并尝试私聊提醒。'
    return (f'已开炉炼制{recipe.name}共 {count} 炉，耗材已一次扣清。每炉 {seconds} 秒，'
            f'依次结算入包并尝试私聊提醒；末炉预计 {seconds * count} 秒后完成。')


def collect(player: Character, now: int, rng: Random, *, record: SuccessRecorder | None = None) -> str:
    if player.brew_recipe is None and player.brew_ready is None:
        raise ValueError('丹炉 1 还是空炉，无丹可取。可发送「炼丹」查看丹方。')
    recipe = _BY_KEY.get(player.brew_recipe)
    if recipe is None or player.brew_ready is None:
        raise ValueError('炼丹记录无效。')
    ready, token = player.brew_ready, player.brew_token
    if not token:
        raise ValueError('炼丹记录无效。')
    if now < ready:
        raise ValueError(f'{recipe.name}尚未炼成，请再候 {player.brew_ready - now} 秒。')
    pending = _pending(player)
    medicine = player.life_active.get('brew', 0)
    bonus = harvest_bonus(player.root, '炼丹收获', recipe.amount, rng, extra_percent=medicine)
    amount = recipe.amount + bonus
    bag = player.stacks.setdefault('丹药', {})
    bag[recipe.name] = bag.get(recipe.name, 0) + amount
    if pending > 1:
        player.brew_ready = ready + player.brew_seconds
        player.brew_remaining = pending - 1
    else:
        player.brew_recipe = player.brew_ready = player.brew_token = None
        player.brew_remaining, player.brew_seconds = 0, None
        player.life_active.pop('brew', None)
    bounty.record(player, 'brew', recipe.key, amount)
    # 首炉按剩余数标记，后续依次递减；单炉保留旧事件键和一炉一账。
    record_success(record, 'brew', recipe.key, token, amount, ready,
                   cycle=pending if pending > 1 else None)
    source = '天赋／药效' if medicine and specialties(player.root).get('炼丹收获', 0) else ('药效' if medicine else '天赋')
    talent = f'（{source}额外 +{bonus}）' if bonus else ''
    return f'丹炉开盖，已取出{recipe.name} ×{amount}{talent}，收入背包。'
