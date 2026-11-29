"""到期生产自动入袋；炉次提醒与成品在同一事务中入账。"""
import asyncio
from time import time
from uuid import uuid4

from .features import alchemy, forging, mining, sect, sect_tasks
from .features.character import SuccessRecorder

_MAX_NOTICES = 8
_RETRY_DELAYS = (300, 600, 1200)
_SEND_TIMEOUT = 4
_SCAN_INTERVAL = 5
_BREWS = frozenset(recipe.key for recipe in alchemy.RECIPES)
_FORGES = frozenset(recipe.key for recipe in forging.RECIPES)
_MINES = frozenset(vein.key for vein in mining.VEINS)


def _destination(player):
    target = player.production_dm
    if isinstance(target, str):
        parts = target.split(':', 2)
        if len(parts) == 3 and parts[0].strip() and parts[1] == 'FriendMessage' and parts[2].strip():
            return target
    return None


def _due(ready, now, before=None):
    return ready is not None and ready <= now and (before is None or ready < before)


def _has_due(player, now):
    return (
        (player.brew_recipe in _BREWS and _due(player.brew_ready, now))
        or (player.forge_recipe in _FORGES and _due(player.forge_ready, now))
        or (player.mine_vein in _MINES and _due(player.mine_ready, now))
    )


def settle_due(player, now: int, rng, *, mine_bonus: int = 0, record: SuccessRecorder | None = None,
               before: int | float | None = None) -> dict[str, str]:
    """就地结算；before 不包含该秒，now 仍用于最近 24 小时补发窗。"""
    results = {}
    brews = []
    while player.brew_recipe in _BREWS and _due(player.brew_ready, now, before):
        brews.append(alchemy.collect(player, now, rng, record=record))
    if brews:
        # 离线补发时逐炉结算，但把同次补发合为一条提醒，避免占满投递队列。
        if len(brews) == 1:
            results['brew'] = brews[0]
        else:
            sample = brews if len(brews) <= 4 else [*brews[:2], '其余炉次一并入袋，完整数量请查「背包」。', brews[-1]]
            results['brew'] = '\n'.join((f'炉火歇了歇。丹炉本次补发 {len(brews)} 炉：', *sample))
    if player.forge_recipe in _FORGES and _due(player.forge_ready, now, before):
        results['forge'] = forging.collect(player, now, rng, record=record)
    if results and _destination(player):
        player.production_notices.extend((uuid4().hex, text) for text in results.values())
        # 通知是尽力投递；积压时保留最近通知，不影响已结算的资产。
        player.production_notices[:] = player.production_notices[-_MAX_NOTICES:]
    mine = mining.settle_due(player, now, rng, sect_bonus=mine_bonus, record=record, before=before)
    if mine is not None:
        results['mine'] = mine
    return results


def settle_for_account(store, db, account, player, now: int, rng, *,
                       before: int | float | None = None) -> dict[str, str]:
    """在该角色的 change_with_db 写事务内一起提交资产、委托和提醒。"""
    def record(event, key, amount, at):
        sect_tasks.record(store, db, account, event, key, amount, at)

    mine_bonus = (sect.bonus(db, account, 'mine')
                  if player.mine_vein in _MINES and _due(player.mine_ready, now, before) else 0)
    return settle_due(player, now, rng, mine_bonus=mine_bonus, record=record, before=before)


def _state(notice_id):
    # 持久化仍是 [ID, 正文]，ID 后缀记录领取次数与下次可尝试的时间；
    # UUID 始终不变，完整领取 ID 又能区分同一通知的不同次发送。
    parts = notice_id.rsplit('~', 2)
    if len(parts) == 3:
        try:
            return parts[0], int(parts[1]), int(parts[2])
        except ValueError:
            pass
    return notice_id, 0, 0


def _claimable_ids(player, now):
    return [notice_id for notice_id, _ in player.production_notices if _state(notice_id)[2] <= now][:_MAX_NOTICES]


def _claim(player, expected_id, now):
    for i, (notice_id, text) in enumerate(player.production_notices):
        if notice_id != expected_id:
            continue
        uid, attempts, retry_at = _state(notice_id)
        if retry_at > now:
            break
        destination = _destination(player)
        # The last send might have been interrupted before it could remove the notice.
        if not destination or attempts >= len(_RETRY_DELAYS):
            del player.production_notices[i]
            break
        claim_id = f'{uid}~{attempts + 1}~{now + _RETRY_DELAYS[attempts]}'
        player.production_notices[i] = (claim_id, text)
        return destination, claim_id, text, attempts + 1 == len(_RETRY_DELAYS)
    return None


def _acknowledge(player, claim_id):
    player.production_notices[:] = [entry for entry in player.production_notices if entry[0] != claim_id]


class ProductionJobs:
    def __init__(self, store, send, logger, rng, clock=time):
        self.store, self.send, self.logger, self.rng, self.clock = store, send, logger, rng, clock

    async def tick(self):
        now = int(self.clock())
        accounts = await asyncio.to_thread(self.store.accounts_with_production_work, now)
        deliveries = []
        clean_scan = True
        # 先补发所有可结算资产。贡献按生产到期秒归属，不按补发秒归属。
        for account in accounts:
            try:
                player = await asyncio.to_thread(self.store.get, account)
                if _has_due(player, now):
                    def settle(player, db):
                        settle_for_account(self.store, db, account, player, now, self.rng)
                        return _claimable_ids(player, now)
                    notice_ids = await asyncio.to_thread(self.store.change_with_db, account, settle)
                else:
                    notice_ids = _claimable_ids(player, now)
                deliveries.extend((account, notice_id) for notice_id in notice_ids)
            except Exception:
                clean_scan = False
                self.logger.exception('修仙生产自动结算失败')
        # 任何角色补发失败都将周结顺延至下一次扫描，避免因暂时写入失败漏记旧周。
        if clean_scan:
            try:
                await asyncio.to_thread(sect_tasks.settle, self.store, now)
            except Exception:
                self.logger.exception('修仙宗门委托周结算失败')
        # 网络异常不得回滚或阻塞上述数据库提交。
        for account, notice_id in deliveries:
            try:
                await self._deliver(account, notice_id)
            except Exception:
                self.logger.exception('修仙生产处理私聊通知失败')

    async def _deliver(self, account, notice_id):
        # 扫描快照可能落后；领取和回执均按 ID 重新检查，避免并发误删或重复领取。
        now = int(self.clock())
        claim = await asyncio.to_thread(self.store.change, account, lambda player: _claim(player, notice_id, now))
        if not claim:
            return
        destination, claim_id, text, final_attempt = claim
        try:
            sent = await asyncio.wait_for(self.send(destination, text), timeout=_SEND_TIMEOUT)
            if sent is False:
                raise RuntimeError('私聊投递被适配器拒绝')
        except Exception:
            if not final_attempt:
                self.logger.warning('修仙生产已结算，但私聊未送达；可查看背包。')
                return
            self.logger.warning('修仙生产已结算，私聊重试用尽；可查看背包。')
        await asyncio.to_thread(self.store.change, account, lambda player: _acknowledge(player, claim_id))

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                self.logger.exception('修仙生产后台扫描失败')
            await asyncio.sleep(_SCAN_INTERVAL)
