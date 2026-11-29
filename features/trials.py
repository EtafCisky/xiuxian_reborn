"""小型试炼用于验证战斗、配装和奖励；不代表交互秘境。"""
from dataclasses import dataclass

from . import alchemy, bounty, combat, loadout
from .character import Character, REALMS


@dataclass(frozen=True)
class Trial:
    name: str
    realm: int
    path: str
    stats: tuple[int, ...]
    gear: tuple[str, ...]
    books: tuple[str, ...]


STAT_NAMES = ('气血', '灵力', '物攻', '法攻', '物防', '法防', '速度', '暴击率', '暴击伤害')
TRIALS = {
    'dummy': Trial('石傀儡', 0, '体修', (55, 0, 8, 0, 5, 3, 9, 0, 150),
                   ('iron_sword', 'wood_staff', 'cloth', 'swift_boots'), ('crack', 'flame', 'shield')),
    'shade': Trial('玄灯影', 1, '灵修', (120, 60, 10, 19, 8, 18, 11, 5, 150),
                   ('jade_armor',), ('return', 'crit')),
}


def available_trials() -> str:
    return '\n'.join(['试炼擂台｜发送「试炼 <名称>」入场，自动交手。仅首胜发放奖励，战败不损失资产。'] + [
        f'{trial.name}｜需达{REALMS[trial.realm]}｜首胜奖励：{"、".join([*(loadout.GEAR[k].name for k in trial.gear), *(loadout.MANUALS[k].name for k in trial.books)])}'
        for trial in TRIALS.values()
    ])


def fighter(player: Character, key: str, *, battle_bonus: dict[str, int] | None = None) -> combat.Fighter:
    passives = tuple(manual.passive for manual in loadout.active_manuals(player) if manual.passive is not None)
    stats = {stat.name: stat.total for stat in loadout.totals(player)}
    for name, value in (battle_bonus or {}).items():
        if name in stats:
            stats[name] += value
    return combat.Fighter(key, player.name, player.path, stats, passives,
                          gear_affixes=loadout.active_gear_affixes(player))


def challenge(player: Character, name: str, rng) -> str:
    if player.secret_run is not None or player.team_id is not None:
        raise ValueError('请先离开秘境或退队，再赴试炼。')
    if player.retreat_since is not None:
        raise ValueError('你尚在静修，请先「出关」，再赴试炼。')
    if player.adventure_route is not None:
        raise ValueError('你尚在历练途中，待归来后再赴试炼。')
    key, trial = next(((key, trial) for key, trial in TRIALS.items() if name in (key, trial.name)), (None, None))
    if trial is None:
        raise ValueError('未寻到这场试炼，单发「试炼」查看可挑战的对手。')
    if player.realm < trial.realm:
        raise ValueError(f'须达{REALMS[trial.realm]}境界方可入场。')
    prepared = alchemy.snapshot_battle_pill(player)
    hero = fighter(player, 'player', battle_bonus=prepared['stats'] if prepared else None)
    if prepared:
        alchemy.consume_battle_pill(player, prepared)
    enemy = combat.Fighter('trial', trial.name, trial.path, dict(zip(STAT_NAMES, trial.stats, strict=True)))
    # 以试炼的目标进度定防御尺度，不按当前装备/玩家修为提高敌方数值。
    result = combat.fight((hero,), (enemy,), rng, defense_scale=(40, 50)[trial.realm])
    outcome = '战胜' if result.winner == 0 else ('战败' if result.winner == 1 else '平局')
    lines = [f'试炼战报｜{trial.name}｜{outcome}｜你出手 {result.actions[hero.key]} 次，对手 {result.actions[enemy.key]} 次']
    if prepared:
        lines.append(f'{prepared["name"]}药力已用于此战。')
    if len(result.log) > 10:
        lines.extend([*result.log[:4], '……', *result.log[-6:]])
    else:
        lines.extend(result.log)
    if result.winner == 0:
        bounty.record(player, 'trial_win', key)
    if result.winner == 0 and key not in player.completed_trials:
        gear = player.uniques.setdefault('装备', [])
        awarded_gear = [item for item in trial.gear if item not in gear]
        gear.extend(awarded_gear)
        books = player.stacks.setdefault('实体秘籍', {})
        for item in trial.books:
            books[item] = books.get(item, 0) + 1
        player.completed_trials.append(key)
        lines.append('首胜获得：' + '、'.join([*(loadout.GEAR[k].name for k in awarded_gear), *(loadout.MANUALS[k].name for k in trial.books)]))
    elif result.winner == 0:
        lines.append('此关首胜奖励已领取，不再发放。')
    return '\n'.join(lines)
