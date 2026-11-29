"""同一时间持续采掘一条矿脉，到期自动结算。"""
from dataclasses import dataclass
from math import ceil
from random import Random
from uuid import uuid4

from . import bounty
from .character import Character, REALMS, SuccessRecorder, harvest_bonus, record_success, specialties

RARE_MATERIAL = '天陨玄晶'
_CATCH_UP_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Vein:
    key: str
    name: str
    material: str
    realm: int
    seconds: int
    amount: int
    rare_percent: int = 0
    aliases: tuple[str, ...] = ()


VEINS = (
    Vein('copper', '赤铜矿脉', '赤铜矿', 0, 2 * 3600, 2),
    Vein('iron', '铁矿脉', '铁矿', 1, 3 * 3600, 1, aliases=('墨纹铁矿脉', '墨纹铁')),
    Vein('stardust', '灵砂矿脉', '灵砂', 2, 4 * 3600, 1,
         rare_percent=5, aliases=('星纹砂矿脉', '星纹砂')),
)
_BY_KEY = {vein.key: vein for vein in VEINS}


def _duration(vein: Vein, discount: int) -> int:
    return max(1, vein.seconds * (100 - discount) // 100)


def _duration_text(seconds: int) -> str:
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return ' '.join(f'{value} {unit}' for value, unit in
                    ((hours, '小时'), (minutes, '分钟'), (seconds, '秒')) if value)


def status(player: Character, now: int, *, sect_bonus: int = 0) -> str:
    from .alchemy import life_effect

    active = _BY_KEY.get(player.mine_vein)
    ready = player.mine_ready
    if player.mine_vein is None and ready is None:
        state = '尚未开采'
    elif active is None or ready is None:
        state = '采掘记录无效，可发送「停矿」清理'
    elif now < ready:
        state = f'{active.name}采掘中，距下轮结算剩余 {_duration_text(ready - now)}'
    else:
        state = f'{active.name}采掘中，有产出待自动结算'
    lines = [f'采掘：{state}。',
             '矿脉｜发送「挖矿 <编号>」开采，「停矿」停止。产出自动入袋。',
             '只补发最近 24 小时内到期的周期；到期已满 24 小时且未结算的周期将跳过。']
    if active is not None and ready is not None and 'mine' in player.life_active:
        lines.append('本轮已使用生活丹，之后的自动续轮不继承药效。')
    pending = life_effect(player, 'mine')
    if pending:
        lines.append(f'待用丹｜下次手动开采的首轮耗时 -{pending.get("speed", 0)}%'
                     f'｜主产量 +{pending.get("yield", 0)}%（零头按概率）；自动续轮不会消耗。')
    if player.mine_result:
        lines.append(f'最近结算｜{player.mine_result}')
    talents = specialties(player.root)
    discount = talents.get('灵矿周期', 0) + sect_bonus
    for number, vein in enumerate(VEINS, 1):
        access = '已解锁' if player.realm >= vein.realm else f'需{REALMS[vein.realm]}'
        rare = f'｜每轮独立有 {vein.rare_percent}% 概率额外获得{RARE_MATERIAL} ×1' if vein.rare_percent else ''
        lines.append(f'{number}. {vein.name}（{access}）：每轮 {_duration_text(_duration(vein, discount))}｜'
                     f'基础产出{vein.material} ×{vein.amount}{rare}。')
    bonus = talents.get('挖矿收获', 0)
    if bonus:
        lines.append(f'灵根天赋｜主产量 +{bonus}%（零头按概率额外产出）。')
    return '\n'.join(lines)


def start(player: Character, name: str, now: int, *, sect_bonus: int = 0) -> str:
    from .alchemy import take

    selector = name.strip()
    vein = next((vein for number, vein in enumerate(VEINS, 1)
                 if selector in (str(number), vein.key, vein.name, vein.material, *vein.aliases)), None)
    if vein is None:
        raise ValueError('未找到此矿脉，发送「矿脉」查看矿脉列表。')
    if player.mine_vein == vein.key and player.mine_ready is not None:
        raise ValueError(f'已在开采{vein.name}，无需重复开采。')
    if player.mine_vein is not None or player.mine_ready is not None:
        raise ValueError('已有采掘记录，换矿请先发送「停矿」。')
    if player.realm < vein.realm:
        raise ValueError(f'须达{REALMS[vein.realm]}境界，方能开采{vein.name}。')
    period = _duration(vein, specialties(player.root).get('灵矿周期', 0) + sect_bonus)
    effect = take(player, 'mine')
    if effect:
        player.life_active['mine'] = effect.get('yield', 0)
    else:
        player.life_active.pop('mine', None)
    seconds = max(1, period * (100 - effect.get('speed', 0)) // 100)
    player.mine_vein, player.mine_ready = vein.key, now + seconds
    # 只有首轮到期受丹药缩时；后续离线轮以未服丹的周期计算。
    player.mine_period, player.mine_token = period, uuid4().hex
    used = '已消耗待用丹，仅首轮生效。' if effect else ''
    return f'已开始持续开采{vein.name}，{_duration_text(seconds)}后首次自动结算，发送「停矿」可停止。{used}'


def stop(player: Character) -> str:
    if player.mine_vein is None and player.mine_ready is None:
        raise ValueError('当前没有正在开采的矿脉。')
    player.mine_vein = player.mine_ready = None
    player.mine_period = player.mine_token = None
    player.life_active.pop('mine', None)
    return '已停止采矿，未完成的周期不产出材料。'


def settle_due(player: Character, now: int, rng: Random, *, sect_bonus: int = 0,
               record: SuccessRecorder | None = None, before: int | float | None = None) -> str | None:
    vein = _BY_KEY.get(player.mine_vein)
    ready = player.mine_ready
    if vein is None or ready is None or now < ready or (before is not None and ready >= before):
        return None

    root_discount = specialties(player.root).get('灵矿周期', 0)
    seconds, token = player.mine_period, player.mine_token
    if seconds is None or seconds <= 0 or not token:
        raise ValueError('采掘记录无效，可发送「停矿」清理。')
    last = now if before is None else min(now, ceil(before) - 1)
    due = (last - ready) // seconds + 1
    # 只结算到期日在 (now - 24h, now] 的周期，仍要将跳过的周期计入时间线。
    skipped = min(due, max(0, (now - _CATCH_UP_SECONDS - ready) // seconds + 1))
    cycles = due - skipped
    pill_yield = player.life_active.get('mine', 0)
    bonus = rare = 0
    for cycle in range(skipped, due):
        extra = harvest_bonus(player.root, '挖矿收获', vein.amount, rng,
                              extra_percent=pill_yield if cycle == 0 else 0)
        bonus += extra
        if vein.rare_percent and rng.randrange(100) < vein.rare_percent:
            rare += 1
        at = ready + cycle * seconds
        record_success(record, 'mine', vein.key, token, vein.amount + extra, at, cycle=at)
    amount = vein.amount * cycles + bonus
    if cycles:
        bag = player.stacks.setdefault('材料', {})
        bag[vein.material] = bag.get(vein.material, 0) + amount
        if rare:
            bag[RARE_MATERIAL] = bag.get(RARE_MATERIAL, 0) + rare

    next_ready = ready + due * seconds
    next_period = _duration(vein, root_discount + sect_bonus)
    adjusted_ready = next_ready - seconds + next_period
    # 当前堂加成只给下一轮，不追溯补发；截止线后的既有历史轮也不能改期。
    if next_ready > now and adjusted_ready > now:
        next_ready, seconds = adjusted_ready, next_period
    player.mine_ready, player.mine_period = next_ready, seconds
    player.life_active.pop('mine', None)
    if vein.key == 'copper':
        bounty.record(player, 'mine', vein.key, amount)
    source = '加成' if pill_yield and not skipped else '天赋'
    bonus_note = f'（{source}额外 +{bonus}）' if bonus else ''
    extra = f'，另得{RARE_MATERIAL} ×{rare}' if rare else ''
    capped = f'另有 {skipped} 轮到期已满 24 小时，未补发。' if skipped else ''
    player.mine_result = f'采矿结算（{cycles} 轮）：{vein.material} ×{amount}{bonus_note}{extra}，已收入背包。{capped}'
    return player.mine_result
