"""装备和实体秘籍；目录用稳定 ID 存档，中文名用于显示。"""
from dataclasses import dataclass, replace

from . import combat
from .character import Character, REALMS, Stat, stage_label, stats
from .gear_catalog import GEAR as GEAR, Gear as Gear
from .legacy_catalog import (FRAGMENT_CATEGORY, LEGACY_GEAR, LEGACY_GEAR_ITEMS,
                             LEGACY_MANUAL_NAMES, RELIC_CATEGORY, relic_name)
from .quality import (FORGE_MATERIAL, FORGE_MATERIAL_QUALITY, GEAR as GEAR_CATEGORY,
                      GEAR_QUALITY, HERB, HERB_QUALITY, LEGACY_GEAR_QUALITY, LEGACY_MANUAL_QUALITY,
                      MANUAL as MANUAL_CATEGORY, MANUAL_QUALITY, MATERIAL, MATERIAL_QUALITY, PILL,
                      PILL_QUALITY, SEED, SEED_QUALITY,
                      canonical_equipment_name, quality_name)


@dataclass(frozen=True)
class Manual:
    name: str
    path: str | None
    realm: int
    bonus: tuple[tuple[str, int], ...]
    passive: str | None = None
    description: str = ''


MANUALS = {
    'crack': Manual('裂山诀', '体修', 0, (('物攻', 3),), 'crack', '蓄足劲力反击时穿甲，无视部分物防'),
    'flame': Manual('离火篇', '灵修', 0, (('法攻', 3),), 'flame', '首次施法引动焰印，额外造成伤害'),
    'return': Manual('归元诀', '灵修', 1, (('灵力', 10),), 'return', '首次施法时灵息回流，返还部分灵力'),
    'shield': Manual('磐石经', None, 0, (('气血', 12), ('物防', 3)), 'shield', '首次受击将陷入低气血时，凝成护盾抵挡伤害'),
    'crit': Manual('惊鸿剑谱', None, 1, (('暴击率', 8), ('暴击伤害', 15))),
}
LEGACY_MANUALS = {key: Manual(name, None, 0, (), description='旧功法：仅研习登记，不激活旧效果')
                  for key, name in LEGACY_MANUAL_NAMES.items()}


def manual_catalog() -> dict[str, Manual]:
    return LEGACY_MANUALS | MANUALS


def _lookup(catalog, name: str):
    for key, entry in catalog.items():
        if name in (key, entry.name):
            return key, entry
    raise ValueError('未寻到此物，请打开「背包」核对名称。')


def _check(player: Character, realm: int, path: str | None = None) -> None:
    if path and player.path != path:
        raise ValueError(f'这门功法仅{path}可研习。')
    if player.realm < realm:
        raise ValueError(f'须达{REALMS[realm]}境界方可使用。')


def _gear_requirement(key: str, gear: Gear) -> tuple[int, int]:
    item = LEGACY_GEAR_ITEMS.get(key)
    return gear.realm, item.stage if item else 0


def gear_requirement_label(key: str, gear: Gear) -> str:
    realm, stage = _gear_requirement(key, gear)
    return stage_label(realm, stage) if stage else REALMS[realm]


def equip(player: Character, name: str) -> str:
    key, gear = _lookup(GEAR | LEGACY_GEAR, canonical_equipment_name(name))
    if key not in player.uniques.get('装备', ()):
        raise ValueError(f'你的背包里没有{gear.name}。')
    if (player.realm, player.stage) < _gear_requirement(key, gear):
        raise ValueError(f'须达{gear_requirement_label(key, gear)}境界方可使用。')
    player.equipped[gear.slot] = key
    affix = _gear_affix(player, key)
    return f'已装备{gear.name}｜部位：{gear.slot}。' + (f'词条｜{describe_affix(affix)}。' if affix else '')


def unequip(player: Character, slot: str) -> str:
    if slot not in player.equipped:
        raise ValueError('该部位没有装备。可卸下的部位：武器、护甲、饰品。')
    del player.equipped[slot]
    return f'已卸下{slot}，装备仍留在背包中。'


def study(player: Character, name: str) -> str:
    key, manual = _lookup(manual_catalog(), name)
    learned = player.uniques.get('已研习秘籍', ())
    if key in learned:
        raise ValueError(f'已研习{manual.name}，无需再悟，未消耗实体秘籍。')
    _check(player, manual.realm, manual.path)
    owned = player.stacks.get('实体秘籍', {})
    count = owned.get(key, 0)
    if count < 1:
        raise ValueError(f'你的背包里没有{manual.name}的实体秘籍。')
    if count == 1:
        del owned[key]
    else:
        owned[key] = count - 1
    player.uniques.setdefault('已研习秘籍', []).append(key)
    if key in LEGACY_MANUALS:
        return f'已研习{manual.name}，已经登记；旧功法效果不生效。发送「秘籍」查看。'
    return f'已研习{manual.name}，功法即刻生效。发送「秘籍」查看。'


def _manual_requirements(player: Character, manual: Manual) -> tuple[str, ...]:
    requirements = []
    if player.realm < manual.realm:
        requirements.append(f'达到{REALMS[manual.realm]}')
    if manual.path is not None and player.path != manual.path:
        requirements.append(f'流派为{manual.path}')
    return tuple(requirements)


def active_manuals(player: Character) -> tuple[Manual, ...]:
    learned = set(player.uniques.get('已研习秘籍', ()))
    return tuple(manual for key, manual in MANUALS.items()
                 if key in learned and not _manual_requirements(player, manual))


# Future tiers are parameterized; the current catalog only reaches 凡 and 黄.
AFFIX_TIERS = (('凡', 2, 4), ('黄', 5, 8), ('玄', 9, 12), ('地', 13, 17), ('天', 18, 23), ('圣', 24, combat.AFFIX_MAX))


def affix_tier(realm: int) -> tuple[str, int, int]:
    return AFFIX_TIERS[max(0, min(realm // 2, len(AFFIX_TIERS) - 1))]


def _gear_affix(player: Character, key: str) -> tuple[str, int] | None:
    if key not in GEAR:  # Imported profiles never activate an old or injected affix.
        return None
    affixes = combat.snapshot_affixes((player.gear_affixes.get(key),))
    if not affixes:
        return None
    kind, power = affixes[0]
    _, lower, upper = affix_tier(GEAR[key].realm)
    return (kind, power) if lower <= power <= upper else None


def describe_affix(affix: tuple[str, int]) -> str:
    kind, power = affix
    effect = {'bleed': f'首次命中施加 2 次流血，每次为该击伤害的 {power}%',
              'burn': f'首次命中施加 3 次灼伤，每次为该击伤害的 {power}%，跳过护盾',
              'freeze': f'首次命中使目标下次行动延迟 {power}% 的自身行动间隔（每名目标至多一次）',
              'guard': f'预测气血降至三成时护盾 +{power}% 最大气血（每战一次）'}[kind]
    return f'{combat.AFFIX_NAMES[kind]}：{effect}'


def _equipped_gear(player: Character):
    carried = player.uniques.get('装备', ())
    for slot, key in player.equipped.items():
        gear = GEAR.get(key) or LEGACY_GEAR.get(key)
        if (gear and key in carried and gear.slot == slot
                and (player.realm, player.stage) >= _gear_requirement(key, gear)):
            yield key, gear


def active_gear_affixes(player: Character) -> tuple[tuple[str, int], ...]:
    return combat.snapshot_affixes(tuple(_gear_affix(player, key) for key, _ in _equipped_gear(player)))


def totals(player: Character) -> tuple[Stat, ...]:
    gear_bonus: dict[str, int] = {}
    for _, gear in _equipped_gear(player):
        for stat, amount in gear.bonus:
            gear_bonus[stat] = gear_bonus.get(stat, 0) + amount
    manual_bonus: dict[str, int] = {}
    for manual in active_manuals(player):
        for stat, amount in manual.bonus:
            manual_bonus[stat] = manual_bonus.get(stat, 0) + amount
    return tuple(replace(stat, gear_bonus=gear_bonus.get(stat.name, 0),
                         manual_bonus=manual_bonus.get(stat.name, 0)) for stat in stats(player))


def inventory(player: Character) -> str:
    lines = ['装备（境界）']
    for key in player.uniques.get('装备', ()):
        gear = GEAR.get(key) or LEGACY_GEAR.get(key)
        if gear:
            status = '〔已装备〕' if player.equipped.get(gear.slot) == key else ''
            affix = _gear_affix(player, key)
            suffix = f'｜词条 {describe_affix(affix)}' if affix else ''
            grades = GEAR_QUALITY if key in GEAR else LEGACY_GEAR_QUALITY
            lines.append(f'{gear.name}｜{gear.slot}｜{gear_requirement_label(key, gear)}{status}｜'
                         f'{quality_name(GEAR_CATEGORY, grades[key])}｜{describe_bonus(gear.bonus)}{suffix}')
    lines.append('实体秘籍')
    for key, manual in manual_catalog().items():
        count = player.stacks.get('实体秘籍', {}).get(key, 0)
        if count > 0:
            grades = MANUAL_QUALITY if key in MANUALS else LEGACY_MANUAL_QUALITY
            detail = ' '.join(filter(None, (describe_bonus(manual.bonus), manual.description)))
            lines.append(f'{manual.name} ×{count}｜{manual.path or "通用"}｜{REALMS[manual.realm]}｜'
                         f'{quality_name(MANUAL_CATEGORY, grades[key])}｜{detail}')
    if len(lines) == 2:
        lines.append('背包里还没有装备和秘籍。可前往「试炼」赢取首胜奖励。')
    lines.append(f'灵石：{player.stacks.get("灵石", {}).get("灵石", 0)}')
    labels = {name: quality_name(category, tier) for category, grades in (
        (HERB, HERB_QUALITY), (FORGE_MATERIAL, FORGE_MATERIAL_QUALITY),
        (SEED, SEED_QUALITY), (PILL, PILL_QUALITY), (MATERIAL, MATERIAL_QUALITY),
    ) for name, tier in grades.items()}
    for category in ('材料', '种子', '丹药'):
        items = player.stacks.get(category, {})
        entries = [f'{name} ×{amount}' + (f'（{labels[name]}）' if name in labels else '')
                   for name, amount in sorted(items.items()) if amount > 0]
        lines.append(category + '：' + ('、'.join(entries) or '无'))
    from . import fragments
    fragment_lines = fragments.bag_lines(player)
    if fragment_lines:
        lines.append(f'{FRAGMENT_CATEGORY}：' + '、'.join(fragment_lines))
    relics = sorted((relic_name(key), count) for key, count in player.stacks.get(RELIC_CATEGORY, {}).items()
                    if count > 0)
    if relics:
        lines.append(f'{RELIC_CATEGORY}：' + '、'.join(f'{name} ×{count}' for name, count in relics))
        lines.append('遗存仅供收藏或记录，不可装备、服用、研习或作为材料；可用品已归入对应分类。')
    return '\n'.join(lines)


def learned_manuals(player: Character) -> str:
    learned = set(player.uniques.get('已研习秘籍', ()))
    lines = ['已研习秘籍']
    for key, manual in manual_catalog().items():
        if key not in learned:
            continue
        if key in LEGACY_MANUALS:
            lines.append(f'{manual.name}｜已登记，不生效')
            continue
        requirements = _manual_requirements(player, manual)
        status = f'待{"且".join(requirements)}后自动生效' if requirements else '已生效'
        lines.append(f'{manual.name}｜{manual.path or "通用"}｜{REALMS[manual.realm]}｜{status}｜{quality_name(MANUAL_CATEGORY, MANUAL_QUALITY[key])}｜{describe_bonus(manual.bonus)} {manual.description}'.rstrip())
    if len(lines) == 1:
        lines.append('尚未研习秘籍。可在「背包」查看实体秘籍，再发送「研习 <名称>」参悟功法。')
    for key, count in sorted(player.stacks.get(RELIC_CATEGORY, {}).items()):
        if count > 0 and key.startswith('legacy:learned:'):
            lines.append(f'{relic_name(key)}｜历史记录，不生效')
    return '\n'.join(lines)


def describe_bonus(bonus: tuple[tuple[str, int], ...]) -> str:
    return '、'.join(f'{name}+{amount}{"%" if name in ("暴击率", "暴击伤害") else ""}' for name, amount in bonus)
