"""品质从凡到帝统一显示；背包键及装备、秘籍 ID 不随品质改变。"""
from collections.abc import Mapping
from enum import IntEnum

from .materials import HERBS, MINERALS


class Quality(IntEnum):
    COMMON = 0
    UNCOMMON = 1
    RARE = 2
    EPIC = 3
    LEGENDARY = 4
    SACRED = 5
    IMPERIAL = 6


GEAR = '装备'
MANUAL = '秘籍'
SEED = '种子'
HERB = '药草'
FORGE_MATERIAL = '矿材'
PILL = '丹药'
MATERIAL = '材料'

QUALITY_LABELS = ('凡品', '黄品', '玄品', '地品', '天品', '圣品', '帝品')
QUALITY_NAMES = dict.fromkeys((GEAR, MANUAL, SEED, HERB, FORGE_MATERIAL, PILL, MATERIAL), QUALITY_LABELS)


# 仅给当前实装境界分档；不以定价、配方或旧品质推断、修改装备要求。
REALM_QUALITY = (Quality.COMMON, Quality.COMMON, Quality.UNCOMMON, Quality.UNCOMMON)


def realm_quality(realm: int) -> Quality:
    if not 0 <= realm < len(REALM_QUALITY):
        raise ValueError(f'未定义境界 {realm} 的品质。')
    return REALM_QUALITY[realm]


class _LoadoutQuality(Mapping[str, Quality]):
    """装备、秘籍直接用 loadout 的实装境界，延迟引用以避免循环导入。"""
    def __init__(self, attr: str):
        self._attr = attr

    def _catalog(self):
        from . import loadout
        return getattr(loadout, self._attr)

    def __getitem__(self, key: str) -> Quality:
        return realm_quality(self._catalog()[key].realm)

    def __iter__(self):
        return iter(self._catalog())

    def __len__(self) -> int:
        return len(self._catalog())


GEAR_QUALITY = _LoadoutQuality('GEAR')
LEGACY_GEAR_QUALITY = _LoadoutQuality('LEGACY_GEAR')
MANUAL_QUALITY = _LoadoutQuality('MANUALS')
LEGACY_MANUAL_QUALITY = _LoadoutQuality('LEGACY_MANUALS')
SEED_QUALITY = {'灵草种子': Quality.COMMON}
HERB_QUALITY = {
    '灵草': Quality.COMMON, '紫须草': Quality.UNCOMMON,
    '月露芝': Quality.RARE, '九叶还魂草': Quality.EPIC,
    '白露草': Quality.COMMON, '百年灵芝': Quality.UNCOMMON, '幽魂草': Quality.RARE,
    '千年灵芝': Quality.EPIC, '太古龙血草': Quality.LEGENDARY, '混沌青莲': Quality.SACRED,
}
FORGE_MATERIAL_QUALITY = {
    '赤铜矿': Quality.COMMON, '铁矿': Quality.UNCOMMON,
    '灵砂': Quality.RARE, '天陨玄晶': Quality.EPIC,
    '寒铁精': Quality.COMMON, '玄铁': Quality.UNCOMMON, '紫金沙': Quality.RARE,
    '玄冰之核': Quality.EPIC, '星辰陨铁': Quality.LEGENDARY, '混沌神石': Quality.SACRED,
}
# 图鉴明示矿材形态；不将兽骨、翎羽、灵木归为矿材。
MINERAL_TYPES = {
    '赤铜矿': '金属矿石', '铁矿': '金属矿石', '灵砂': '灵性矿砂', '天陨玄晶': '陨生矿晶',
    '寒铁精': '金属矿物精料', '玄铁': '金属矿石', '紫金沙': '金属矿砂',
    '玄冰之核': '冰晶矿核', '星辰陨铁': '陨生金属矿', '混沌神石': '灵性矿石',
}
HERB_QUALITY.update((item.name, Quality(item.grade)) for item in HERBS)
FORGE_MATERIAL_QUALITY.update((item.name, Quality(item.grade)) for item in MINERALS)
MINERAL_TYPES.update((item.name, item.pattern) for item in MINERALS)


class _PillQuality(Mapping[str, Quality]):
    """丹方引用品质枚举，查询时才回读丹方目录。"""
    @staticmethod
    def _catalog():
        from .alchemy import PILL_QUALITY
        return PILL_QUALITY

    def __getitem__(self, key: str) -> Quality:
        return self._catalog()[key]

    def __iter__(self):
        return iter(self._catalog())

    def __len__(self) -> int:
        return len(self._catalog())


PILL_QUALITY = _PillQuality()
MATERIAL_QUALITY = {'雾晶': Quality.UNCOMMON}

# 用户输入别名；存档不做名称转换，也不给旧称分配独立物品 ID。
MATERIAL_ALIASES = {'墨纹铁': '铁矿', '星纹砂': '灵砂'}
_EQUIPMENT_ALIASES = {'赤铜锻刃': '铜刀', '墨纹战甲': '铁甲', '星陨坠': '灵砂坠'}


def canonical_material_name(name: str) -> str:
    return MATERIAL_ALIASES.get(name, name)


def canonical_equipment_name(name: str) -> str:
    return _EQUIPMENT_ALIASES.get(name, name)


def quality_name(category: str, quality: Quality) -> str:
    return QUALITY_NAMES[category][Quality(quality)]
