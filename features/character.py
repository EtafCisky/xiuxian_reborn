"""角色资料、灵根专长与确定性基础属性。"""
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import accumulate
from random import Random

from .legacy_catalog import FRAGMENT_CATEGORY, RELIC_CATEGORY

PATHS = ('灵修', '体修')
REALMS = ('炼气', '筑基', '金丹', '元婴')
STAGE_NAMES = (tuple(f'{number}层' for number in '一二三四五六七八九'),) + (('前期', '中期', '后期'),) * 3
REALM_START_RANKS = (0, 9, 12, 15)
# Store hundredths as integers; the player sees one cultivation point per 100 units.
XP_SCALE = 100
XP_PER_RETREAT_MINUTE = XP_SCALE
STAGE_INCREMENTS = (3000, 3300, 3600, 3900, 4200, 4500, 4800, 5100, 5400,
                    9000, 10500, 12000, 24000, 27000, 30000, 36000, 42000)
STAGE_THRESHOLDS = (0, *accumulate(increment * 10 for increment in STAGE_INCREMENTS))
REALM_THRESHOLDS = tuple(STAGE_THRESHOLDS[rank] for rank in REALM_START_RANKS)
# Realm anchors for the current base-stat scaling curve.
_COMBAT_XP_ANCHORS = (0, 60, 240, 720)


def format_xp(amount: int) -> str:
    whole, fraction = divmod(amount, XP_SCALE)
    return (f'{whole}.{fraction:02d}'.rstrip('0') if fraction else str(whole))
STANDARD = {'火': '炼丹耗时', '木': '种植耗时', '金': '炼器耗时', '土': '灵矿周期', '水': '双修收益'}
VARIANTS = {'雷': '火金', '冰': '水土', '风': '木金'}
YIELD_SPECIALTIES = ('种植收获', '炼丹收获', '挖矿收获', '炼器收获')
YIELD_BONUS_PERCENT = 20
# 权重和强度均为开发版参数；先抽稀有度，再在该档内抽一个灵根。
ROOT_TIERS = (
    (('金木火土', '木水火土', '金水火土', '金木水土', '金木水火'), 45, 0),
    (('金木', '金水', '金火', '金土', '木水', '木火', '木土', '水火', '水土', '火土'), 33, 300),
    (tuple(STANDARD), 16, 600),
    ((*VARIANTS, '光', '暗'), 6, 900),
)
_SPECIAL_ROOT_WEIGHTS = (3, 3, 3, 1, 1)  # 雷、冰、风、光、暗
_HEAVENLY_ROOT_SUFFIX = '天灵根'
_HEAVENLY_BONUS_BP = 200
_HEAVENLY_BASE_ROOTS = {root + _HEAVENLY_ROOT_SUFFIX: root for roots, _, _ in ROOT_TIERS[2:] for root in roots}
ROOT_BONUS_BP = {root: bp for roots, _, bp in ROOT_TIERS for root in roots}
ROOT_BONUS_BP.update({name: ROOT_BONUS_BP[base] + _HEAVENLY_BONUS_BP for name, base in _HEAVENLY_BASE_ROOTS.items()})
STACKS = ('灵石', '材料', '种子', '丹药', '实体秘籍', FRAGMENT_CATEGORY, RELIC_CATEGORY)
UNIQUES = ('装备', '已研习秘籍', '已学丹方')
# Permanent pill cap per stat, in the stat's displayed units (pp for crit stats).
PILL_STAT_CAPS = {'气血': 60, '灵力': 30, '物攻': 15, '法攻': 15, '物防': 12, '法防': 12,
                  '速度': 8, '暴击率': 8, '暴击伤害': 20}
BODIES = ('先天道体', '神圣体质')
BODY_CHANCE_PER_MILLION = 1000


@dataclass
class Character:
    name: str
    path: str
    root: str
    body: str | None = None
    realm: int = 0
    cultivation: int = 0
    retreat_since: int | float | None = None
    stacks: dict[str, dict[str, int]] = field(default_factory=dict)
    uniques: dict[str, list[str]] = field(default_factory=dict)
    equipped: dict[str, str] = field(default_factory=dict)
    completed_trials: list[str] = field(default_factory=list)
    adventure_route: str | None = None
    adventure_since: int | None = None
    adventure_until: int | None = None
    adventure_result: str = ''
    adventure_notice_pending: bool = False
    adventure_dm: str | None = None
    bounty_key: str | None = None
    bounty_progress: int = 0
    farm_crop: str | None = None
    farm_ready: int | None = None
    brew_recipe: str | None = None
    brew_ready: int | None = None
    shop_cycle: int | None = None
    shop_bought: dict[str, int] = field(default_factory=dict)
    mine_vein: str | None = None
    mine_ready: int | None = None
    forge_recipe: str | None = None
    forge_ready: int | None = None
    mine_result: str = ''
    production_dm: str | None = None
    production_notices: list[tuple[str, str]] = field(default_factory=list)
    stage: int = 0
    secret_run: dict | None = None
    secret_cooldown_until: int = 0
    team_id: int | None = None
    retreat_sect_bonus: int = 0
    retreat_token: str | None = None
    mine_period: int | None = None
    mine_token: str | None = None
    brew_token: str | None = None
    forge_token: str | None = None
    farm_token: str | None = None
    brew_remaining: int = 0
    brew_seconds: int | None = None
    forge_paid: dict[str, int] = field(default_factory=dict)
    gear_affixes: dict[str, tuple[str, int]] = field(default_factory=dict)
    retreat_pill: str | None = None  # 从服药到下一次单人闭关出关，独占一槽。
    retreat_pill_bonus_percent: int = 0  # 开始闭关时锁定，与宗门快照独立。
    retreat_pill_minutes: int = 0
    life_pills: dict[str, str] = field(default_factory=dict)  # 生产类型 → 待开工时扣除的丹名。
    life_active: dict[str, int] = field(default_factory=dict)  # 生产使用的产量百分比；纯加速保存为 0。
    battle_pill: str | None = None
    battle_pill_token: str | None = None  # 区分先后准备的同名丹药。
    pill_stats: dict[str, int] = field(default_factory=dict)
    breakthrough_pills: dict[str, int] = field(default_factory=dict)
    dao_name: str | None = None


# Delegated persistence runs in the same transaction as the character mutation.
SuccessRecorder = Callable[[str, str, int, int | float], object]


def record_success(record: SuccessRecorder | None, event: str, subject: str,
                   token: str | None, amount: int, at: int | float,
                   *, cycle: int | None = None) -> None:
    if record is not None:
        if not token:
            raise ValueError('生产或修炼记录缺少结算标识。')
        key = f'{subject}:{token}'
        if cycle is not None:
            key += f':{cycle}'
        record(event, key, amount, at)


def display_dao(player: Character) -> str:
    return player.dao_name or player.name


def set_identity(player: Character, value: str, *, dao: bool = False) -> str:
    from unicodedata import category, normalize

    value = normalize('NFKC', value).strip()
    if not 1 <= len(value) <= 16 or any(category(char)[0] in 'CZ' or char in '@<>|' for char in value):
        raise ValueError('姓名与道号须为 1～16 个可见字符，不能带空格、控制符或特殊分隔符。')
    if dao:
        player.dao_name = value
    else:
        # 冻结旧显示名为默认道号，避免改姓名也意外改动榜单。
        if player.dao_name is None:
            player.dao_name = player.name
        player.name = value
    return f'已将{"道号" if dao else "姓名"}改为「{value}」。'


def realm_label(player: Character) -> str:
    return stage_label(player.realm, player.stage)


def stage_label(realm: int, stage: int) -> str:
    return REALMS[realm] + STAGE_NAMES[realm][stage]


def stage_rank(player: Character) -> int:
    return REALM_START_RANKS[player.realm] + player.stage


def _combat_xp(player: Character) -> int:
    rank = stage_rank(player)
    ceiling = STAGE_THRESHOLDS[min(rank + 1, len(STAGE_THRESHOLDS) - 1)]
    # Spent cultivation does not take away the base power of an attained stage.
    xp = max(STAGE_THRESHOLDS[rank], min(player.cultivation, ceiling))
    realm = next((index for index, upper in enumerate(REALM_THRESHOLDS[1:]) if xp < upper), len(REALMS) - 1)
    left = min(realm, len(REALMS) - 2)
    xp_low, xp_high = REALM_THRESHOLDS[left:left + 2]
    combat_low, combat_high = _COMBAT_XP_ANCHORS[left:left + 2]
    return combat_low + (xp - xp_low) * (combat_high - combat_low) // (xp_high - xp_low)


@dataclass(frozen=True)
class Stat:
    name: str
    base: int
    root_bonus: int
    percent: bool = False
    gear_bonus: int = 0
    manual_bonus: int = 0
    pill_bonus: int = 0

    @property
    def total(self) -> int:
        return self.base + self.root_bonus + self.gear_bonus + self.manual_bonus + self.pill_bonus


def create(name: str, path: str, rng: Random) -> Character:
    if path not in PATHS:
        raise ValueError('修行之路有灵修、体修两脉，请择其一。')
    tier = rng.choices(range(len(ROOT_TIERS)), weights=[row[1] for row in ROOT_TIERS])[0]
    roots, _, _ = ROOT_TIERS[tier]
    body = rng.choice(BODIES) if rng.randrange(1_000_000) < BODY_CHANCE_PER_MILLION else None
    root = rng.choices(roots, weights=_SPECIAL_ROOT_WEIGHTS)[0] if tier == 3 else rng.choice(roots)
    if tier >= 2 and rng.randrange(4) == 0:
        root += _HEAVENLY_ROOT_SUFFIX
    return Character(name, path, root, body)


def specialties(root: str) -> dict[str, int]:
    if root not in ROOT_BONUS_BP:
        raise ValueError('未知灵根。')
    root = _HEAVENLY_BASE_ROOTS.get(root, root)
    if root in ('光', '暗'):
        return dict.fromkeys(YIELD_SPECIALTIES, YIELD_BONUS_PERCENT)
    amount = 10 if root in VARIANTS or len(root) == 1 else 7
    return {STANDARD[element]: amount for element in VARIANTS.get(root, root)}


def harvest_bonus(root: str, activity: str, base: int, rng: Random, *, extra_percent: int = 0) -> int:
    """Whole extra units are guaranteed; fractional units are rolled at collection."""
    whole, chance = divmod(base * (specialties(root).get(activity, 0) + extra_percent), 100)
    return whole + int(bool(chance and rng.randrange(100) < chance))


def stats(character: Character) -> tuple[Stat, ...]:
    xp = _combat_xp(character)
    base = (('气血', 100 + xp // 2), ('灵力', 50 + xp // 4),
            ('物攻', 15 + xp // 10), ('法攻', 15 + xp // 10),
            ('物防', 8 + xp // 16), ('法防', 8 + xp // 16))
    bp = ROOT_BONUS_BP[character.root]
    # 灵根加成四舍五入；流派和体质不影响这条修为曲线。
    unmodified = tuple((name, value, (value * bp + 5000) // 10000, False) for name, value in base) + (
        ('速度', 10, 0, False), ('暴击率', 5, 0, True), ('暴击伤害', 150, 0, True),
    )
    return tuple(Stat(name, value, root, percent, pill_bonus=character.pill_stats.get(name, 0))
                 for name, value, root, percent in unmodified)
