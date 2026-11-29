"""离线历练；到期时的收益只按预定时长计算。"""
from dataclasses import dataclass

from . import bounty
from .character import Character, REALMS, XP_SCALE, format_xp


@dataclass(frozen=True)
class Route:
    key: str
    name: str
    realm: int
    minutes: int
    cultivation_interval: int
    stones: int  # 基础每趟灵石，固定按路线结算。
    material: str
    material_interval: int


ROUTES = (
    Route('bamboo', '青竹山麓', 0, 30, 3, 450, '灵草', 10),
    Route('sunset', '落霞古道', 1, 45, 2, 1350, '赤铜矿', 15),
    Route('mist', '雾隐秘谷', 2, 60, 1, 3600, '雾晶', 20),
)
_BY_KEY = {route.key: route for route in ROUTES}


def deadline(player: Character) -> int | None:
    route = _BY_KEY.get(player.adventure_route)
    if route is None or player.adventure_since is None:
        return None
    return player.adventure_until


def list_routes(player: Character, now: int | None = None) -> str:
    lines = ['游历山川｜发送「历练 1」启程，历练期满自动结算。']
    until = deadline(player)
    if player.adventure_route is not None:
        if until is None:
            lines.append('这趟历练的记录无效，可用「退出历练」清除。')
        else:
            route = _BY_KEY[player.adventure_route]
            remaining = max(0, until - now) if now is not None else None
            status = (f'离归程约还有 {(remaining + 59) // 60} 分钟' if remaining else
                      '历练期满，等候自动结算' if remaining == 0 else '历练中')
            lines.append(f'当前去处：{route.name}｜{status}。')
    if player.adventure_result:
        lines.append(f'上次所得：{player.adventure_result}')
    for number, route in enumerate(ROUTES, 1):
        availability = '可启程' if player.realm >= route.realm else f'需{REALMS[route.realm]}'
        lines.append(f'{number}. {route.name}（{availability}）：{route.minutes} 分钟｜'
                     f'灵石 ×{route.stones}｜可得 {route.material}')
    return '\n'.join(lines)


def start(player: Character, name: str, now: int) -> str:
    if player.secret_run is not None or player.team_id is not None:
        raise ValueError('请先离开秘境或退队，再启程历练。')
    if player.retreat_since is not None:
        raise ValueError('你尚在闭关，请先「出关」，再启程历练。')
    if player.adventure_route is not None:
        raise ValueError('你尚在历练途中，请等候自动结算，或发送「退出历练」提前折返。')
    name = name.strip()
    route = next((route for index, route in enumerate(ROUTES, 1) if name in (str(index), route.name, route.key)), None)
    if route is None:
        raise ValueError('未找到这处历练之地，单发「历练」查看路线和编号。')
    if player.realm < route.realm:
        raise ValueError(f'此地须达{REALMS[route.realm]}境界方可前往。')
    player.adventure_route, player.adventure_since = route.key, now
    player.adventure_until = now + route.minutes * 60
    return f'已前往{route.name}历练，{route.minutes} 分钟后自动结算。可单发「历练」查看行程。'


def settle_due(player: Character, now: int) -> str | None:
    until = deadline(player)
    if until is None or now < until:
        return None
    route = _BY_KEY[player.adventure_route]
    minutes = (until - player.adventure_since) // 60
    cultivation = (minutes // route.cultivation_interval) * XP_SCALE
    stones = route.stones
    materials = minutes // route.material_interval
    player.cultivation += cultivation
    wallet = player.stacks.setdefault('灵石', {})
    wallet['灵石'] = wallet.get('灵石', 0) + stones
    bag = player.stacks.setdefault('材料', {})
    bag[route.material] = bag.get(route.material, 0) + materials
    player.adventure_route = player.adventure_since = player.adventure_until = None
    bounty.record_adventure(player, route.key, minutes)
    player.adventure_result = (f'自{route.name}历练归来（{minutes} 分钟），此行所得：'
                               f'修为 +{format_xp(cultivation)}，灵石 +{stones}，{route.material} ×{materials}。')
    player.adventure_notice_pending = True
    return player.adventure_result


def cancel(player: Character) -> str:
    if player.adventure_route is None:
        raise ValueError('你未踏上历练之途，无需退出。')
    player.adventure_route = player.adventure_since = player.adventure_until = None
    return '已退出历练，提前折返无收益，也不计入悬赏进度。'
