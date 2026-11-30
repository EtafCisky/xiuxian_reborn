"""Read-only realm and wealth ranks: all current characters of one adapter instance."""
import json

from . import auction
from .character import display_dao, format_xp, realm_label

_LIMIT = 10


def _board(store, account: str, *, wealth: bool) -> str:
    try:
        identity = json.loads(account)
        if not (isinstance(identity, list) and len(identity) == 2
                and all(isinstance(part, str) and part for part in identity)):
            raise ValueError
        scope, _ = identity
    except (TypeError, ValueError):
        raise ValueError('当前消息无法识别账号。') from None
    scoped = "CASE WHEN json_valid(c.account) THEN json_extract(c.account, '$[0]') END = ?"
    with store._connection() as db:
        db.execute('BEGIN')
        balances = {}
        if wealth and auction._initialized(db):
            balances = dict(db.execute('SELECT player, SUM(escrow) FROM auction_lots '
                                       'WHERE scope = ? AND outcome IS NULL AND player IS NOT NULL GROUP BY player',
                                       (scope,)))
        entries = []
        for key, payload in db.execute(f'SELECT c.account, c.payload FROM characters c WHERE {scoped}', (scope,)):
            player = store._decode(payload)
            if wealth:
                amount = player.stacks.get('灵石', {}).get('灵石', 0) + balances.get(key, 0)
                order, detail = (-amount,), f'{amount} 灵石'
            else:
                order = (-player.realm, -player.stage, -player.cultivation)
                detail = f'{realm_label(player)}｜修为 {format_xp(player.cultivation)}'
            name = ' '.join(display_dao(player).split())[:32] or '无名道友'
            entries.append((order, key, name, detail))
    entries.sort()  # 同值由账号键稳定打破，账号本身不显示。
    title = ('【财富排行】按灵石总额（含未结算的拍卖押金，不估价装备材料）'
             if wealth else '【境界修为排行】先按境界与层期，再按当前修为')
    lines = [f'{title}｜本适配器前 {_LIMIT} 名']
    if not entries:
        return '\n'.join([*lines, '暂无角色上榜。'])
    for rank, (_, key, name, detail) in enumerate(entries, 1):
        if rank > _LIMIT and key != account:
            continue
        lines.append(f'{rank}. {name}｜{detail}' + ('（你）' if key == account else ''))
    return '\n'.join(lines)


def cultivation_rank(store, account: str) -> str:
    return _board(store, account, wealth=False)


def wealth_rank(store, account: str) -> str:
    return _board(store, account, wealth=True)
