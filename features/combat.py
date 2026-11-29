"""纯自动战斗：无持久化，精确时间轴，同刻行动同时结算。"""
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Protocol


_BASE_SPEED = 10
_TIME_LIMIT = 60
_BATCH_LIMIT = 300
_SPELL_COST = 12
_FOCUS_CAP = 3

# Stable IDs used by equipment and JSON combat snapshots.
AFFIX_NAMES = {'bleed': '流血', 'burn': '灼伤', 'freeze': '冰冻', 'guard': '护体'}
AFFIX_MAX = 30


def snapshot_affixes(raw: object) -> tuple[tuple[str, int], ...]:
    """Restore validated, immutable affixes from a JSON list (or an old absent field)."""
    if not isinstance(raw, (tuple, list)):
        return ()
    strongest: dict[str, int] = {}
    for row in raw:
        if not isinstance(row, (tuple, list)) or len(row) != 2:
            continue
        kind, value = row
        if isinstance(kind, str) and kind in AFFIX_NAMES and type(value) is int and 1 <= value <= AFFIX_MAX:
            strongest[kind] = max(value, strongest.get(kind, 0))
    return tuple(sorted(strongest.items()))


class _Rng(Protocol):
    def randrange(self, stop: int) -> int: ...


@dataclass(frozen=True)
class Fighter:
    key: str
    name: str
    path: str
    stats: dict[str, int]
    passive: str | tuple[str, ...] | None = None
    starting_hp: int | None = None
    gear_affixes: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class BattleResult:
    winner: int | None
    log: tuple[str, ...]
    actions: dict[str, int]
    remaining_hp: dict[str, int] = field(default_factory=dict)


@dataclass
class _State:
    fighter: Fighter
    max_hp: int = field(init=False)
    max_mana: int = field(init=False)
    hp: int = field(init=False)
    mana: Fraction = field(init=False)
    interval: Fraction = field(init=False)
    turn_at: Fraction = field(init=False)
    mana_at: Fraction = Fraction(0)
    focus: int = 0
    shield: int = 0
    passives: frozenset[str] = field(init=False)
    used_passives: set[str] = field(default_factory=set, init=False)
    affixes: tuple[tuple[str, int], ...] = field(init=False)
    used_affixes: set[str] = field(default_factory=set, init=False)
    was_frozen: bool = False
    ticks: dict[Fraction, list[tuple[str, int]]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        stats = self.fighter.stats
        self.max_hp = max(1, stats['气血'])
        opening_hp = self.fighter.starting_hp
        self.hp = self.max_hp if opening_hp is None else max(0, min(self.max_hp, opening_hp))
        self.max_mana = max(0, stats['灵力'])
        self.mana = Fraction(self.max_mana)
        self.turn_at = self.interval = Fraction(_BASE_SPEED, max(1, stats['速度']))
        passive = self.fighter.passive
        self.passives = frozenset((passive,) if isinstance(passive, str) else passive or ())
        self.affixes = snapshot_affixes(self.fighter.gear_affixes)

    def _use_passive_once(self, passive: str) -> bool:
        if passive not in self.passives or passive in self.used_passives:
            return False
        self.used_passives.add(passive)
        return True

    def attack(self, target: '_State', time: Fraction, defense_scale: int, rng: _Rng) -> tuple[int, str]:
        fighter = self.fighter
        stats = fighter.stats
        # 每标准时间恢复上限的 8%；只需在要行动时按照经过的时间补算。
        self.mana = min(Fraction(self.max_mana), self.mana + (time - self.mana_at) * self.max_mana * Fraction(2, 25))
        self.mana_at = time
        technique, attack_stat, defense_stat, power = '普攻', '物攻', '物防', Fraction(1)
        passive_note = ''
        armor_factor = Fraction(1)
        if fighter.path == '灵修' and self.mana >= _SPELL_COST:
            technique, attack_stat, defense_stat, power = '法术', '法攻', '法防', Fraction(8, 5)
            self.mana -= _SPELL_COST
            if self._use_passive_once('flame'):
                power *= Fraction(7, 5)
                passive_note += '（焰印）'
            if self._use_passive_once('return'):
                self.mana += _SPELL_COST // 2
                passive_note += '（返还灵力）'
        elif fighter.path == '体修' and self.focus == _FOCUS_CAP:
            technique, power = '反击', Fraction(9, 5)
            self.focus = 0
            if 'crack' in self.passives:
                armor_factor = Fraction(1, 2)
                passive_note = '（穿甲）'

        defense = max(0, target.fighter.stats[defense_stat]) * armor_factor
        damage = max(0, stats[attack_stat]) * power * defense_scale / (defense_scale + defense)
        crit_rate = min(100, max(0, stats['暴击率']))
        crit = crit_rate == 100 or (crit_rate > 0 and rng.randrange(100) < crit_rate)
        if crit:
            damage *= Fraction(max(100, stats['暴击伤害']), 100)
        amount = max(1, int(damage))
        return amount, f'[{time}] {fighter.name} 对 {target.fighter.name} 施展{technique}{passive_note}，{"暴击，" if crit else ""}造成伤害 {amount}'

    def find_on_hit_affixes(self, target: '_State', amount: int) -> list[tuple[str, int]]:
        effects = []
        for kind, power in self.affixes:
            if kind == 'guard' or kind in self.used_affixes or (kind == 'freeze' and target.was_frozen):
                continue
            self.used_affixes.add(kind)
            effects.append((kind, power if kind == 'freeze' else max(1, amount * power // 100)))
        return effects

    def apply_on_hit_affixes(self, time: Fraction, effects: list[tuple[str, int]], log: list[str]) -> None:
        freeze = max((power for kind, power in effects if kind == 'freeze'), default=0)
        if freeze and not self.was_frozen:
            self.was_frozen = True
            delay = self.interval * Fraction(freeze, 100)
            self.turn_at += delay
            log.append(f'[{time}] {self.fighter.name} 陷入冰冻，下次行动延迟 {delay}')
        for kind, amount in effects:
            if kind == 'freeze':
                continue
            durations = (1, 2) if kind == 'bleed' else (1, 2, 3)
            for offset in durations:
                self.ticks.setdefault(time + offset, []).append((kind, amount))
            log.append(f'[{time}] {self.fighter.name} 陷入{AFFIX_NAMES[kind]}（每次 {amount}，共 {len(durations)} 次）')

    def receive(self, time: Fraction, damage: int, burn: int, hits: int, log: list[str]) -> None:
        # 以本批次预计掉血判定；护盾可吸收触发被动的一击，但灼伤穿盾。
        projected_hp = self.hp - max(0, damage - self.shield) - burn
        if projected_hp * 10 <= self.max_hp * 3:
            if self._use_passive_once('shield'):
                self.shield += max(1, self.max_hp // 5)
                log.append(f'[{time}] {self.fighter.name} 触发护盾 {self.shield}')
            guard = next((power for kind, power in self.affixes if kind == 'guard'), 0)
            if guard and 'guard' not in self.used_affixes:
                self.used_affixes.add('guard')
                extra = max(1, self.max_hp * guard // 100)
                self.shield += extra
                log.append(f'[{time}] {self.fighter.name} 触发护体，护盾 +{extra}')
        absorbed = min(damage, self.shield)
        if absorbed:
            self.shield -= absorbed
            log.append(f'[{time}] {self.fighter.name} 的护盾吸收 {absorbed} 伤害')
        self.hp = max(0, self.hp - (damage - absorbed + burn))
        if self.hp == 0:
            log.append(f'[{time}] {self.fighter.name} 气血耗尽，倒下')
        elif self.fighter.path == '体修':
            self.focus = min(_FOCUS_CAP, self.focus + hits)


def fight(left: tuple[Fighter, ...], right: tuple[Fighter, ...], rng: _Rng, defense_scale: int = 40) -> BattleResult:
    """每侧按队列优先攻击首位存活对手。双方同刻全灭或达到上限时判平。

    key 须在全场唯一；它只用于计数和稳定同刻的日志及随机数分配。
    defense_scale 应为正数，可由调用者按参战者的基础成长决定。
    暴击属性以整数百分数表达（如暴击伤害 150 表示 1.5 倍）。
    """
    if defense_scale <= 0:
        raise ValueError('defense_scale 必须为正数。')
    actions: dict[str, int] = {}
    for fighter in (*left, *right):
        if fighter.key in actions:
            raise ValueError(f'参战 key 重复：{fighter.key}')
        if fighter.path not in ('灵修', '体修'):
            raise ValueError(f'未知战斗流派：{fighter.path}')
        actions[fighter.key] = 0

    teams = ([_State(fighter) for fighter in left], [_State(fighter) for fighter in right])
    log: list[str] = []
    for batch in range(_BATCH_LIMIT + 1):
        alive = tuple([state for state in team if state.hp > 0] for team in teams)
        if not all(alive):
            winner = 0 if alive[0] else 1 if alive[1] else None
            return BattleResult(winner, tuple(log), actions,
                                {state.fighter.key: state.hp for team in teams for state in team})

        time = min(min(state.turn_at, min(state.ticks, default=state.turn_at)) for team in alive for state in team)
        if time > _TIME_LIMIT or batch == _BATCH_LIMIT:
            log.append('交锋已达战斗上限，未分胜负（平局）')
            break

        due = sorted(((state.fighter.key, side, state) for side, team in enumerate(alive)
                      for state in team if state.turn_at == time), key=lambda entry: entry[0])
        # 先记录同刻所有行动，再统一扣血；本轮新获得的劲力不能影响同刻反击。
        incoming: dict[str, tuple[_State, int, int]] = {}
        on_hit: dict[str, list[tuple[str, int]]] = {}
        for key, side, state in due:
            target = alive[1 - side][0]
            amount, entry = state.attack(target, time, defense_scale, rng)
            log.append(entry)
            actions[key] += 1
            state.turn_at += state.interval
            target_key = target.fighter.key
            _, damage, hits = incoming.get(target_key, (target, 0, 0))
            incoming[target_key] = (target, damage + amount, hits + 1)
            effects = state.find_on_hit_affixes(target, amount)
            if effects:
                on_hit.setdefault(target_key, []).extend(effects)
        targets = sorted((state.fighter.key, state) for team in alive for state in team)
        for key, target in targets:
            _, damage, hits = incoming.get(key, (target, 0, 0))
            burn = 0
            for kind, amount in target.ticks.pop(time, ()):
                log.append(f'[{time}] {target.fighter.name} 受到{AFFIX_NAMES[kind]}伤害 {amount}')
                if kind == 'burn':
                    burn += amount
                else:
                    damage += amount
            if damage or burn:
                target.receive(time, damage, burn, hits, log)
            if target.hp and key in on_hit:
                target.apply_on_hit_affixes(time, on_hit[key], log)

    return BattleResult(None, tuple(log), actions,
                        {state.fighter.key: state.hp for team in teams for state in team})
