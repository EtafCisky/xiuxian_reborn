"""闭关、突破、死亡继承。随机源与时间均由调用者注入。"""
from dataclasses import dataclass
from random import Random
from uuid import uuid4

from . import alchemy
from .alchemy import BREAKTHROUGH_PILL, QI_PILL, QI_PILL_XP
from .character import (Character, PILL_STAT_CAPS, REALMS, ROOT_BONUS_BP, STAGE_NAMES, STAGE_THRESHOLDS,
                        SuccessRecorder,
                        XP_PER_RETREAT_MINUTE, XP_SCALE, format_xp, record_success, stage_label, stage_rank)

MAX_RETREAT_SECONDS = 24 * 3600


def retreat_rate(character: Character, *, sect_bonus: int | None = None) -> int:
    # 闭关使用开始时的快照；双修开始时则传入当时宗门分堂的实际加成。
    bonus = character.retreat_sect_bonus if sect_bonus is None else sect_bonus
    return XP_PER_RETREAT_MINUTE + ROOT_BONUS_BP[character.root] // 100 + XP_PER_RETREAT_MINUTE * bonus // 100


def retreat_pill_status(character: Character) -> str:
    """当次单人闭关药效的快照，不改动对外的基础速率或双修。"""
    if character.retreat_since is None or not character.retreat_pill_bonus_percent:
        return ''
    return (f'{character.retreat_pill}药力尚存：本次前 {character.retreat_pill_minutes} 分钟'
            f'的修为速率 +{character.retreat_pill_bonus_percent}%。')


def _clear_retreat_pill(character: Character) -> None:
    character.retreat_pill = None
    character.retreat_pill_bonus_percent = character.retreat_pill_minutes = 0


# 大境关死亡率不变；天然成功率保持逐关递减。
# 首关最多 89 + 11 = 100；服丹后的成功率不能挤占死亡区间。
MAJOR_ODDS = ((80, 2), (66, 4), (52, 7))
MINOR_SUCCESS = ((89, 88, 87, 86, 85, 84, 83, 82), (79, 78), (65, 64), (51, 50))


def _next_stage(character: Character) -> tuple[int, int] | None:
    if character.stage + 1 < len(STAGE_NAMES[character.realm]):
        return character.realm, character.stage + 1
    if character.realm + 1 < len(STAGE_NAMES):
        return character.realm + 1, 0
    return None


@dataclass(frozen=True)
class Breakthrough:
    outcome: str
    loss: int = 0
    inheritance_rate: int | None = None
    kept: tuple[str, ...] = ()
    lost: tuple[str, ...] = ()
    pill_name: str | None = None


def begin_retreat(character: Character, now: int | float, *, sect_bonus: int = 0) -> None:
    if character.secret_run is not None or character.team_id is not None:
        raise ValueError('请先离开秘境或退队，再闭关。')
    if character.adventure_route is not None:
        raise ValueError('你尚在历练途中，待自动结算归来，或发送「退出历练」折返后再闭关。')
    if character.retreat_since is not None:
        raise ValueError('你已在闭关静修，可发送「出关」结算修为。')
    recipe = alchemy.pill_recipe(character.retreat_pill) if character.retreat_pill else None
    if recipe is not None and recipe.retreat_percent:
        character.retreat_pill_bonus_percent = recipe.retreat_percent
        character.retreat_pill_minutes = recipe.retreat_minutes
    else:
        _clear_retreat_pill(character)
    character.retreat_since = now
    character.retreat_sect_bonus = sect_bonus
    character.retreat_token = uuid4().hex


def end_retreat(character: Character, now: int | float, *, record: SuccessRecorder | None = None) -> int:
    if character.retreat_since is None:
        raise ValueError('你尚未闭关，可先发送「闭关」静修。')
    since, token = character.retreat_since, character.retreat_token
    if not token:
        raise ValueError('闭关记录无效。')
    seconds = max(0, min(MAX_RETREAT_SECONDS, now - since))
    minutes = int(seconds // 60)
    rate = retreat_rate(character)
    boosted_minutes = min(minutes, character.retreat_pill_minutes)
    gained = minutes * rate + boosted_minutes * rate * character.retreat_pill_bonus_percent // 100
    character.cultivation += gained
    character.retreat_since = character.retreat_token = None
    character.retreat_sect_bonus = 0
    _clear_retreat_pill(character)
    if minutes >= 30:
        record_success(record, 'retreat', 'retreat', token, minutes, now)
    return gained


def use_pill(character: Character, name: str) -> str:
    recipe = alchemy.pill_recipe(name)
    if recipe is None:
        raise ValueError('用法：服丹 <丹名>，如「服丹 聚气丹」。')
    name = recipe.name
    if recipe.breakthrough_bonus:
        target = _next_gate(character)
        _select_breakthrough_pill(character, target, name, None)
        alchemy.consume_pill(character, name)
        character.breakthrough_pills[name] = character.breakthrough_pills.get(name, 0) + 1
        total = prepared_breakthrough_bonus(character, target)
        return (f'已服用{name}：成功率 +{recipe.breakthrough_bonus} 个百分点，'
                f'下次冲击{stage_label(*target)}累计药力 +{total} 个百分点。'
                '实际成功率受死亡率上限限制；冲关后无论成败，余药尽散。')
    if recipe.battle_stats:
        if character.battle_pill is not None:
            raise ValueError(f'已准备{character.battle_pill}，战斗丹不叠加；请先完成一场战斗。')
        token = uuid4().hex
        alchemy.consume_pill(character, name)
        character.battle_pill, character.battle_pill_token = name, token
        return f'已服用{name}，药力留至下一场战斗。{alchemy.pill_effect(name)}'
    if name == QI_PILL:
        alchemy.consume_pill(character, name)
        character.cultivation += QI_PILL_XP
        return f'已服用聚气丹，药力化入经脉，修为 +{format_xp(QI_PILL_XP)}。'
    if character.realm < recipe.realm:
        raise ValueError(f'须达{REALMS[recipe.realm]}境界，方可承受{name}的药力。')
    if recipe.life_kind:
        if character.stacks.get('丹药', {}).get(name, 0) < 1:
            raise ValueError(f'背包没有{name}。')
        character.life_pills[recipe.life_kind] = name
        return f'已备下{name}，尚未扣丹。{alchemy.pill_effect(name)}'
    if recipe.permanent_stat:
        stat, bonus = recipe.permanent_stat
        old = character.pill_stats.get(stat, 0)
        cap = PILL_STAT_CAPS[stat]
        gained = min(bonus, cap - old)
        if gained <= 0:
            raise ValueError(f'{stat}的丹药增益已达上限 {cap}，此次未耗丹。')
        alchemy.consume_pill(character, name)
        character.pill_stats[stat] = old + gained
        unit = ' 个百分点' if stat.startswith('暴击') else ''
        return f'已服用{name}，永久{stat} +{gained}{unit}（丹药增益 {old + gained}/{cap}，重生后清除）。'
    if recipe.retreat_percent:
        if character.retreat_pill:
            raise ValueError(f'体内尚存{character.retreat_pill}的药力，闭关丹不叠加；待当次出关方可再服。')
        if character.retreat_since is not None:
            raise ValueError('请先出关再服此丹，药力只在下次单人闭关生效。')
    stones = character.stacks.get('灵石', {})
    if recipe.stone_cost and stones.get('灵石', 0) < recipe.stone_cost:
        raise ValueError(f'服用{name}须备 {recipe.stone_cost} 灵石引药，此次未耗丹。')
    alchemy.consume_pill(character, name)
    lines = [f'已服用{name}，药力化入经脉。']
    if recipe.stone_cost:
        stones['灵石'] -= recipe.stone_cost
        if not stones['灵石']:
            del stones['灵石']
        lines.append(f'引药耗去 {recipe.stone_cost} 灵石。')
    if recipe.xp:
        gained = recipe.xp * XP_SCALE
        character.cultivation += gained
        lines.append(f'修为 +{format_xp(gained)}。')
    if recipe.retreat_percent:
        character.retreat_pill = name
        lines.append(f'下次单人闭关前 {recipe.retreat_minutes} 分钟修为速率 +{recipe.retreat_percent}%；'
                     '不叠加，不作用于双修，出关即散。')
    return ''.join(lines)


def _next_gate(character: Character) -> tuple[int, int]:
    target = _next_stage(character)
    if target is None:
        raise ValueError('你已登临当前开放的最高境界，暂无下一境可突破。')
    return target


def _select_breakthrough_pill(character: Character, target: tuple[int, int], use_pill: bool | str,
                              pill_name: str | None) -> alchemy.Recipe | None:
    if pill_name is not None:
        if use_pill is not False:
            raise ValueError('用丹与指定丹名不可同时使用。')
        use_pill = pill_name
    if use_pill is False:
        return None
    if use_pill is True:
        name = BREAKTHROUGH_PILL
    elif isinstance(use_pill, str):
        name = use_pill.strip()
    else:
        raise ValueError('请指定冲关丹名，或使用「用丹」选择破境丹。')
    recipe = alchemy.pill_recipe(name)
    if recipe is None or not recipe.breakthrough_bonus:
        raise ValueError(f'{name or "指定丹药"}不是可用于冲关的丹药。')
    if target not in recipe.breakthrough_targets:
        if recipe.name == BREAKTHROUGH_PILL:
            if character.realm < 1:
                raise ValueError('须先成就筑基，方可借破境丹冲击更高境界。')
            raise ValueError('破境丹仅可用于跨越大境界，不可用于小关。')
        raise ValueError(f'{recipe.name}不可用于冲击{stage_label(*target)}。{alchemy.pill_effect(recipe.name)}')
    if character.stacks.get('丹药', {}).get(recipe.name, 0) < 1:
        raise ValueError(f'你尚未备下{recipe.name}，背包中无丹可用。')
    return recipe


def breakthrough_pill_name(character: Character, use_pill: bool | str = False, *,
                           pill_name: str | None = None) -> str | None:
    """Canonical name chosen for the upcoming gate; same validation as preview, no consumption."""
    recipe = _select_breakthrough_pill(character, _next_gate(character), use_pill, pill_name)
    return recipe.name if recipe is not None else None


def prepared_breakthrough_bonus(character: Character, target: tuple[int, int] | None = None) -> int:
    target = _next_stage(character) if target is None else target
    return sum(recipe.breakthrough_bonus * count
               for name, count in character.breakthrough_pills.items()
               if (recipe := alchemy.pill_recipe(name)) is not None and target in recipe.breakthrough_targets)


def _breakthrough_preview(character: Character, use_pill: bool | str, pill_name: str | None
                          ) -> tuple[tuple[int, int], int, int, int, alchemy.Recipe | None]:
    target = _next_gate(character)
    major = target[0] != character.realm
    success, death = (MAJOR_ODDS[character.realm] if major
                      else (MINOR_SUCCESS[character.realm][character.stage], 0))
    recipe = _select_breakthrough_pill(character, target, use_pill, pill_name)
    success += (ROOT_BONUS_BP[character.root] // 100 + prepared_breakthrough_bonus(character, target)
                + (recipe.breakthrough_bonus if recipe else 0))
    required = STAGE_THRESHOLDS[stage_rank(character) + 1]
    return target, required, min(100 - death, success), death, recipe


def breakthrough_info(character: Character, use_pill: bool | str = False, *,
                      pill_name: str | None = None) -> tuple[str, int, int, int]:
    target, required, success, death, _ = _breakthrough_preview(character, use_pill, pill_name)
    return stage_label(*target), required, success, death


def breakthrough(character: Character, rng: Random, use_pill: bool | str = False, *,
                 pill_name: str | None = None) -> Breakthrough:
    if character.secret_run is not None or character.team_id is not None:
        raise ValueError('请先离开秘境或退队，再突破。')
    target, required, success, death, recipe = _breakthrough_preview(character, use_pill, pill_name)
    if character.retreat_since is not None:
        raise ValueError('你尚在静修，请先「出关」，再冲击下一境。')
    if character.adventure_route is not None:
        raise ValueError('你尚在历练途中，待本趟历练结束后再冲关。')
    if character.cultivation < required:
        raise ValueError(f'修为不足，冲关需要 {format_xp(required)}。')
    selected = recipe.name if recipe else None
    if selected is not None:
        alchemy.consume_pill(character, selected)
    character.cultivation -= required
    roll = rng.randrange(100)
    character.breakthrough_pills.clear()
    if roll < success:
        character.realm, character.stage = target
        return Breakthrough('成功', loss=required, pill_name=selected)
    if roll >= 100 - death:
        result = inherit_after_death(character, rng)
        return Breakthrough(result.outcome, required, result.inheritance_rate, result.kept, result.lost, selected)
    return Breakthrough('失败存活', loss=required, pill_name=selected)


def inherit_after_death(character: Character, rng: Random) -> Breakthrough:
    ratio = rng.randint(60, 100)
    kept, lost = [], []
    for category, items in sorted(character.stacks.items()):
        for item, quantity in sorted(items.items()):
            remaining = quantity * ratio // 100
            label = f'{category}·{item}'
            if remaining:
                items[item] = remaining
                kept.append(f'{label} ×{remaining}')
            else:
                del items[item]
            if remaining < quantity:
                lost.append(f'{label} ×{quantity - remaining}')
    for category, items in sorted(character.uniques.items()):
        retained = []
        for item in sorted(items):
            if ratio == 100 or rng.randrange(100) < ratio:
                retained.append(item)
                kept.append(f'{category}·{item}')
            else:
                lost.append(f'{category}·{item}')
                if category == '装备':
                    character.gear_affixes.pop(item, None)
        character.uniques[category] = retained
    character.realm = character.stage = character.cultivation = 0
    character.secret_run = None
    character.retreat_since = character.retreat_token = None
    character.retreat_sect_bonus = 0
    _clear_retreat_pill(character)
    character.life_pills.clear()
    character.life_active.clear()
    character.battle_pill = character.battle_pill_token = None
    character.pill_stats.clear()
    character.breakthrough_pills.clear()
    character.equipped.clear()
    character.adventure_route = character.adventure_since = character.adventure_until = None
    character.bounty_key = None
    character.bounty_progress = 0
    if character.farm_crop:
        lost.append('灵田·未收获作物')
    if character.brew_recipe:
        lost.append('丹炉·未领取炉次')
    character.farm_crop = character.farm_ready = None
    character.brew_recipe = character.brew_ready = None
    if character.mine_vein:
        lost.append('矿脉·未领取矿料')
    if character.forge_recipe:
        lost.append('器炉·未领取炉次')
    character.mine_vein = character.mine_ready = None
    character.forge_recipe = character.forge_ready = None
    character.mine_period = character.mine_token = character.forge_token = None
    character.farm_token = character.brew_token = None
    character.brew_remaining, character.brew_seconds = 0, None
    character.forge_paid.clear()
    return Breakthrough('死亡', inheritance_rate=ratio, kept=tuple(kept), lost=tuple(lost))
