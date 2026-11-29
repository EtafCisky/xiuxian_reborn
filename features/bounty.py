"""可重复接取的悬赏；进度只来自接取后的有效玩法事件。"""
from dataclasses import dataclass
from random import Random, SystemRandom

from .character import Character, REALMS


@dataclass(frozen=True)
class Bounty:
    number: str
    key: str
    name: str
    realm: int
    kind: str
    subject: str
    objective: str
    target: int
    unit: str
    stones: tuple[int, int]
    material: str
    quantity: tuple[int, int]


BOUNTIES = (
    Bounty('1', 'bamboo-survey', '巡查青竹山麓', 0, 'adventure', 'bamboo',
           '累计在青竹山麓历练', 30, '分钟', (150, 300), '灵草', (2, 4)),
    Bounty('2', 'sunset-survey', '巡查落霞古道', 1, 'adventure', 'sunset',
           '累计在落霞古道历练', 45, '分钟', (400, 800), '赤铜矿', (3, 5)),
    Bounty('3', 'mist-survey', '巡查雾隐秘谷', 2, 'adventure', 'mist',
           '累计在雾隐秘谷历练', 60, '分钟', (1000, 1800), '雾晶', (4, 7)),
    Bounty('4', 'dummy-trial', '挑战石傀儡', 0, 'trial_win', 'dummy',
           '累计在试炼中战胜石傀儡', 2, '次', (120, 240), '灵草', (1, 3)),
    Bounty('5', 'qingling-harvest', '收获灵草', 0, 'harvest', 'qingling',
           '从灵田收获灵草', 2, '株', (180, 360), '灵草', (2, 4)),
    Bounty('6', 'qi-brew', '炼制聚气丹', 0, 'brew', 'qi',
           '从丹炉领取聚气丹', 1, '枚', (50, 110), '灵草', (1, 2)),
    Bounty('7', 'copper-mining', '采炼赤铜', 0, 'mine', 'copper',
           '从矿脉采得赤铜矿', 2, '块', (150, 300), '灵草', (1, 3)),
    Bounty('8', 'tempered-forging', '试炼法器', 0, 'forge', 'tempered',
           '完成任意一次炼器并领取成品', 1, '次', (300, 600), '赤铜矿', (1, 2)),
)
_BOUNTIES_BY_KEY = {bounty.key: bounty for bounty in BOUNTIES}
_BOUNTIES_BY_NUMBER = {bounty.number: bounty for bounty in BOUNTIES}
_LEGACY_NAMES = {bounty.name: bounty for bounty in BOUNTIES if bounty.kind == 'adventure'}


def _objective_text(bounty: Bounty) -> str:
    return f'{bounty.objective} {bounty.target} {bounty.unit}'


def _progress_text(player: Character, bounty: Bounty) -> str:
    return f'{player.bounty_progress}/{bounty.target} {bounty.unit}'


def _reward_text(bounty: Bounty) -> str:
    low_stones, high_stones = bounty.stones
    low_quantity, high_quantity = bounty.quantity
    return f'灵石 ×{low_stones}～{high_stones}，{bounty.material} ×{low_quantity}～{high_quantity}'


def status(player: Character) -> str:
    lines = ['悬赏榜｜发送「悬赏 <编号>」揭榜。']
    active = _BOUNTIES_BY_KEY.get(player.bounty_key)
    if active is not None:
        ready = '｜差事已毕，发送「交差」领取' if player.bounty_progress >= active.target else ''
        lines.append(f'在办悬赏：{active.number}. {active.name}｜进度 {_progress_text(player, active)}{ready}。')
    elif player.bounty_key is not None:
        lines.append('当前悬赏记录无效，请先发送「放弃悬赏」。')
    else:
        lines.append('你尚未揭榜接取悬赏。')
    for bounty in BOUNTIES:
        locked = f'（需{REALMS[bounty.realm]}）' if player.realm < bounty.realm else ''
        lines.append(f'{bounty.number}. {bounty.name}{locked}：{_objective_text(bounty)}；'
                     f'赏赐 {_reward_text(bounty)}。')
    return '\n'.join(lines)


def accept(player: Character, name: str) -> str:
    if player.bounty_key is not None:
        raise ValueError('你已有悬赏在身，请先「交差」领取赏赐，或发送「放弃悬赏」。')
    selector = name.strip()
    bounty = _BOUNTIES_BY_NUMBER.get(selector) or _LEGACY_NAMES.get(selector)
    if bounty is None:
        raise ValueError('榜上未见此编号，单发「悬赏」查看。')
    # 历练结算按本趟总时长上报；中途接取会把接取前的时间也算进去。
    if bounty.kind == 'adventure' and player.adventure_route is not None:
        raise ValueError('你尚在历练途中，待本趟历练结束或发送「退出历练」折返后，方可接取此悬赏。')
    if player.realm < bounty.realm:
        raise ValueError(f'须达{REALMS[bounty.realm]}境界方可揭下此榜。')
    player.bounty_key = bounty.key
    player.bounty_progress = 0
    return f'已接取悬赏｜{bounty.number}. {bounty.name}：{_objective_text(bounty)}。办妥后发送「交差」。'


def claim(player: Character, rng: Random | None = None) -> str:
    if player.bounty_key is None:
        raise ValueError('眼下没有可领取的赏赐，可发送「悬赏」查看榜单。')
    bounty = _BOUNTIES_BY_KEY.get(player.bounty_key)
    if bounty is None:
        raise ValueError('悬赏记录无效，请先发送「放弃悬赏」。')
    if player.bounty_progress < bounty.target:
        raise ValueError(f'悬赏尚未完成，办妥再来交差｜进度 {_progress_text(player, bounty)}。')
    if rng is None:
        rng = SystemRandom()
    # 两次独立抽取均成功后再入账；未完成交差不会抽取或写入资源。
    stones = rng.randint(*bounty.stones)
    quantity = rng.randint(*bounty.quantity)
    wallet = player.stacks.setdefault('灵石', {})
    wallet['灵石'] = wallet.get('灵石', 0) + stones
    bag = player.stacks.setdefault('材料', {})
    bag[bounty.material] = bag.get(bounty.material, 0) + quantity
    player.bounty_key = None
    player.bounty_progress = 0
    return f'「{bounty.name}」已交差，已领取赏赐：灵石 ×{stones}，{bounty.material} ×{quantity}。'


def abandon(player: Character) -> str:
    if player.bounty_key is None:
        raise ValueError('你没有悬赏在身，无需放弃。')
    player.bounty_key = None
    player.bounty_progress = 0
    return '已放弃悬赏，本次差事的进度已清零。'


def record(player: Character, kind: str, subject: str, amount: int = 1) -> None:
    """上报已成功结算的事件；kind、subject 用稳定键，不使用显示名。"""
    if amount <= 0:
        return
    bounty = _BOUNTIES_BY_KEY.get(player.bounty_key)
    if bounty is not None and (bounty.kind, bounty.subject) == (kind, subject):
        player.bounty_progress = min(bounty.target, player.bounty_progress + amount)


def record_adventure(player: Character, route_key: str, minutes: int) -> None:
    record(player, 'adventure', route_key, minutes)
