"""交互秘境：路线、探索进度及入场战力快照保存在角色 JSON 中。"""
from dataclasses import dataclass
from typing import Callable

from . import alchemy, combat, farming, fragments, loadout, quality, trials
from .character import Character, REALMS, stage_label

COOLDOWN_HOURS = 4
COOLDOWN_SECONDS = COOLDOWN_HOURS * 60 * 60
EXPLORATION_TURNS = 3
BOSS_DROP_KINDS = 2
CLEAR_CHEST_PERCENT = 8
CLEAR_CHEST_SPECIAL_PERCENT = 90
CLEAR_CHEST_SEED = farming.SEED_NAME
CLEAR_CHEST_SEED_QUANTITY = (2, 4)


Quantity = tuple[int, int]
DropPool = tuple[tuple[str, Quantity], ...]
Rewards = tuple[tuple[str, int], ...]
_SPIRIT_STONES = '灵石'


@dataclass(frozen=True)
class Boss:
    key: str
    name: str
    path: str
    stats: tuple[int, ...]
    drops: DropPool
    stones: Quantity


@dataclass(frozen=True)
class Event:
    name: str
    drops: DropPool = ()
    stones: Quantity | None = None


@dataclass(frozen=True, kw_only=True)
class Challenge(Event):
    stat: str
    low: int
    high: int
    damage: int


@dataclass(frozen=True)
class Secret:
    key: str
    name: str
    realm: int
    guards: tuple[Boss, Boss]
    final: Boss
    events: tuple[Event, ...]
    defense_scale: int
    stage: int = 0


def meets_requirement(player: Character, place: Secret) -> bool:
    return (player.realm, player.stage) >= (place.realm, place.stage)


def requirement_label(place: Secret) -> str:
    # Keep the original map's realm-only label; the new maps show their exact stages.
    return REALMS[place.realm] if place.key == 'stone_cave' else stage_label(place.realm, place.stage)


def map_lines() -> tuple[str, ...]:
    return tuple(f'{index}. {place.name}（需达{requirement_label(place)}'
                 + ('；推荐三人组队，亦可单人挑战' if place.realm >= 2 else '') + '）'
                 for index, place in enumerate(MAPS, 1))


MAPS = (
    Secret('stone_cave', '青石洞', 1, (
        Boss('rat', '岩鼠', '体修', (72, 0, 10, 0, 7, 7, 8, 0, 150),
             (('赤铜矿', (2, 4)), ('寒铁精', (1, 3)), ('灵草', (2, 5)), (CLEAR_CHEST_SEED, (1, 2))), (54, 90)),
        Boss('spider', '洞蛛', '体修', (56, 0, 9, 0, 5, 8, 12, 0, 150),
             (('白露草', (2, 4)), ('灵草', (3, 5)), ('赤铜矿', (2, 4)), (CLEAR_CHEST_SEED, (1, 2))), (54, 90)),
    ), Boss('statue', '石像', '体修', (105, 0, 13, 0, 12, 11, 10, 0, 150),
            (('寒铁精', (2, 4)), ('白露草', (2, 4)), (CLEAR_CHEST_SEED, (1, 2)), ('灶心铁', (1, 2))), (108, 165)), (
        Event('一路无事'),
        Challenge('搬开落石', (('赤铜矿', (2, 4)),), stat='物攻', low=17, high=25, damage=8),
        Challenge('挡住寒气', (('寒铁精', (1, 2)),), stat='法防', low=8, high=14, damage=7),
        Challenge('跨过裂缝', (('白露草', (1, 3)),), stat='速度', low=8, high=13, damage=6),
        Event('拾取岩缝灵草种子', ((CLEAR_CHEST_SEED, (2, 5)),)),
        Event('发现裸露矿脉', (('赤铜矿', (1, 3)), ('寒铁精', (1, 2)))),
        Event('拾到遗落钱袋', stones=(30, 72)),
        Event('发现野藤包裹', (('白露草', (1, 3)),), (18, 42)),
        Challenge('驱散残留禁制', (('纸灯苔', (1, 1)),), (36, 66), stat='法攻', low=16, high=23, damage=6),
        Challenge('硬扛碎石激流', (('灶心铁', (1, 1)),), stat='物防', low=9, high=15, damage=7),
        Event('循着水声绕过空洞，未有收获'),
        Event('经过一片空置的石龛，未有收获'),
    ), 50),
    Secret('moon_dew_garden', '月露药圃', 2, (
        Boss('vine_guard', '缠根木卫', '体修', (302, 0, 65, 0, 39, 32, 10, 8, 150),
             (('灵草', (2, 4)), (CLEAR_CHEST_SEED, (1, 3)), ('照脉藤', (1, 1)), ('羚梦芝', (1, 1))), (126, 195)),
        Boss('moth_guard', '幻露灵蛾', '灵修', (270, 125, 31, 49, 27, 39, 11, 8, 150),
             (('石灶蒿', (2, 4)), (CLEAR_CHEST_SEED, (1, 3)), ('月露芝', (1, 1)), ('羚梦芝', (1, 1))), (126, 195)),
    ), Boss('garden_spirit', '月魄芝灵', '灵修', (500, 170, 38, 75, 37, 45, 11, 10, 155),
            ((CLEAR_CHEST_SEED, (2, 4)), ('月露芝', (1, 2)), ('照脉藤', (1, 2)), ('羚梦芝', (1, 2))), (234, 336)), (
        Event('沿着药垄辨认旧药签，未有收获'),
        Event('从育苗架底拾到散落灵石', stones=(72, 120)),
        Event('拾得晨露未干的种囊', ((CLEAR_CHEST_SEED, (2, 4)),)),
        Event('在枯木阴面发现白露草', (('白露草', (1, 2)),), (45, 81)),
        Challenge('掰开缠住药篮的粗藤', (('照脉藤', (1, 1)),), stat='物攻', low=48, high=59, damage=14),
        Challenge('以灵力引散蛾粉', (('羚梦芝', (1, 1)),), stat='法攻', low=48, high=61, damage=15),
        Challenge('踏过合拢的捕虫叶', (('灵草', (2, 3)),), (60, 96), stat='速度', low=10, high=13, damage=12),
        Challenge('守住心神听完月露滴漏', (('月露芝', (1, 1)),), stat='法防', low=28, high=39, damage=17),
    ), 62),
    Secret('echo_thunder_mine', '鸣雷矿窟', 2, (
        Boss('ore_guard', '锁雷矿傀', '体修', (510, 0, 101, 0, 53, 43, 10, 10, 150),
             (('灰鳞铜', (2, 4)), (CLEAR_CHEST_SEED, (2, 3)), ('锁雷髓', (1, 2)), ('龙齿玉', (1, 1))), (204, 300)),
        Boss('echo_guard', '震弦蝠王', '灵修', (450, 185, 54, 73, 41, 53, 12, 9, 155),
             (('灶心铁', (2, 3)), (CLEAR_CHEST_SEED, (1, 2)), ('走弦晶', (1, 2)), ('锁雷髓', (1, 1))), (204, 300)),
    ), Boss('vault_keeper', '雷井镇枢', '体修', (758, 0, 120, 0, 62, 59, 12, 12, 155),
            ((CLEAR_CHEST_SEED, (2, 3)), ('锁雷髓', (1, 2)), ('走弦晶', (1, 2)), ('龙齿玉', (1, 2))), (378, 534)), (
        Event('听见废弃采道传回脚步回声，未有收获'),
        Event('从翻覆矿车的暗匣里收取工钱', stones=(114, 186)),
        Event('扫出矿槽底的灵砂', (('灵砂', (1, 2)),), (66, 108)),
        Event('沿静默支脉找到矿石与遗落种囊', (('灰鳞铜', (1, 2)), (CLEAR_CHEST_SEED, (1, 1)))),
        Challenge('撑住因共鸣滑落的井架', (('龙齿玉', (1, 1)),), stat='物防', low=48, high=63, damage=23),
        Challenge('抢在雷楔啮合前跃过轨道', (('锁雷髓', (1, 1)),), (96, 150), stat='速度', low=10, high=13, damage=19),
        Challenge('以灵息调准矿脉的音高', (('走弦晶', (1, 1)),), stat='法攻', low=78, high=95, damage=25),
        Challenge('徒手撬开冷却的熔渣', (('琉屑锡', (2, 3)),), stat='物攻', low=79, high=96, damage=21),
    ), 77, stage=2),
    Secret('tidebreak_abyss', '断潮渊', 3, (
        Boss('tide_guard', '断潮蟹将', '体修', (666, 0, 142, 0, 73, 56, 11, 10, 155),
             ((CLEAR_CHEST_SEED, (1, 2)), ('断潮垒石', (1, 1)), ('沉鲸贝纹石板', (1, 1)), ('雨母姜', (1, 1))), (312, 444)),
        Boss('mist_guard', '迷潮鲛影', '灵修', (606, 240, 71, 101, 55, 73, 12, 11, 155),
             ((CLEAR_CHEST_SEED, (1, 2)), ('回潮雪藕', (1, 1)), ('悬瀑金', (1, 1)), ('渡龙沙参', (1, 1))), (312, 444)),
    ), Boss('abyss_dragon', '归潮渊蛟', '灵修', (1000, 280, 82, 127, 73, 76, 12, 13, 160),
            (('悬瀑金', (1, 1)), ('断潮垒石', (1, 1)), (CLEAR_CHEST_SEED, (1, 1)), ('回潮雪藕', (1, 1))), (546, 774)), (
        Event('从露出水面的潮标辨清归路，未有收获'),
        Event('捞起搁浅渡舟上的封蜡钱匣', stones=(186, 288)),
        Event('在背潮石坎采下绣雾芹', (('绣雾芹', (1, 2)),), (102, 165)),
        Event('拾起被回涡翻出的种囊', ((CLEAR_CHEST_SEED, (1, 2)),)),
        Challenge('顶着逆流转动沉铜闸轮', (('沉鲸贝纹石板', (1, 1)),), stat='物攻', low=101, high=125, damage=29),
        Challenge('听蛟吟辨出暗涌间歇', (('渡龙沙参', (1, 1)),), stat='法防', low=60, high=76, damage=32),
        Challenge('潜越合流前的涡眼', (('回潮雪藕', (1, 1)),), (162, 234), stat='速度', low=10, high=14, damage=26),
        Challenge('稳住崩裂的石堰开辟回流', (('断潮垒石', (1, 1)),), stat='物防', low=63, high=79, damage=34),
    ), 94),
)


_DROP_QUALITIES = {
    1: (quality.Quality.COMMON,),
    2: (quality.Quality.COMMON, quality.Quality.RARE),
    3: (quality.Quality.COMMON, quality.Quality.EPIC),
}


def map_drop_qualities(place: Secret) -> tuple[str, ...]:
    return tuple(quality.QUALITY_LABELS[tier] for tier in _DROP_QUALITIES[place.realm])


def clear_chest_equipment(place: Secret) -> tuple[str, ...]:
    ceiling = max(_DROP_QUALITIES[place.realm])
    return tuple(key for key, gear in loadout.GEAR.items()
                 if gear.realm <= place.realm and quality.GEAR_QUALITY[key] <= ceiling)


def clear_chest_materials(place: Secret) -> DropPool:
    # Use the final boss's existing material entries, excluding the seed branch.
    return tuple(drop for drop in place.final.drops if drop[0] not in quality.SEED_QUALITY)


def clear_chest_stones(place: Secret) -> Quantity:
    return place.final.stones


def _map(run: dict) -> Secret:
    return next(place for place in MAPS if place.key == run['map'])


def _bosses(place: Secret) -> tuple[Boss, ...]:
    return (*place.guards, place.final)


def _options(place: Secret, run: dict) -> str:
    return '、'.join(f'{index}. {boss.name}' for index, boss in enumerate(_bosses(place), 1)
                    if boss.key not in run['defeated'] and (boss != place.final or run['defeated']))


def _hp(run: dict) -> str:
    return f"气血 {run['hp']}/{run['stats']['气血']}"


def _require_run(player: Character) -> dict:
    if player.secret_run is None:
        raise ValueError('你当前不在秘境中。')
    return player.secret_run


def _cooldown(remaining: int) -> str:
    hours, spare = divmod(remaining, 3600)
    minutes, seconds = divmod(spare, 60)
    return f'{hours} 小时 {minutes} 分 {seconds} 秒'


def status(player: Character, now: int) -> str:
    remaining = player.secret_cooldown_until - now
    cooldown = f'共享入场冷却剩余 {_cooldown(remaining)}。' if remaining > 0 else '共享入场冷却已就绪。'
    run = player.secret_run
    if run is None:
        return '\n'.join(('秘境｜发送「秘境 <名称或编号>」入场。', cooldown, *map_lines()))
    place = _map(run)
    lines = [f'{place.name}｜{_hp(run)}', cooldown]
    if run['target'] is None:
        lines.append(f'发送「选择 <名称或编号>」：{_options(place, run)}。')
    else:
        boss = next(boss for boss in _bosses(place) if boss.key == run['target'])
        turns = run['turns']
        hint = '再发送「探索」开始首领战' if turns == EXPLORATION_TURNS else '发送「探索」继续'
        lines.append(f'目标：{boss.name}｜探索 {turns}/{EXPLORATION_TURNS}｜{hint}。')
    lines.append('发送「退出秘境」可离开，已得奖励保留。')
    return '\n'.join(lines)


def _snapshot(player: Character) -> dict:
    hero = trials.fighter(player, 'snapshot')
    return {'name': hero.name, 'path': hero.path, 'stats': dict(hero.stats), 'hp': hero.stats['气血'],
            'passives': [hero.passive] if isinstance(hero.passive, str) else list(hero.passive or ()),
            'gear_affixes': [list(pair) for pair in hero.gear_affixes],
            'battle_pill': alchemy.snapshot_battle_pill(player)}


def _snapshot_fighter(snapshot: dict, key: str, bonus: dict[str, int] | None = None) -> combat.Fighter:
    stats = dict(snapshot['stats'])
    for stat, amount in (bonus or {}).items():
        stats[stat] += amount
    return combat.Fighter(key, snapshot['name'], snapshot['path'], stats,
                          tuple(snapshot['passives']), starting_hp=snapshot['hp'] + (bonus or {}).get('气血', 0),
                          gear_affixes=combat.snapshot_affixes(snapshot.get('gear_affixes')))


def _take_battle_pill(player: Character, snapshot: dict) -> dict | None:
    # Early exit or exploration death retains the slot. A replaced slot never
    # activates the old snapshot, and the new pill is reserved for a later run.
    pill = snapshot.pop('battle_pill', None)
    return pill if pill and alchemy.consume_battle_pill(player, pill) else None


def _record_battle_hp(snapshot: dict, remaining: int) -> None:
    # Temporary HP is spent before ordinary HP and cannot heal the run.
    snapshot['hp'] = min(snapshot['hp'], remaining)


def enter(player: Character, name: str, now: int) -> str:
    if player.team_id is not None:
        raise ValueError('你已在队伍中，请先退队，再进入单人秘境。')
    if player.secret_run is not None:
        raise ValueError('你已在秘境中，请先完成或退出本次探索。')
    if player.retreat_since is not None:
        raise ValueError('你尚在闭关，请先「出关」。')
    if player.adventure_route is not None:
        raise ValueError('你尚在历练途中，待归来后再进入秘境。')
    name = name.strip()
    place = next((place for index, place in enumerate(MAPS, 1) if name in (str(index), place.key, place.name)), None)
    if place is None:
        raise ValueError('未找到这处秘境，单发「秘境」查看名称和编号。')
    if not meets_requirement(player, place):
        raise ValueError(f'须达{requirement_label(place)}境界方可进入{place.name}。')
    if now < player.secret_cooldown_until:
        raise ValueError(f'秘境入场冷却还需 {_cooldown(player.secret_cooldown_until - now)}。')
    player.secret_run = {'map': place.key, 'target': None, 'turns': 0, 'defeated': [], **_snapshot(player)}
    player.secret_cooldown_until = now + COOLDOWN_SECONDS
    return f'已进入{place.name}，从现在起计 {COOLDOWN_HOURS} 小时共享入场冷却。\n{status(player, now)}'


def choose(player: Character, name: str) -> str:
    run = _require_run(player)
    place = _map(run)
    if run['target'] is not None:
        raise ValueError('已选定首领，请继续「探索」，不能中途更换。')
    name = name.strip()
    boss = next((boss for index, boss in enumerate(_bosses(place), 1) if name in (str(index), boss.key, boss.name)), None)
    if boss is None:
        raise ValueError(f'未找到该首领。当前可选：{_options(place, run)}。')
    if boss.key in run['defeated']:
        raise ValueError(f'你已击败{boss.name}，本次不能重复挑战。')
    if boss == place.final and not run['defeated']:
        raise ValueError('请先击败任意一名守门首领。')
    run['target'], run['turns'] = boss.key, 0
    return f'选定目标：{boss.name}。先「探索」{EXPLORATION_TURNS} 回合，再「探索」一次开始首领战。'


def _roll_rewards(pool: DropPool, stones: Quantity | None, rng) -> Rewards:
    def quantity(bounds: Quantity) -> int:
        low, high = bounds
        return low if low == high else rng.randint(low, high)

    drops = tuple((name, quantity(bounds)) for name, bounds in pool)
    return drops if stones is None else (*drops, (_SPIRIT_STONES, quantity(stones)))


def _boss_rewards(boss: Boss, rng) -> Rewards:
    available = list(boss.drops)
    selected = tuple(available.pop(rng.randrange(len(available))) for _ in range(BOSS_DROP_KINDS))
    return _roll_rewards(selected, boss.stones, rng)


def _give(player: Character, drops: Rewards) -> str:
    for item, amount in drops:
        category = _SPIRIT_STONES if item == _SPIRIT_STONES else quality.SEED if item in quality.SEED_QUALITY else quality.MATERIAL
        bag = player.stacks.setdefault(category, {})
        bag[item] = bag.get(item, 0) + amount
    return '、'.join(f'{item} ×{amount}' for item, amount in drops)


def _clear_chest(player: Character, place: Secret, rng) -> str | None:
    if rng.randrange(100) >= CLEAR_CHEST_PERCENT:
        return None
    stones = clear_chest_stones(place)
    if rng.randrange(100) >= CLEAR_CHEST_SPECIAL_PERCENT:
        materials = clear_chest_materials(place)
        return _give(player, _roll_rewards((materials[rng.randrange(len(materials))],), stones, rng))
    if rng.randrange(2) == 1 and (equipment := clear_chest_equipment(place)):
        key = equipment[rng.randrange(len(equipment))]
        owned = player.uniques.setdefault(quality.GEAR, [])
        if key not in owned:
            owned.append(key)
            player.gear_affixes.pop(key, None)  # An unowned item's stale affix must not carry over.
            return f'{loadout.GEAR[key].name}（无词条）、{_give(player, _roll_rewards((), stones, rng))}'
    return _give(player, _roll_rewards(((CLEAR_CHEST_SEED, CLEAR_CHEST_SEED_QUANTITY),), stones, rng))


def _explore(place: Secret, snapshot: dict, rng, reward: Callable[[Rewards], str]) -> str:
    event = place.events[rng.randrange(len(place.events))]
    name = event.name
    if isinstance(event, Challenge):
        threshold, value = rng.randint(event.low, event.high), snapshot['stats'][event.stat]
        name = f'{name}（{event.stat} {value}／要求 {threshold}）'
        if value < threshold:
            loss = min(snapshot['hp'], event.damage)
            snapshot['hp'] -= loss
            return f'{name}：失败，气血 -{loss}。'
        name += '：通过'
    drops = _roll_rewards(event.drops, event.stones, rng)
    return f'{name}，获得 {reward(drops)}。' if drops else f'{name}。'


def _end(player: Character, text: str) -> str:
    player.secret_run = None
    return f'{text} 已退出秘境，已得奖励保留。'


def advance(player: Character, rng, *, fragment_rng=None) -> str:
    run = _require_run(player)
    place = _map(run)
    if run['target'] is None:
        raise ValueError(f'请先「选择」一名首领：{_options(place, run)}。')
    boss = next(boss for boss in _bosses(place) if boss.key == run['target'])
    if run['turns'] < EXPLORATION_TURNS:
        run['turns'] += 1
        prefix = f"探索 {run['turns']}/{EXPLORATION_TURNS}｜"
        detail = _explore(place, run, rng, lambda drops: _give(player, drops))
        if run['hp'] == 0:
            return _end(player, f'{prefix}{detail} 气血耗尽。')
        hint = f'再「探索」一次开始与{boss.name}交手。' if run['turns'] == EXPLORATION_TURNS else ''
        return f'{prefix}{detail} {_hp(run)}。{hint}'

    pill = _take_battle_pill(player, run)
    hero = _snapshot_fighter(run, 'player', pill['stats'] if pill else None)
    enemy = combat.Fighter(boss.key, boss.name, boss.path, dict(zip(trials.STAT_NAMES, boss.stats, strict=True)))
    result = combat.fight((hero,), (enemy,), rng, defense_scale=place.defense_scale)
    _record_battle_hp(run, result.remaining_hp[hero.key])
    outcome = '战胜' if result.winner == 0 else '战败' if result.winner == 1 else '平局，按战败处理'
    lines = [f'秘境战报｜{boss.name}｜{outcome}｜{_hp(run)}']
    if pill:
        lines.append(f"战斗丹药生效：{pill['name']}（仅本场）。")
    lines.extend(result.log if len(result.log) <= 10 else (*result.log[:4], '……', *result.log[-6:]))
    if result.winner != 0:
        lines.append(_end(player, '未能击败首领。'))
    else:
        lines.append(f'首领掉落：{_give(player, _boss_rewards(boss, rng))}。')
        if run['hp'] > 0 and (bonus := fragments.award_boss_drop(player, place.realm, place.stage, rng=fragment_rng)):
            lines.append(f'首领额外掉落：{bonus}。')
        if boss == place.final:
            if run['hp'] > 0 and (chest := _clear_chest(player, place, rng)):
                lines.append(f'通关宝箱：{chest}。')
            lines.append(_end(player, f'已完成{place.name}。'))
        else:
            run['defeated'].append(boss.key)
            run['target'], run['turns'] = None, 0
            lines.append(f'发送「选择 <名称或编号>」继续：{_options(place, run)}。')
    return '\n'.join(lines)


def leave(player: Character) -> str:
    run = _require_run(player)
    return _end(player, f'已从{_map(run).name}折返。')
