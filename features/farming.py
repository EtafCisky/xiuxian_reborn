"""一块灵田，成熟后手动收获。"""
from math import ceil
from random import Random
from uuid import uuid4

from . import bounty
from .character import Character, SuccessRecorder, harvest_bonus, record_success, specialties

CROP_KEY = 'qingling'
CROP_NAME = '灵草'
SEED_NAME = '灵草种子'
GROW_SECONDS = 2 * 60 * 60
HARVEST_AMOUNT = 2
SEED_RETURN_PERCENT = 50


def _duration(player: Character, sect_bonus: int) -> int:
    discount = specialties(player.root).get('种植耗时', 0) + sect_bonus
    return max(1, GROW_SECONDS * (100 - discount) // 100)


def _time_text(seconds: int | float) -> str:
    hours, minutes = divmod(ceil(seconds / 60), 60)
    return (f'{hours} 小时' if hours else '') + (f'{minutes} 分钟' if minutes else '')


def status(player: Character, now: int, *, sect_bonus: int = 0) -> str:
    from .alchemy import life_effect

    if player.farm_crop is None and player.farm_ready is None:
        state = '灵畦尚空'
    elif player.farm_crop != CROP_KEY or player.farm_ready is None:
        state = '种植记录无效'
    elif now < player.farm_ready:
        state = f'{CROP_NAME}生长中，剩余 {_time_text(player.farm_ready - now)}'
    else:
        state = f'{CROP_NAME}已成熟，发送「收获」领取'
    count = player.stacks.get('种子', {}).get(SEED_NAME, 0)
    bonus = specialties(player.root).get('种植收获', 0)
    talent = f'｜收获天赋 +{bonus}%' if bonus else ''
    pending = life_effect(player, 'farm')
    notices = ''
    if player.farm_crop == CROP_KEY and player.farm_ready is not None and 'farm' in player.life_active:
        notices += '\n本轮已使用生活丹，药效将在本轮收获后结束。'
    if pending:
        notices += (f'\n待用丹｜下次种植耗时 -{pending.get("speed", 0)}%'
                    f'｜灵草产量 +{pending.get("yield", 0)}%（零头按概率）。')
    return (f'灵田 1：{state}。\n'
            f'{SEED_NAME}｜持有 {count} 粒，可用「种植 1」。\n'
            f'耗时 {_time_text(_duration(player, sect_bonus))}｜基础产出{CROP_NAME} ×{HARVEST_AMOUNT}{talent}｜'
            f'{SEED_RETURN_PERCENT}% 概率返种。种子可在四海商会购得。{notices}')


def plant(player: Character, name: str, now: int, *, sect_bonus: int = 0) -> str:
    from .alchemy import take

    if name.strip() not in ('1', CROP_KEY, CROP_NAME, SEED_NAME, '青灵草', '青灵草种子'):
        raise ValueError('未找到该种子，请查看灵田列表。')
    if player.farm_crop is not None or player.farm_ready is not None:
        raise ValueError('灵田 1 已占用，请先收获。')
    seeds = player.stacks.get('种子', {})
    count = seeds.get(SEED_NAME, 0)
    if count < 1:
        raise ValueError(f'没有{SEED_NAME}，可到四海商会购种。')
    seconds = _duration(player, sect_bonus)
    if count == 1:
        del seeds[SEED_NAME]
    else:
        seeds[SEED_NAME] = count - 1
    effect = take(player, 'farm')
    if effect:
        player.life_active['farm'] = effect.get('yield', 0)
        seconds = max(1, seconds * (100 - effect.get('speed', 0)) // 100)
    else:
        player.life_active.pop('farm', None)
    player.farm_crop, player.farm_ready = CROP_KEY, now + seconds
    player.farm_token = uuid4().hex
    used = '已消耗待用丹，本轮种植生效。' if effect else ''
    return f'已在灵田 1 种下{CROP_NAME}，{_time_text(seconds)}后可发送「收获」。{used}'


def harvest(player: Character, now: int | float, rng: Random, *, record: SuccessRecorder | None = None) -> str:
    if player.farm_crop is None and player.farm_ready is None:
        raise ValueError('灵田 1 没有种植作物。')
    if player.farm_crop != CROP_KEY or player.farm_ready is None:
        raise ValueError('种植记录无效。')
    if now < player.farm_ready:
        raise ValueError(f'{CROP_NAME}尚未成熟，还需 {_time_text(player.farm_ready - now)}。')
    token = player.farm_token
    if not token:
        raise ValueError('种植记录无效。')
    returned = rng.randrange(100) < SEED_RETURN_PERCENT
    pill_yield = player.life_active.get('farm', 0)
    bonus = harvest_bonus(player.root, '种植收获', HARVEST_AMOUNT, rng, extra_percent=pill_yield)
    amount = HARVEST_AMOUNT + bonus
    materials = player.stacks.setdefault('材料', {})
    materials[CROP_NAME] = materials.get(CROP_NAME, 0) + amount
    if returned:
        seeds = player.stacks.setdefault('种子', {})
        seeds[SEED_NAME] = seeds.get(SEED_NAME, 0) + 1
    player.farm_crop = player.farm_ready = player.farm_token = None
    player.life_active.pop('farm', None)
    bounty.record(player, 'harvest', CROP_KEY, amount)
    record_success(record, 'farm', CROP_KEY, token, amount, now)
    extra = f'，另收回{SEED_NAME} ×1' if returned else ''
    source = '加成' if pill_yield else '天赋'
    bonus_note = f'（{source}额外 +{bonus}）' if bonus else ''
    return f'收获{CROP_NAME} ×{amount}{bonus_note}{extra}。'
