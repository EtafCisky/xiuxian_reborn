"""AstrBot 指令适配；玩法规则不依赖宿主。"""
import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import SystemRandom
from time import monotonic, time

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import At, Plain
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.star.filter.command import CommandFilter
from astrbot.core.star.star_handler import star_handlers_registry

from .adventure_jobs import AdventureJobs
from .features import (adventure, alchemy, auction, bounty, character, farming, forging,
                       dual, duel, item_guide, leaderboards, loadout, mining, progression,
                       secret, sect, sect_tasks, shop, team, trials)
from .features import fragments
from .production_jobs import ProductionJobs, settle_for_account
from .storage import CharacterStore

NAME = 'astrbot_plugin_xiuxian_reborn'
_BEIJING = timezone(timedelta(hours=8))


def account(event: AstrMessageEvent) -> str:
    platform, sender = event.get_platform_id(), event.get_sender_id()
    if not platform or not sender:
        raise ValueError('当前消息无法识别账号。')
    return json.dumps([platform, sender])


def _positive_digits(value: str) -> bool:
    return isinstance(value, str) and bool(value) and value.isascii() and value.isdecimal() and value[0] != '0'


def panel(player: character.Character, partner: str | None = None) -> str:
    state = ('秘境中' if player.secret_run is not None else f'组队中（{player.team_id}）' if player.team_id is not None
             else '闭关中' if player.retreat_since is not None
             else '历练中' if player.adventure_route else '空闲')
    gold = player.stacks.get('灵石', {}).get('灵石', 0)
    lines = [f'【仙籍】姓名：{player.name}｜道号：{character.display_dao(player)}',
             f'道侣：{partner or "暂无"}',
             f'{player.path}｜{character.realm_label(player)}',
             f'修为：{character.format_xp(player.cultivation)}｜灵根：{player.root}｜体质：{player.body or "无"}',
             f'状态：{state}｜灵石：{gold}',
             '属性　最终（基础＋灵根＋装备＋秘籍＋永久丹药）']
    if player.battle_pill:
        lines.append(f'待生效战斗丹：{player.battle_pill}')
    if player.life_pills:
        lines.append('待生效生活丹：' + '、'.join(player.life_pills.values()))
    for stat in loadout.totals(player):
        unit = '%' if stat.percent else ''
        parts = '＋'.join(f'{value}{unit}' for value in (stat.base, stat.root_bonus, stat.gear_bonus, stat.manual_bonus, stat.pill_bonus))
        lines.append(f'{stat.name}：{stat.total}{unit}（{parts}）')
    for label, value in character.specialties(player.root).items():
        active = '（双方共享）' if label == '双修收益' else ''
        sign = '+' if label in character.YIELD_SPECIALTIES or label == '双修收益' else '−'
        lines.append(f'{label}：{sign}{value}%{active}')
    return '\n'.join(lines)


GROUP_PREFIXES = '/.。'


def _group_command(event):
    """Match only this plugin's enabled command names, including managed aliases."""
    if event.is_at_or_wake_command or not event.get_group_id():
        return None
    message = event.get_message_str().strip()
    if not message or message[0] not in GROUP_PREFIXES:
        return None
    text = ' '.join(message[1:].split())
    for handler in star_handlers_registry.get_handlers_by_module_name(__name__):
        if not handler.enabled:
            continue
        for rule in handler.event_filters:
            if isinstance(rule, CommandFilter) and any(
                text == name or text.startswith(name + ' ')
                for name in rule.get_complete_command_names() if name
            ):
                return handler, text
    return None


class GroupPrefixFilter(filter.CustomFilter):
    def filter(self, event, cfg):
        return _group_command(event) is not None


@register(NAME, 'Xiuxian Reborn', '按玩法分区的修仙模拟器', '1.4.2')
class XiuxianReborn(Star):
    def __init__(self, context: Context, config=None):
        super().__init__(context)
        self.context = context
        self.config = config if config is not None else {}
        self.store = CharacterStore(Path(StarTools.get_data_dir(NAME)) / 'characters.sqlite3')
        self.rng = SystemRandom()
        self._job_task = None
        self._jobs = AdventureJobs(self.store, self._send_adventure_dm, logger)

        self._auction_task = None
        self._next_napcat_probe = 0.0

        self._production_task = None
        self._production_jobs = ProductionJobs(self.store, self._send_adventure_dm, logger, self.rng)

    async def initialize(self):
        if self._job_task is None or self._job_task.done():
            self._job_task = asyncio.create_task(self._jobs.run())
        if self._auction_task is None or self._auction_task.done():
            self._auction_task = asyncio.create_task(self._run_auction())

        if self._production_task is None or self._production_task.done():
            self._production_task = asyncio.create_task(self._production_jobs.run())

    async def terminate(self):
        tasks = [task for task in (self._job_task, self._auction_task, self._production_task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._job_task = self._auction_task = self._production_task = None

    async def _run_auction(self):
        while True:
            try:
                await asyncio.to_thread(auction.advance, self.store, int(time()))
            except Exception:
                logger.exception('四海拍卖行后台结算失败')
            try:
                await asyncio.to_thread(dual.settle, self.store, time)
            except Exception:
                logger.exception('修仙双修后台结算失败')
            await asyncio.sleep(15)

    async def _send_adventure_dm(self, destination, text):
        return await self.context.send_message(destination, MessageChain().message(text))

    def _create(self, event, path):
        player = self.store.add(account(event), lambda: character.create(event.get_sender_name() or '无名道友', path, self.rng))
        root_name = player.root if player.root.endswith('灵根') else f'{player.root}灵根'
        return f'建号成功，道籍已立：{player.path}｜{root_name}｜体质：{player.body or "无"}。可用「仙籍」「闭关」。'

    @staticmethod
    def _breakthrough_info(player, use_pill):
        target, required, success, death = progression.breakthrough_info(player, use_pill)
        cost = character.format_xp(required)
        pill_name = progression.breakthrough_pill_name(player, use_pill)
        prepared = progression.prepared_breakthrough_bonus(player)
        pill_note = f'已预服药力：+{prepared} 个百分点（冲关结算后清空）。\n' if prepared else ''
        if pill_name:
            pill_note += f'本次若按此方案冲关，还会另消耗{pill_name} ×1。\n'
        risk = ('死亡重置修为和境界，随机继承 60%～100% 资产。' if death
                else '小境界突破不会死亡，失败只扣上述修为。')
        if death and (player.farm_crop or player.brew_recipe or player.mine_vein or player.forge_recipe):
            risk += ' 尚未领取的作物、丹药、矿料和器炉成品将随死亡清除。'
        return (f'目标：{target}｜现有修为 {character.format_xp(player.cultivation)}\n'
                f'修为门槛：{cost}；实际冲关无论成败都扣除此数额。\n'
                f'成功 {success}%／失败存活 {100-success-death}%／死亡 {death}%\n{pill_note}{risk}')

    def _attempt(self, player, use_pill):
        result = progression.breakthrough(player, self.rng, use_pill=use_pill)
        spent = f'已扣除 {character.format_xp(result.loss)} 修为。'
        if result.pill_name:
            spent += f'已消耗{result.pill_name} ×1。'
        if result.outcome == '成功':
            return (f'突破成功，进入{character.realm_label(player)}。{spent}'
                    f'剩余 {character.format_xp(player.cultivation)} 修为。')
        if result.outcome == '失败存活':
            return f'突破失败。{spent}剩余 {character.format_xp(player.cultivation)} 修为。'
        return (f'突破死亡，重回炼气。{spent}剩余修为清零，继承比例 {result.inheritance_rate}%。\n'
                f'保留：{"、".join(result.kept) or "无"}\n损失：{"、".join(result.lost) or "无"}')

    @filter.custom_filter(GroupPrefixFilter)
    async def prefixed_group_command(self, event: AstrMessageEvent):
        """Route an explicit group prefix through the same managed command filters."""
        match = _group_command(event)
        if match is None:
            return
        handler, text = match
        cfg = self.context.get_config(umo=event.unified_msg_origin)
        original_text, original_wake = event.message_str, event.is_at_or_wake_command
        extras = event.get_extra(default={})
        missing = object()
        original_params = extras.pop('parsed_params', missing)
        try:
            # Scope the synthetic wake state to validation; other plugins never see it.
            event.message_str = text
            event.is_at_or_wake_command = True
            if not all(rule.filter(event, cfg) for rule in handler.event_filters):
                return
            params = event.get_extra('parsed_params', {})
        except ValueError as exc:
            error = str(exc)
        else:
            error = None
        finally:
            event.message_str, event.is_at_or_wake_command = original_text, original_wake
            extras.pop('parsed_params', None)
            if original_params is not missing:
                extras['parsed_params'] = original_params
        if error is not None:
            yield event.plain_result(error)
            return
        async for reply in getattr(self, handler.handler_name)(event, **params):
            yield reply

    @filter.command('小窗测试')
    async def napcat_probe(self, event: AstrMessageEvent, extra: str = ''):
        group = event.get_group_id()
        sender = event.get_sender_id()
        if extra:
            yield event.plain_result('用法：在测试群发送「/小窗测试」，不用附带账号或消息。')
            return
        if (event.get_platform_name() != 'aiocqhttp' or not _positive_digits(group)
                or not _positive_digits(sender)):
            yield event.plain_result('请从 NapCat 接入的 QQ 测试群发「/小窗测试」。')
            return
        platform_id = event.get_platform_id()
        lookup = getattr(self.context, 'get_platform_inst', None)
        platform = lookup(platform_id) if platform_id and callable(lookup) else None
        get_client = getattr(platform, 'get_client', None)
        client = get_client() if callable(get_client) else None
        call_action = getattr(client, 'call_action', None)
        if not callable(call_action):
            yield event.plain_result('找不到当前 OneBot 客户端，未试发。')
            return
        now = monotonic()
        if now < self._next_napcat_probe:
            yield event.plain_result('测试过于频繁，请稍候再试（全插件每 30 秒可试发一次）。')
            return
        self._next_napcat_probe = now + 30
        try:
            info = await asyncio.wait_for(call_action('get_version_info'), timeout=5)
            if not isinstance(info, dict) or info.get('app_name') != 'NapCat.Onebot':
                text = '当前 OneBot 客户端未识别为 NapCat，未试发。'
            else:
                result = await asyncio.wait_for(call_action(
                    'send_private_msg', user_id=sender, group_id=group,
                    message=[{'type': 'text', 'data': {'text': '【修仙新篇】这是一条小窗测试消息。'}}],
                ), timeout=12)
                if isinstance(result, dict) and result.get('message_id') is not None:
                    text = 'NapCat 已返回消息 ID。请确认测试文字是在小窗、群里，还是没有看到。'
                else:
                    text = 'NapCat 未返回消息 ID，送达未知；请检查小窗和测试群。'
        except TimeoutError:
            text = 'NapCat 响应超时，送达未知；请先检查小窗和测试群，再决定是否重试。'
        except Exception as exc:
            text = f'NapCat 试发失败（{type(exc).__name__}），可查看 NapCat 本机日志。'
        yield event.plain_result(text)

    @filter.command('修仙帮助')
    async def help(self, event: AstrMessageEvent):
        yield event.plain_result(
            '【修仙新篇 · 道途指引】\n'
            '入门：建号 灵修／建号 体修 · 仙籍 · 改姓名 · 改道号 · 销号（需要二次确认）\n'
            '修炼：闭关 · 出关 · 突破信息（查看要求）· 突破（立即尝试）· 服丹 <丹名>（冲关丹可预服叠加）\n'
            '日常：历练 · 历练 1（自动发奖）· 退出历练\n'
            '悬赏：悬赏 · 悬赏 1 · 交差 · 放弃悬赏\n'
            '四海商会：商店 · 购买 <编号>\n'
            '四海拍卖行：拍卖行 · 竞拍 <拍品号> <灵石总价>\n'
            '灵田与丹炉：灵田 · 种植 1 · 收获 · 炼丹 · 炼丹 1 · 服丹 聚气丹\n'
            '矿脉与器炉：矿脉 · 挖矿 <编号> · 停矿 · 炼器 · 炼器 <编号>\n'
            '试炼：试炼（查看列表）· 试炼 石傀儡（自动开战）\n'
            '秘境：秘境 · 秘境 青石洞 · 选择 <首领> · 探索 · 退出秘境\n'
            '组队：组队 @队友（发邀请）· 同意 <队伍ID> · 组队（查看队伍）· 退队\n'
            '组队秘境：组队秘境 <名称或编号> · 组队选择 <首领> · 组队探索（金丹起推荐三人）\n'
            '招募：招募 [秘境] · 招募板 · 加入招募 <队号> · 撤销招募\n'
            '宗门：宗门帮助 · 宗门列表 · 宗门名单 · 宗门任务 · 周委托排行\n'
            '互动：合欢阁 · 双修 <QQ号或@队友> [分钟] · 接受双修 <编号> · 结为道侣 <QQ号或@队友> · 接受道侣 <编号>\n'
            '切磋：切磋 <QQ号或@对手> · 接受切磋 <编号>\n'
            '排行：战力排行（切磋积分）· 境界修为排行 · 财富排行\n'
            '图鉴：道具 <名称或货号>\n'
            '配装：背包 · 装备 <名称> · 卸下 <部位>\n'
            '秘籍：秘籍（已研习列表）· 研习 <名称> · 合成秘籍 <名称>（同名残篇×10）'
        )

    @filter.command('建号')
    async def create_character(self, event: AstrMessageEvent, path: str = ''):
        try:
            text = await asyncio.to_thread(self._create, event, path)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('销号')
    async def delete_character(self, event: AstrMessageEvent, name: str = ''):
        try:
            choice = name.strip()
            if choice not in ('', '确认'):
                raise ValueError('用法：销号、销号 确认。')
            text = await asyncio.to_thread(self.store.delete, account(event), choice == '确认', time)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    def _qq_admin(self, event):
        admins = self.config.get('admin_qq')
        sender = event.get_sender_id()
        if (event.get_platform_name() != 'aiocqhttp' or not _positive_digits(sender)
                or not isinstance(admins, list)
                or not any(isinstance(qq, str) and qq.strip() == sender for qq in admins)):
            raise ValueError('只有已配置的 QQ OneBot 管理员可以执行此命令。')
        return account(event)

    @filter.command('设置修为')
    async def admin_set_xp(self, event: AstrMessageEvent, first: str = '', second: str = '', extra: str = ''):
        try:
            actor = self._qq_admin(event)
            amount = second or first
            target = actor
            if second:
                if not _positive_digits(first) or len(first) > 20:
                    raise ValueError('目标必须是纯数字 QQ 号。')
                target = json.dumps([event.get_platform_id(), first])
            if extra or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,2})?', amount):
                raise ValueError('用法：设置修为 <数值>（自己），或 设置修为 <QQ号> <数值>。数值非负，最多两位小数。')
            whole, _, fraction = amount.partition('.')
            new_xp = int(whole) * character.XP_SCALE + int(fraction.ljust(2, '0'))
            old_xp = await asyncio.to_thread(self.store.set_cultivation, actor, target, new_xp, time)
            text = f'已设置修为：{character.format_xp(old_xp)} → {character.format_xp(new_xp)}。境界未改变。'
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('清除秘境冷却')
    async def admin_reset_secret_cooldown(self, event: AstrMessageEvent, qq: str = '', extra: str = ''):
        try:
            actor = self._qq_admin(event)
            if extra or (qq and (not _positive_digits(qq) or len(qq) > 20)):
                raise ValueError('用法：清除秘境冷却（自己），或 清除秘境冷却 <QQ号>。')
            target = json.dumps([event.get_platform_id(), qq]) if qq else actor
            reset = await asyncio.to_thread(self.store.reset_secret_cooldown, actor, target, time)
            label = f'QQ {qq}' if qq else '你'
            text = (f'已清除{label}的秘境入场冷却，不影响正在进行的秘境。' if reset
                    else f'{label}没有尚未结束的秘境入场冷却。')
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('强制销号')
    async def admin_delete_character(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        try:
            actor = self._qq_admin(event)
            target = name.strip()
            if extra or not _positive_digits(target):
                raise ValueError('用法：强制销号 <目标 QQ 号>，仅接受纯数字 QQ 号。')
            target_account = json.dumps([event.get_platform_id(), target])
            deleted = await asyncio.to_thread(self.store.force_delete, actor, target_account, time)
            text = (f'已强制注销 QQ {target} 的修仙角色。' if deleted
                    else '该 QQ 在当前适配器实例下没有修仙角色。')
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('仙籍', alias={'面板'})
    async def character_panel(self, event: AstrMessageEvent):
        def render(key):
            with self.store._connection() as db:
                db.execute('BEGIN')
                return panel(self.store._load(db, key), dual.partner_display(self.store, db, key))

        try:
            text = await asyncio.to_thread(render, account(event))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('改姓名')
    async def rename_character(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        if extra or not name:
            yield event.plain_result('用法：改姓名 <姓名>。')
            return
        yield event.plain_result(await self._loadout_command(event, lambda p, n: character.set_identity(p, n), name))

    @filter.command('改道号')
    async def rename_dao(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        if extra or not name:
            yield event.plain_result('用法：改道号 <道号>。')
            return
        yield event.plain_result(await self._loadout_command(event, lambda p, n: character.set_identity(p, n, dao=True), name))

    @filter.command('闭关')
    async def start_retreat(self, event: AstrMessageEvent):
        try:
            key = account(event)
            def start(player, db):
                progression.begin_retreat(player, time(), sect_bonus=sect.bonus(db, key, 'retreat'))
                return progression.retreat_rate(player), progression.retreat_pill_status(player)
            rate, pill_note = await asyncio.to_thread(self.store.change_with_db, key, start, require_no_dual=time)
            text = (f'开始闭关。蒲团已暖，窗外风缓。每分钟获得 {character.format_xp(rate)} 修为，'
                    '发送「出关」结算（最多累计 24 小时）。')
            if pill_note:
                text += '\n' + pill_note
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('出关')
    async def finish_retreat(self, event: AstrMessageEvent):
        try:
            key = account(event)
            gained = await asyncio.to_thread(self.store.change_with_db, key, lambda player, db:
                progression.end_retreat(player, time(), record=self._sect_recorder(db, key)))
            text = f'闭关结束，静室石门已启。此番吐纳，修为 +{character.format_xp(gained)}。'
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    async def _loadout_command(self, event, action, argument, *, require_no_dual=False):
        try:
            return await asyncio.to_thread(self.store.change_with_db, account(event), lambda player, _: action(player, argument),
                                           require_no_dual=time if require_no_dual else None)
        except ValueError as exc:
            return str(exc)

    @filter.command('背包')
    async def inventory(self, event: AstrMessageEvent):
        try:
            text = loadout.inventory(await asyncio.to_thread(self.store.get, account(event)))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('秘籍')
    async def learned_manuals(self, event: AstrMessageEvent):
        try:
            player = await asyncio.to_thread(self.store.get, account(event))
            text = loadout.learned_manuals(player)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('装备')
    async def equip(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._loadout_command(event, loadout.equip, name))

    @filter.command('卸下')
    async def unequip(self, event: AstrMessageEvent, slot: str = ''):
        yield event.plain_result(await self._loadout_command(event, loadout.unequip, slot))

    @filter.command('合成秘籍')
    async def synthesize_manual(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._loadout_command(event, fragments.synthesize, name))

    @filter.command('研习')
    async def study(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._loadout_command(event, loadout.study, name))

    @filter.command('试炼')
    async def challenge_trial(self, event: AstrMessageEvent, name: str = ''):
        text = (await self._loadout_command(event, lambda p, n: trials.challenge(p, n, self.rng), name,
                                            require_no_dual=True) if name else trials.available_trials())
        yield event.plain_result(text)

    async def _team_command(self, event, action, *args, **kwargs):
        try:
            return await asyncio.to_thread(action, self.store, event.get_platform_id(), account(event), *args, **kwargs)
        except ValueError as exc:
            return str(exc)

    @filter.command('组队')
    async def team_status(self, event: AstrMessageEvent, first: str = ''):
        # CommandFilter 只解析 message_str，其中的 @ 是显示文本；目标只认顶层 At 组件。
        targets = []
        has_text = bot_target = False
        for part in event.get_messages():
            if isinstance(part, Plain) and part.text.strip():
                has_text = True
            elif isinstance(part, At):
                user_id = str(part.qq)
                if user_id == str(event.get_self_id()):
                    bot_target |= has_text  # 命令前用于唤醒的 @机器人不算目标。
                else:
                    targets.append(user_id)
        if not (targets or first or bot_target):
            yield event.plain_result(await self._team_command(event, team.status))
            return
        if not event.get_group_id() or event.get_platform_name() != 'aiocqhttp':
            yield event.plain_result('请在 QQ OneBot 群内发送「/组队」并使用群聊的艾特功能选择队友。')
            return
        if not targets:
            yield event.plain_result('请用群聊的艾特功能选择队友，手打 @ 文本或艾特机器人不能邀请。')
            return
        result = await self._team_command(event, team.invite_many, tuple(targets), now=time)
        if isinstance(result, team.InvitationBatch):
            yield event.chain_result([*(At(qq=qq) for qq in result.invited), Plain(text=result.message())])
        else:
            yield event.plain_result(result)

    @filter.command('建队')
    async def team_create(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.create, now=time))

    @filter.command('邀请')
    async def team_invite(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        if extra or not _positive_digits(name) or len(name) > 20 or event.get_platform_name() != 'aiocqhttp':
            yield event.plain_result('用法：在 QQ OneBot 发送「邀请 <队友QQ号>」。')
            return
        yield event.plain_result(await self._team_command(event, team.invite, name, now=time))

    @filter.command('队伍邀请')
    async def team_invites(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.invitations))

    @filter.command('入队', alias={'同意'})
    async def team_accept(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        if not name or extra:
            yield event.plain_result('用法：「/同意 <队号>」，例如「/同意 12」。')
            return
        yield event.plain_result(await self._team_command(event, team.accept, name, now=time))

    @filter.command('招募')
    async def publish_recruitment(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        text = ('用法：招募 [秘境名称或编号]。' if extra else
                await self._team_command(event, team.publish_recruitment, name, now=time))
        yield event.plain_result(text)

    @filter.command('招募板')
    async def list_recruitment(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.list_recruitment))

    @filter.command('加入招募')
    async def join_recruitment(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        text = ('用法：加入招募 <队号>，发送「招募板」查看。' if not name or extra else
                await self._team_command(event, team.join_recruitment, name, now=time))
        yield event.plain_result(text)

    @filter.command('撤销招募')
    async def cancel_recruitment(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.cancel_recruitment))

    @filter.command('组队秘境')
    async def team_enter(self, event: AstrMessageEvent, name: str = ''):
        if not name:
            yield event.plain_result('\n'.join(('【组队秘境】由队长发送「组队秘境 <名称或编号>」。',
                                                *secret.map_lines())))
            return
        yield event.plain_result(await self._team_command(event, team.start, name, time))

    @filter.command('组队选择')
    async def team_route(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._team_command(event, team.choose, name))

    @filter.command('组队探索')
    async def team_explore(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.advance, self.rng))

    @filter.command('退队')
    async def team_leave(self, event: AstrMessageEvent):
        yield event.plain_result(await self._team_command(event, team.leave))

    async def _sect_command(self, event, action, *args):
        try:
            return await asyncio.to_thread(action, self.store, account(event), *args)
        except ValueError as exc:
            return str(exc)

    @filter.command('宗门帮助')
    async def sect_help(self, event: AstrMessageEvent):
        yield event.plain_result(
            '【宗门指引】\n'
            '建宗 <名称>（100,000 灵石） · 宗门 · 宗门列表 · 入宗 <宗门ID> · 退宗 · 解散宗门\n'
            '宗门任务 · 宗门日常 [档位] [任务号] · 宗门周常（宗主接取）· 周委托排行\n'
            '宗门升级 · 分堂升级 <矿堂/器堂/丹堂/灵植堂/修炼堂>\n'
            '宗门仓库 · 宗门存入 <物品> <数量> · 宗门取出 <物品> <数量> · 仓库流水 · 扩仓'
        )

    @filter.command('宗门')
    async def show_sect(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect.status))

    @filter.command('宗门名单', alias={'宗门名册'})
    async def sect_roster(self, event: AstrMessageEvent, page: str = '', extra: str = ''):
        if extra or (page and (not _positive_digits(page) or len(page) > 4)):
            yield event.plain_result('用法：宗门名单 [页码]。')
            return
        try:
            text = await asyncio.to_thread(sect.roster, self.store, account(event), int(page or 1), now=time)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('建宗')
    async def create_sect(self, event: AstrMessageEvent, name: str = '', extra: str = ''):
        text = ('用法：建宗 <名称>，名称不能含空格。' if not name or extra
                else await self._sect_command(event, sect.create, name, time))
        yield event.plain_result(text)

    @filter.command('宗门列表')
    async def list_sects(self, event: AstrMessageEvent, first: str = '', second: str = '',
                         third: str = '', extra: str = ''):
        if first == '翻页':
            query, after, valid = '', second, bool(second and not third)
        elif second == '翻页':
            query, after, valid = first, third, bool(third)
        else:
            query, after, valid = first, '', not (second or third)
        if (extra or not valid or (after and (not _positive_digits(after) or len(after) > 19))):
            yield event.plain_result('用法：宗门列表 [名称或ID] [翻页 <ID>]。')
            return
        try:
            text = await asyncio.to_thread(sect.list_public, self.store, account(event), query, after=after or None)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('入宗')
    async def join_sect(self, event: AstrMessageEvent, sect_id: str = '', extra: str = ''):
        sect_id = sect_id.removeprefix('#')
        if extra or not _positive_digits(sect_id) or len(sect_id) > 19:
            yield event.plain_result('用法：入宗 <宗门ID>，发送「宗门列表」查看可加入的宗门。')
            return
        yield event.plain_result(await self._sect_command(event, sect.join, sect_id, time))

    @filter.command('退宗')
    async def leave_sect(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect.leave, time))

    @filter.command('解散宗门')
    async def disband_sect(self, event: AstrMessageEvent, confirm: str = '', extra: str = ''):
        if confirm != '确认' or extra:
            yield event.plain_result('解散会永久清除宗门和仓库，仅剩宗主一人时才可执行。用法：解散宗门 确认。')
            return
        yield event.plain_result(await self._sect_command(event, sect.disband, time))

    @filter.command('宗门升级')
    async def upgrade_sect(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect.upgrade))

    @filter.command('分堂升级')
    async def upgrade_sect_hall(self, event: AstrMessageEvent, hall: str = '', extra: str = ''):
        text = ('用法：分堂升级 <矿堂/器堂/丹堂/灵植堂/修炼堂>。' if not hall or extra
                else await self._sect_command(event, sect.upgrade_hall, hall))
        yield event.plain_result(text)

    @filter.command('宗门任务')
    async def show_sect_tasks(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect_tasks.status, time()))

    @filter.command('周委托排行')
    async def show_weekly_contributions(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect_tasks.ranking, time()))

    @filter.command('宗门日常')
    async def accept_sect_daily(self, event: AstrMessageEvent, tier: str = '', option: str = '', extra: str = ''):
        text = ('用法：宗门日常 [档位 1～3] [任务号 1～4]。' if extra or tier not in ('', '1', '2', '3')
                or option not in ('', '1', '2', '3', '4')
                else await self._sect_command(event, sect_tasks.accept_daily, time(), tier, option))
        yield event.plain_result(text)

    @filter.command('宗门周常')
    async def accept_sect_weekly(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect_tasks.accept_weekly, time()))

    @filter.command('宗门仓库')
    async def show_sect_warehouse(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect.warehouse))

    async def _sect_transfer(self, event, action, name, item, quantity, extra):
        if not item or extra or not _positive_digits(quantity) or len(quantity) > 2:
            return f'用法：{name} <物品> <数量>，每次 1～99 件。'
        return await self._sect_command(event, action, item, int(quantity))

    @filter.command('宗门存入')
    async def deposit_sect_item(self, event: AstrMessageEvent, item: str = '', quantity: str = '', extra: str = ''):
        yield event.plain_result(await self._sect_transfer(event, sect.deposit, '宗门存入', item, quantity, extra))

    @filter.command('宗门取出')
    async def withdraw_sect_item(self, event: AstrMessageEvent, item: str = '', quantity: str = '', extra: str = ''):
        yield event.plain_result(await self._sect_transfer(event, sect.withdraw, '宗门取出', item, quantity, extra))

    @filter.command('仓库流水')
    async def show_sect_logs(self, event: AstrMessageEvent, before: str = '', extra: str = ''):
        if extra or (before and (not _positive_digits(before) or len(before) > 18)):
            yield event.plain_result('用法：仓库流水 [记录号]。')
            return
        yield event.plain_result(await self._sect_command(event, sect.logs, int(before) if before else None))

    @filter.command('扩仓')
    async def expand_sect_warehouse(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, sect.expand))

    async def _pair_request(self, event, label, first, second='', extra='', *, status=None, action=None,
                            supports_duration=False, notify=True):
        targets, plain = set(), []
        if event.get_group_id():
            bot = str(event.get_self_id())
            for part in event.get_messages():
                if isinstance(part, Plain) and part.text.strip():
                    plain.append(part.text.strip())
                elif isinstance(part, At) and (str(part.qq) != bot or plain):
                    targets.add(str(part.qq))
        if not targets and not first and status:
            yield event.plain_result(await self._sect_command(event, status, time))
            return
        if event.get_platform_name() != 'aiocqhttp' or len(targets) > 1:
            yield event.plain_result(f'请在 QQ OneBot 发送「{label} <QQ号>」或只艾特一位玩家。')
            return
        target = next(iter(targets)) if targets else first
        if targets:
            # OneBot may append a rendered @name to message_str. The source Plain components
            # contain only the actual command and the optional duration typed by the player.
            duration_parts = ' '.join(plain).lstrip(GROUP_PREFIXES).split()[1:]
        else:
            duration_parts = [value for value in (second, extra) if value]
        valid = (not duration_parts or (supports_duration and len(duration_parts) == 1
                                        and duration_parts[0] in ('30', '60', '90', '120')))
        if not _positive_digits(target) or len(target) > 20 or not valid:
            suffix = ' [30/60/90/120 分钟]' if supports_duration else ''
            yield event.plain_result(f'用法：{label} <QQ号或真实艾特>{suffix}。')
            return
        try:
            if target == str(event.get_self_id()):
                raise ValueError('不能邀请机器人。')
            minutes = int(duration_parts[0]) if duration_parts else None
            text = await asyncio.to_thread(action, account(event), target, minutes)
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        if isinstance(text, tuple):
            text, notify = text
        if targets and notify:
            yield event.chain_result([At(qq=target), Plain(text=text)])
        else:
            yield event.plain_result(text)

    @filter.command('双修')
    async def dual_cultivation(self, event: AstrMessageEvent, first: str = '', second: str = '', extra: str = ''):
        def invite(key, target, minutes):
            quote = dual.invite_quote(self.store, key, target, time, minutes=minutes or dual.DEFAULT_DURATION_MINUTES)
            return (f'已发出双修邀请 #{quote.number}。对方可发「接受双修 {quote.number}」或「拒绝双修 {quote.number}」。\n'
                    f'{quote.text}')
        async for reply in self._pair_request(event, '双修', first, second, extra, status=dual.status,
                                              action=invite, supports_duration=True):
            yield reply

    @filter.command('合欢阁')
    async def dual_house(self, event: AstrMessageEvent, first: str = '', second: str = '', extra: str = ''):
        if not first and not any(isinstance(part, At) and str(part.qq) != str(event.get_self_id())
                                 for part in event.get_messages()):
            yield event.plain_result(f'【合欢阁】廊下风铃轻响，掌柜给二位沏了茶。\n非道侣双修每人每半小时 {dual.FEE_PER_30_MINUTES} 灵石；道侣免费。'
                                     '可选 30/60/90/120 分钟。用「合欢阁 <QQ号> [分钟]」查看报价，用「双修」发邀请。')
            return
        async for reply in self._pair_request(event, '合欢阁', first, second, extra,
                action=lambda key, target, minutes: dual.quote(self.store, key, target,
                    minutes=minutes or dual.DEFAULT_DURATION_MINUTES), supports_duration=True, notify=False):
            yield reply

    @filter.command('结为道侣')
    async def invite_partner(self, event: AstrMessageEvent, first: str = '', extra: str = ''):
        def invite(key, target, _minutes):
            identifier = dual.partner_invite(self.store, key, target, time)
            if isinstance(identifier, str):
                return identifier, False  # 天雷提示不是邀约，不艾特收件人。
            return (f'已发出道侣邀请 #{identifier}。对方可发「接受道侣 {identifier}」或「拒绝道侣 {identifier}」。')
        async for reply in self._pair_request(event, '结为道侣', first, extra=extra, action=invite):
            yield reply

    @filter.command('接受道侣')
    async def accept_partner(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            text = await self._sect_command(event, dual.partner_accept, self._invite_id(invitation, extra), time)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('拒绝道侣')
    async def decline_partner(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            await asyncio.to_thread(dual.partner_decline, self.store, account(event), self._invite_id(invitation, extra), time)
            text = '已拒绝该道侣邀请。'
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('解除道侣')
    async def release_partner(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, dual.partner_release))

    @staticmethod
    def _invite_id(value, extra):
        value = value.removeprefix('#')
        if extra or not _positive_digits(value) or len(value) > 19 or int(value) > (1 << 63) - 1:
            raise ValueError('请填写一个有效的邀请编号。')
        return int(value)

    @filter.command('接受双修')
    async def accept_dual(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            identifier = self._invite_id(invitation, extra)
            ends = await asyncio.to_thread(dual.accept, self.store, account(event), identifier, time)
            deadline = datetime.fromtimestamp(ends, _BEIJING).strftime('%m-%d %H:%M:%S')
            text = f'双修开始，将于北京时间 {deadline} 自动结算修为。'
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('拒绝双修')
    async def decline_dual(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            identifier = self._invite_id(invitation, extra)
            await asyncio.to_thread(dual.decline, self.store, account(event), identifier, time)
            text = '已拒绝该双修邀请。'
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('取消双修')
    async def cancel_dual(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            identifier = self._invite_id(invitation, extra) if invitation or extra else None
            text = await asyncio.to_thread(dual.cancel, self.store, account(event), time, id=identifier)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('切磋')
    async def spar(self, event: AstrMessageEvent, first: str = '', extra: str = ''):
        async for reply in self._pair_request(event, '切磋', first, extra=extra, status=duel.status,
                action=lambda key, target, _: duel.invite(self.store, key, target, time)):
            yield reply

    @filter.command('接受切磋')
    async def accept_spar(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            identifier = self._invite_id(invitation, extra)
            text = await self._sect_command(event, duel.accept, identifier, time, self.rng)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('拒绝切磋')
    async def decline_spar(self, event: AstrMessageEvent, invitation: str = '', extra: str = ''):
        try:
            identifier = self._invite_id(invitation, extra)
            text = await self._sect_command(event, duel.decline, identifier, time)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('战力排行', alias={'战力榜'})
    async def duel_rank(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, duel.ranked))

    @filter.command('境界修为排行', alias={'修为排行'})
    async def cultivation_rank(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, leaderboards.cultivation_rank))

    @filter.command('财富排行', alias={'财富榜'})
    async def wealth_rank(self, event: AstrMessageEvent):
        yield event.plain_result(await self._sect_command(event, leaderboards.wealth_rank))

    @filter.command('道具')
    async def item_description(self, event: AstrMessageEvent, name: str = '', category: str = '',
                               page: str = '', grade: str = '', extra: str = ''):
        try:
            if extra or (name != '列表' and (category or page or grade)):
                raise ValueError('用法：道具 [名称/编号]，或 道具 列表 <类别> [页码] [品阶]。')
            if name == '列表':
                if page and (not _positive_digits(page) or len(page) > 3):
                    raise ValueError('请填写正确页码，例如「道具 列表 药草 1 帝」。')
                text = item_guide.list_entries(category, int(page or '1'), grade)
            else:
                text = item_guide.describe(name)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('秘境')
    async def secret_map(self, event: AstrMessageEvent, name: str = ''):
        if not name:
            try:
                text = secret.status(await asyncio.to_thread(self.store.get, account(event)), int(time()))
            except ValueError as exc:
                text = str(exc)
        else:
            def enter(player, destination):
                now = int(time())
                completed = adventure.settle_due(player, now)
                try:
                    result = secret.enter(player, destination, now)
                except ValueError as exc:
                    return f'{completed}\n{exc}' if completed else str(exc)
                return f'{completed}\n{result}' if completed else result
            text = await self._loadout_command(event, enter, name, require_no_dual=True)
        yield event.plain_result(text)

    @filter.command('选择')
    async def secret_route(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._loadout_command(event, secret.choose, name))

    @filter.command('探索')
    async def secret_explore(self, event: AstrMessageEvent):
        yield event.plain_result(await self._loadout_command(event, lambda p, _: secret.advance(p, self.rng), ''))

    @filter.command('退出秘境')
    async def secret_leave(self, event: AstrMessageEvent):
        yield event.plain_result(await self._loadout_command(event, lambda p, _: secret.leave(p), ''))

    @filter.command('历练')
    async def start_adventure(self, event: AstrMessageEvent, name: str = ''):
        destination = self._dm_destination(event)

        def operate(player):
            now = int(time())
            completed = adventure.settle_due(player, now)
            if destination:
                player.adventure_dm = destination
            if name:
                try:
                    return adventure.start(player, name, now)
                except ValueError as exc:
                    return f'{completed}\n{exc}' if completed else str(exc)
            return adventure.list_routes(player, now=now)

        yield event.plain_result(await self._loadout_command(event, lambda player, _: operate(player), '',
                                                           require_no_dual=bool(name)))

    @filter.command('退出历练')
    async def cancel_adventure(self, event: AstrMessageEvent):
        def exit_or_report(player, _):
            return adventure.settle_due(player, int(time())) or adventure.cancel(player)
        yield event.plain_result(await self._loadout_command(event, exit_or_report, ''))

    @filter.command('悬赏')
    async def manage_bounty(self, event: AstrMessageEvent, name: str = ''):
        if name:
            text = await self._timed_production(event, lambda p, _: bounty.accept(p, name))
        else:
            try:
                player = await asyncio.to_thread(self.store.get, account(event))
                text = bounty.status(player)
            except ValueError as exc:
                text = str(exc)
        yield event.plain_result(text)

    @filter.command('交差')
    async def claim_bounty(self, event: AstrMessageEvent):
        yield event.plain_result(await self._timed_production(event, lambda p, _: bounty.claim(p, self.rng)))

    @filter.command('放弃悬赏')
    async def abandon_bounty(self, event: AstrMessageEvent):
        yield event.plain_result(await self._loadout_command(event, lambda player, _: bounty.abandon(player), ''))

    @staticmethod
    def _dm_destination(event):
        if event.is_private_chat():
            destination = event.unified_msg_origin
            if isinstance(destination, str) and destination.split(':', 2)[1:2] == ['FriendMessage']:
                return destination
        sender, platform_id = event.get_sender_id(), event.get_platform_id()
        if platform_id and event.get_platform_name() == 'aiocqhttp' and _positive_digits(sender):
            return f'{platform_id}:FriendMessage:{sender}'
        return None

    def _sect_recorder(self, db, key):
        return lambda kind, item, amount, at: sect_tasks.record(self.store, db, key, kind, item, amount, at)

    async def _timed_production(self, event, action, *, hall=None):
        destination = self._dm_destination(event)
        try:
            key = account(event)

            def operate(player, db):
                if destination:
                    player.production_dm = destination
                now = int(time())
                settle_for_account(self.store, db, key, player, now, self.rng)
                try:
                    if hall:
                        return action(player, now, sect_bonus=sect.bonus(db, key, hall))
                    return action(player, now)
                except ValueError as exc:
                    # A rejected new action must not discard already due production.
                    return str(exc)

            return await asyncio.to_thread(self.store.change_with_db, key, operate)
        except ValueError as exc:
            return str(exc)

    @filter.command('灵田')
    async def farm_status(self, event: AstrMessageEvent):
        yield event.plain_result(await self._timed_production(event, farming.status, hall='farm'))

    @filter.command('商店')
    async def npc_shop(self, event: AstrMessageEvent):
        try:
            key = account(event)
            player = await asyncio.to_thread(self.store.get, key)
            text = shop.list_offers(player, key, int(time()))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('购买')
    async def buy_offer(self, event: AstrMessageEvent, name: str = ''):
        if not name:
            yield event.plain_result('掌柜拱手：请先用「商店」阅览四海商会货单，再发「购买 <编号>」。')
            return
        try:
            key = account(event)
            text = await asyncio.to_thread(self.store.change, key, lambda p: shop.buy(p, key, name, int(time())))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('拍卖行')
    async def auction_house(self, event: AstrMessageEvent):
        try:
            scope = event.get_platform_id()
            if not scope:
                raise ValueError('此处未能辨明来路，暂不可查看拍卖行。')
            text = await asyncio.to_thread(auction.list_offers, self.store, scope, int(time()))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('竞拍')
    async def auction_bid(self, event: AstrMessageEvent, lot: str = '', amount: str = '', extra: str = ''):
        try:
            if extra or not lot or not _positive_digits(amount) or len(amount) > 12:
                raise ValueError('用法：竞拍 <拍品号> <灵石总价>。先发送「拍卖行」查阅拍品。')
            text = await asyncio.to_thread(auction.bid, self.store, event.get_platform_id(), account(event),
                                           lot, int(amount), time)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('种植')
    async def plant_crop(self, event: AstrMessageEvent, name: str = ''):
        action = lambda p, now, **kw: farming.plant(p, name, now, **kw)
        yield event.plain_result(await self._timed_production(event, action, hall='farm'))

    @filter.command('收获')
    async def harvest_crop(self, event: AstrMessageEvent):
        try:
            key = account(event)
            text = await asyncio.to_thread(self.store.change_with_db, key, lambda player, db:
                farming.harvest(player, time(), self.rng, record=self._sect_recorder(db, key)))
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('炼丹')
    async def start_brew(self, event: AstrMessageEvent, name: str = '', count: str = '', extra: str = ''):
        if name == '页':
            if extra or not _positive_digits(count) or len(count) > 3:
                yield event.plain_result('用法：炼丹 页 <页码>。')
                return
            action = lambda p, now, **kw: alchemy.status(p, now, page=int(count), **kw)
        elif extra or (count and (not _positive_digits(count) or len(count) > 2 or int(count) > alchemy.MAX_BATCH)):
            yield event.plain_result(f'用法：炼丹 <丹方> [炉数 1～{alchemy.MAX_BATCH}]，或 炼丹 页 <页码>。')
            return
        else:
            action = (lambda p, now, **kw: alchemy.start(p, name, now, count=int(count or 1), **kw)) if name else alchemy.status
        yield event.plain_result(await self._timed_production(event, action, hall='brew'))

    @filter.command('矿脉')
    async def mining_status(self, event: AstrMessageEvent):
        yield event.plain_result(await self._timed_production(event, mining.status, hall='mine'))

    @filter.command('挖矿')
    async def start_mining(self, event: AstrMessageEvent, name: str = ''):
        if not name:
            yield event.plain_result('用「矿脉」查看，再发「挖矿 <编号>」开始采掘。')
            return
        action = lambda p, now, **kw: mining.start(p, name, now, **kw)
        yield event.plain_result(await self._timed_production(event, action, hall='mine'))

    @filter.command('停矿')
    async def stop_mining(self, event: AstrMessageEvent):
        yield event.plain_result(await self._timed_production(event, lambda p, _: mining.stop(p)))

    @filter.command('炼器')
    async def start_forging(self, event: AstrMessageEvent, name: str = '', first: str = '', second: str = '', extra: str = ''):
        if name == '列表':
            if first in character.REALMS:
                realm, page = first, second or '1'
            else:
                realm, page = None, first or '1'
                if second:
                    extra = second
            if extra or not _positive_digits(page) or len(page) > 3:
                yield event.plain_result('用法：炼器 列表 [炼气/筑基/金丹/元婴] [页码]。')
                return
            action = lambda p, now, **kw: forging.status(p, now, realm=realm, page=int(page), **kw)
        elif first or second or extra:
            yield event.plain_result('用法：炼器 <器方>，或 炼器 列表 [境界] [页码]。')
            return
        else:
            action = (lambda p, now, **kw: forging.start(p, name, now, **kw)) if name else forging.status
        yield event.plain_result(await self._timed_production(event, action, hall='forge'))

    @filter.command('服丹')
    async def use_pill(self, event: AstrMessageEvent, name: str = ''):
        yield event.plain_result(await self._loadout_command(event, progression.use_pill, name))

    @filter.command('突破')
    async def attempt_breakthrough(self, event: AstrMessageEvent, mode: str = '', extra: str = ''):
        if extra or mode == '确认':
            yield event.plain_result('用法：发送「突破」「突破 用丹」或「突破 <丹名>」直接冲关；查看风险请发「突破信息」。')
            return
        try:
            text = await asyncio.to_thread(
                self.store.change_with_db, account(event), lambda player, _: self._attempt(player, True if mode == '用丹' else mode or False),
                require_no_auction_escrow=True, require_no_dual=time,
            )
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)

    @filter.command('突破信息')
    async def view_breakthrough(self, event: AstrMessageEvent, mode: str = '', extra: str = ''):
        if extra or mode == '确认':
            yield event.plain_result('用法：突破信息、突破信息 用丹，或 突破信息 <丹名>。')
            return
        try:
            player = await asyncio.to_thread(self.store.get, account(event))
            text = self._breakthrough_info(player, True if mode == '用丹' else mode or False)
        except ValueError as exc:
            text = str(exc)
        yield event.plain_result(text)
