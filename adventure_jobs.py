"""持久化历练结算与尽力投递的私聊提醒。"""
import asyncio
from time import time
from typing import Callable

from .features import adventure


def settle_and_read_notice(player, now: int):
    adventure.settle_due(player, now)
    if player.adventure_notice_pending and player.adventure_dm:
        return player.adventure_dm, player.adventure_result
    return None


class AdventureJobs:
    def __init__(self, store, send, logger, clock: Callable[[], float] = time):
        self.store, self.send, self.logger, self.clock = store, send, logger, clock
        self.retry_after: dict[str, float] = {}

    async def tick(self):
        accounts = await asyncio.to_thread(self.store.accounts_with_adventure_work)
        now = int(self.clock())
        notices = []
        for account in accounts:
            try:
                player = await asyncio.to_thread(self.store.get, account)
                due = adventure.deadline(player)
                if due is not None and now >= due:
                    notice = await asyncio.to_thread(self.store.change, account, lambda p: settle_and_read_notice(p, now))
                elif player.adventure_notice_pending and player.adventure_dm:
                    notice = player.adventure_dm, player.adventure_result
                else:
                    notice = None
                if notice and now >= self.retry_after.get(account, 0):
                    notices.append((account, *notice))
            except Exception:
                self.logger.exception('修仙历练自动结算失败')
        for account, destination, text in notices:
            try:
                if destination.split(':', 2)[1:2] != ['FriendMessage']:
                    raise ValueError('通知目标不是私聊')
                sent = await asyncio.wait_for(self.send(destination, text), timeout=4)
                if sent is False:
                    raise RuntimeError('私聊投递被适配器拒绝')
                def acknowledge(player):
                    if (player.adventure_dm, player.adventure_result) == (destination, text):
                        player.adventure_notice_pending = False
                await asyncio.to_thread(self.store.change, account, acknowledge)
                self.retry_after.pop(account, None)
            except Exception:
                self.retry_after[account] = now + 300
                self.logger.warning('修仙历练已结算，但私聊暂未送达；可用「历练」查看结果。')

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                self.logger.exception('修仙历练后台扫描失败')
            await asyncio.sleep(5)
