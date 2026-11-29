"""Migration-only catalog compiled from actual v3 saves, not from the NPC stock list.

The catalog never reads v3 files at runtime. Old effects are historical text;
only explicit equivalents and the bounded equipment templates below are active.
"""
from dataclasses import dataclass, replace
from types import MappingProxyType
from unicodedata import normalize

from .gear_catalog import Gear

RELIC_CATEGORY = '旧物遗存'
FRAGMENT_CATEGORY = '秘籍残篇'

# Migrated forms observed in the authorized save. Numbered volumes and signed
# fragments merge; the generic 功法残页 has no title and stays in the archive.
_FRAGMENT_MANUALS = {
    '不动明王经残篇': '不动明王经', '他化自在大法残篇': '他化自在大法',
    '北冥神功残篇': '北冥神功', '吞天魔功残篇': '吞天魔功', '御风诀残篇': '御风诀',
    '焚天诀上卷': '焚天诀', '焚天诀残篇': '焚天诀', '长春功残篇': '长春功', '道经残篇': '道经',
}
_COMPLETE_MANUALS = frozenset(('九阳神功', '北冥神功', '御风诀', '焚天诀', '道经', '龟息功'))


@dataclass(frozen=True)
class LegacyItem:
    category: str
    key: str
    name: str
    strategy: str
    old_id: str
    old_name: str
    old_type: str
    source: str
    historical: str = ''
    note: str = ''
    slot: str | None = None
    realm: int | None = None
    stage: int = 0


# Reuse only a reviewed, same-purpose modern item. Pill strength is always the
# modern recipe; the v3 percent/ceiling is deliberately not used.
_EQUIVALENTS = {
    **{name: ('材料', name) for name in ('灵草', '玄铁', '紫金沙', '玄冰之核', '混沌青莲',
                                      '千年灵芝', '百年灵芝', '寒铁精', '赤铜矿', '星辰陨铁', '混沌神石')},
    '灵草种子': ('种子', '灵草种子'),
    '筑基丹': ('丹药', '筑基丹'),
    '结丹丹': ('丹药', '凝金丹'),
    '养婴丹·中': ('丹药', '养婴丹'),
}

# Deliberately isolated from the modern GEAR pool (shops, trials, and secret
# chests). The old item only selects a bounded vanilla-quality profile: no old
# mental power, attack stacking, proc, or affix is revived. Realm/stage floors
# derive from an observed v3 requirement, not from the name or price.
# v3 index -> modern rank, slot, basic stat template. Legacy level 9 has no
# standalone equivalent; if encountered it is folded into 炼气九层.
_GEAR_RULES = {
    '3001': (0, '武器', (('物攻', 6),)),
    '3004': (5, '护甲', (('气血', 12), ('物防', 4), ('法防', 3))),
    '3009': (16, '武器', (('物攻', 17),)),
    'dagger_002': (0, '武器', (('物攻', 5),)),
    'sword_003': (10, '武器', (('物攻', 8),)),
    'sword_004': (10, '武器', (('物攻', 7), ('法攻', 3))),
    'spear_003': (10, '武器', (('物攻', 9),)),
    'brush_003': (10, '武器', (('法攻', 8),)),
    'brush_004': (10, '武器', (('法攻', 9),)),
    'talisman_004': (10, '武器', (('法攻', 9),)),
    'talisman_006': (13, '武器', (('法攻', 13),)),
    'qin_004': (10, '武器', (('法攻', 7), ('法防', 2))),
    'qin_005': (12, '武器', (('法攻', 8), ('法防', 3))),
    'qin_007': (16, '武器', (('法攻', 17), ('法防', 4))),
    'brush_006': (13, '武器', (('法攻', 13), ('法防', 2))),
    'broadsword_005': (12, '武器', (('物攻', 9), ('物防', 3))),
    'blade_007': (16, '武器', (('物攻', 18), ('法防', 3))),
    'cauldron_006': (13, '武器', (('法攻', 11), ('法防', 4))),
}


def _modern_rank(index):
    if index < 10:
        return 0, min(index, 8)
    if index < 13:
        return 1, index - 10
    if index < 16:
        return 2, index - 13
    return 3, index - 16


def _selector(value):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return normalize('NFKC', str(value)).strip().casefold()
    return ''


def _item_type(value):
    value = _selector(value)
    return {
        '法器': '装备', 'gear': '装备', 'equipment': '装备', 'weapon': '装备',
        'armor': '装备', '武器': '装备', '防具': '装备', '护甲': '装备', '饰品': '装备',
        'main_technique': '功法', 'technique': '功法', 'manual': '功法', '秘籍': '功法',
        '已研习秘籍': '功法', '实体秘籍': '功法', '秘籍残篇': '功法',
        'pill': '丹药', 'utility_pill': '丹药', 'exp_pill': '丹药',
        'material': '材料', 'herb': '材料', '药草': '材料', '矿材': '材料',
        'seed': '种子', 'storage_ring': '储物戒', 'recipe': '丹方', '已学丹方': '丹方',
    }.get(value, value)


def _make_item(old_id, name, old_type, source, historical):
    item_id = old_id or name
    key = f'legacy:noted:{item_id}'
    result = LegacyItem(RELIC_CATEGORY, key, name, 'relic', old_id, name, old_type, source, historical,
                        '暂无安全等价的现行规则，仅收藏；旧效果不生效。')
    if name in _FRAGMENT_MANUALS:
        fragment = f'{_FRAGMENT_MANUALS[name]}残篇'
        return replace(result, category=FRAGMENT_CATEGORY, key=fragment, name=fragment, strategy='fragment',
                       note='旧上中下卷和残篇统一按名归并；每 10 份能合成对应实体秘籍。')
    if name in _COMPLETE_MANUALS:
        return replace(result, category='实体秘籍', key=f'legacy:manual:{item_id}', strategy='manual',
                       note='可研习登记；旧功法的属性和被动效果不启用。')
    if name in _EQUIVALENTS and old_type != '丹方':
        category, key = _EQUIVALENTS[name]
        note = ('用途相同，沿用新版配方与效果，不继承旧数值。' if category == '丹药' else
                '同名同用途，进入新版对应分类并采用现行规则。')
        if name == '混沌青莲':
            note = '旧目录只标材料，新版细分为药草；不启用旧描述中的效果。'
        return replace(result, category=category, key=key, name=key, strategy='existing', note=note)
    if old_id in _GEAR_RULES:
        index, slot, _ = _GEAR_RULES[old_id]
        realm, stage = _modern_rank(index)
        return replace(result, category='装备', key=f'legacy:gear:{old_id}', strategy='gear',
                       slot=slot, realm=realm, stage=stage,
                       note='可穿戴版本按现行同境模板平衡；旧数值、特殊效果和随机词条不生效。')
    if old_id == 'cauldron_009':
        return replace(result, note='原需求大乘期，超过现行开放境界；仅收藏。')
    if old_type == '法器':
        return replace(result, note='缺少可信的旧装备门槛，不能按旧数值穿戴；仅收藏。')
    if old_type == '种子' and source == '灵田解锁':
        return replace(result, note='旧田中见于解锁记录，不代表背包持有；新版没有对应可种类型。')
    return result


def relic_copy(item: LegacyItem) -> LegacyItem:
    """Preserve stack totals where modern unique equipment cannot hold duplicates."""
    if item.category != '装备':
        return item
    return replace(item, category=RELIC_CATEGORY, key=f'legacy:duplicate:{item.old_id}',
                   name=f'{item.name}〔留存副本〕', strategy='relic', slot=None, realm=None, stage=0,
                   note='同名装备的额外数量作为收藏留存，不能穿戴或转为属性。')


def _learned(item):
    if item.old_type not in ('功法', '丹方'):
        return item
    return replace(item, category=RELIC_CATEGORY, key=f'legacy:learned:{item.old_id or item.name}',
                   name=f'{item.old_name}〔旧档已学〕', strategy='relic',
                   note='记录旧档已学状态；不激活现行功法或解锁丹方。')


# Generated as an item-level inventory of observed identities only. Metadata is
# restricted to item names, IDs, and gameplay facts, without any owner fields.
# Source abbreviations in the rows are expanded for the in-game guide below.
_ROWS = (
    ('1002', '一品培元丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包、商铺快照旁证', '旧品阶 凡品；增加经验 80'),
    ('1001', '一品气血丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 凡品；恢复气血 100'),
    ('1021', '七品化神增益丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 帝品；增加灵力 3000、突破加成 0.3'),
    ('', '万年灵芝王', '材料', '背包', ''),
    ('1009', '三品凝神增益丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 珍品；增加气血上限 30、增加灵力 30、增加精神力 30、突破加成 0.1'),
    ('', '不动明王经残篇', '功法', '背包', ''),
    ('2302', '不死神药', '材料', 'items.json、背包', '旧品阶 圣品'),
    ('', '九天息壤', '材料', '背包', ''),
    ('talisman_006', '九天神符', 'weapon', 'weapons.json、背包', '旧品阶 天品；旧器类 符箓；旧需求索引 13；法攻 200、物攻 40、法防 150、精神力 150'),
    ('cauldron_006', '九州天鼎', 'weapon', 'weapons.json、市场挂单、装备快照', '旧品阶 天品；旧器类 鼎；旧需求索引 13；法攻 155、物攻 130、法防 170、精神力 110；装备快照：旧需求索引 13，全零；静态与快照不同，快照的零值不视作覆盖静态'),
    ('', '九转仙草', '材料', '背包', ''),
    ('4008', '九阳神功', '功法', 'items.json、角色档', '旧品阶 珍品'),
    ('cauldron_009', '乾坤道鼎', 'weapon', 'weapons.json、背包', '旧品阶 道品；旧器类 鼎；旧需求索引 28；法攻 1240、物攻 1040、法防 1360、精神力 880'),
    ('1004', '二品回春丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包、商铺快照旁证', '旧品阶 凡品；恢复气血 250'),
    ('1006', '二品壮元丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包、商铺快照旁证', '旧品阶 凡品；增加经验 300'),
    ('1005', '二品引气丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、市场挂单、背包、商铺快照旁证', '旧品阶 凡品；增加经验 200'),
    ('1015', '五品渡劫增益丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 圣品；增加气血上限 200、增加灵力 200、增加精神力 200、增加攻击 40、增加防御 40、突破加成 0.2'),
    ('', '他化自在大法残篇', '功法', '背包', ''),
    ('2128', '党参', '材料', 'items.json、市场挂单、灵田作物、背包', '旧品阶 凡品'),
    ('', '党参种子', '种子', '灵田解锁、背包', ''),
    ('1018', '六品破境增益丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 圣品；增加气血上限 500、增加灵力 500、增加精神力 500、增加攻击 100、增加防御 100、突破加成 0.25'),
    ('pill_yangying_zhongqi', '养婴丹·中', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 圣品；旧亚类 breakthrough；旧需求索引 16；旧目标索引 17；旧成功率上限 0.98；旧突破加成 0.76'),
    ('', '凤凰真羽', '材料', '背包', ''),
    ('', '凤凰羽', '材料', '背包', ''),
    ('qin_007', '凤鸣皇琴', 'weapon', 'weapons.json、角色档', '旧品阶 皇品；旧器类 琴；旧需求索引 16；法攻 360、物攻 100、法防 240、精神力 340'),
    ('brush_006', '判官天笔', 'weapon', 'weapons.json、背包', '旧品阶 天品；旧器类 笔；旧需求索引 13；法攻 195、物攻 70、法防 135、精神力 180'),
    ('2034', '功法残页', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('pill_huashendan', '化神丹', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、市场挂单', '旧品阶 圣品；旧亚类 breakthrough；旧需求索引 18；旧目标索引 19；旧成功率上限 0.95；旧突破加成 0.77'),
    ('4007', '北冥神功', '功法', 'items.json、角色档', '旧品阶 珍品'),
    ('', '北冥神功残篇', '功法', '背包', ''),
    ('2004', '千年人参', '材料', 'items.json、灵田作物、背包', '旧品阶 珍品'),
    ('', '千年人参种子', '种子', '灵田解锁、背包', ''),
    ('', '千年灵芝', '材料', '背包', ''),
    ('', '吞天魔功残篇', '功法', '背包', ''),
    ('1012', '四品破境增益丹', '丹药', 'items.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 珍品；增加气血上限 60、增加灵力 60、增加精神力 60、增加攻击 10、增加防御 8、突破加成 0.15'),
    ('pill_guji_zhongqi', '固基丹·中', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、市场挂单、背包', '旧品阶 灵品；旧亚类 breakthrough；旧需求索引 10；旧目标索引 11；旧成功率上限 1.0；旧突破加成 0.5'),
    ('pill_guji_houqi', '固基丹·后', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、背包、商铺快照旁证', '旧品阶 灵品；旧亚类 breakthrough；旧需求索引 11；旧目标索引 12；旧成功率上限 1.0；旧突破加成 0.6'),
    ('基础储物戒', '基础储物戒', 'storage_ring', 'storage_rings.json、角色档', '旧品阶 凡品；旧需求索引 0；旧容量 20'),
    ('talisman_004', '天火灵符', 'weapon', 'weapons.json、角色档', '旧品阶 灵品；旧器类 符箓；旧需求索引 10；法攻 60、物攻 10、法防 38、精神力 38'),
    ('qin_005', '天籁地琴', 'weapon', 'weapons.json、背包', '旧品阶 地品；旧器类 琴；旧需求索引 12；法攻 95、物攻 25、法防 60、精神力 85'),
    ('', '太阳神果', '材料', '背包', ''),
    ('', '太阴神花', '材料', '背包', ''),
    ('3009', '妖精之弓', '法器', 'items.json、市场挂单、背包、装备快照、角色档', '旧品阶 圣品；旧亚类 武器；攻击 220；装备快照：旧需求索引 16，法攻 180、物攻 220、法防 35、物防 55、精神力 160'),
    ('', '寒铁精', '材料', '背包', ''),
    ('3007', '寒霜剑', '法器', 'items.json、背包、角色档', '旧品阶 圣品；旧亚类 武器；攻击 250'),
    ('3005', '弑神枪', '法器', 'items.json、背包', '旧品阶 帝品；旧亚类 武器；攻击 500'),
    ('2105', '当归', '材料', 'items.json、市场挂单、灵田作物、背包', '旧品阶 凡品'),
    ('', '当归种子', '种子', '灵田解锁、背包', ''),
    ('dagger_002', '影刃', 'weapon', 'weapons.json、背包', '旧品阶 凡品；旧器类 匕首；旧需求索引 0；法攻 12、物攻 22、物防 3、精神力 18'),
    ('4005', '御风诀', '功法', 'items.json、角色档', '旧品阶 凡品'),
    ('', '御风诀残篇', '功法', '背包', ''),
    ('3010', '戮仙剑阵', '法器', 'items.json、背包', '旧品阶 帝品；旧亚类 饰品；攻击 800、防御 200'),
    ('2013', '星辉晶砂', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('星辰储物戒', '星辰储物戒', 'storage_ring', 'storage_rings.json、角色档', '旧品阶 珍品；旧需求索引 10；旧容量 80'),
    ('2018', '星辰石', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('', '星辰陨铁', '材料', '背包', ''),
    ('2011', '月光粉尘', '材料', 'items.json、背包、商铺快照旁证', '旧品阶 圣品'),
    ('3004', '月华袍', '法器', 'items.json、背包、装备快照、角色档', '旧品阶 珍品；旧亚类 防具；防御 22、气血上限 50；装备快照：旧需求索引 5，全零；旧需求索引 5，法防 12、物防 22、精神力 15、气血上限 100；静态与快照不同，快照的零值不视作覆盖静态'),
    ('3008', '泰坦之铠', '法器', 'items.json、背包、角色档', '旧品阶 圣品；旧亚类 防具；防御 300、气血上限 200'),
    ('broadsword_005', '泰山地刀', 'weapon', 'weapons.json、角色档', '旧品阶 地品；旧器类 阔刀；旧需求索引 12；法攻 60、物攻 110、物防 70、精神力 40'),
    ('', '混沌神石', '材料', '背包', ''),
    ('2301', '混沌青莲', '材料', 'items.json、背包', '旧品阶 圣品'),
    ('pill_wendan_houqi', '温丹丹·后', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、背包', '旧品阶 珍品；旧亚类 breakthrough；旧需求索引 14；旧目标索引 15；旧成功率上限 1.0；旧突破加成 0.72'),
    ('2019', '灵兽内丹', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('2017', '灵兽毛皮', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('2035', '灵兽蛋', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('brush_003', '灵文笔', 'weapon', 'weapons.json、装备快照、商铺快照旁证', '旧品阶 灵品；旧器类 笔；旧需求索引 10；法攻 52、物攻 15、法防 30、精神力 45；装备快照：旧需求索引 10，法攻 52、物攻 15、法防 30、精神力 45'),
    ('', '灵木芯', '材料', '背包', ''),
    ('2015', '灵石碎片', '材料', 'items.json、市场挂单、背包、商铺快照旁证', '旧品阶 凡品'),
    ('2002', '灵草', '材料', 'items.json、市场挂单、灵田作物、背包、商铺快照旁证', '旧品阶 凡品'),
    ('', '灵草种子', '种子', '市场挂单、灵田解锁、背包', ''),
    ('3003', '烈阳刀', '法器', 'items.json、市场挂单、背包、角色档', '旧品阶 珍品；旧亚类 武器；攻击 25'),
    ('', '焚天诀', '功法', '背包', ''),
    ('4002', '焚天诀上卷', '功法', 'items.json、角色档', '旧品阶 圣品'),
    ('', '焚天诀残篇', '功法', '背包', ''),
    ('2010', '玄冰之核', '材料', 'items.json、背包', '旧品阶 圣品'),
    ('2016', '玄铁', '材料', 'items.json、市场挂单、背包', '旧品阶 珍品'),
    ('玄铁储物戒', '玄铁储物戒', 'storage_ring', 'storage_rings.json、角色档', '旧品阶 珍品；旧需求索引 6；旧容量 50'),
    ('3002', '玄铁甲', '法器', 'items.json、背包', '旧品阶 凡品；旧亚类 防具；防御 10'),
    ('2127', '白术', '材料', 'items.json、灵田作物、背包、商铺快照旁证', '旧品阶 凡品'),
    ('', '白术种子', '种子', '灵田解锁', ''),
    ('2114', '白芍', '材料', 'items.json、市场挂单、灵田作物', '旧品阶 凡品'),
    ('', '白芍种子', '种子', '灵田解锁', ''),
    ('', '百年灵芝', '材料', '背包', ''),
    ('spear_003', '破风灵枪', 'weapon', 'weapons.json、背包、商铺快照旁证', '旧品阶 灵品；旧器类 枪；旧需求索引 10；法攻 32、物攻 52、物防 18、精神力 28'),
    ('sword_003', '碧水灵剑', 'weapon', 'weapons.json、市场挂单、装备快照', '旧品阶 灵品；旧器类 剑；旧需求索引 10；法攻 30、物攻 40、物防 15、精神力 25；装备快照：旧需求索引 10，法攻 30、物攻 40、物防 15、精神力 25'),
    ('2033', '秘境精华', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('brush_004', '符文灵笔', 'weapon', 'weapons.json、角色档、商铺快照旁证', '旧品阶 灵品；旧器类 笔；旧需求索引 10；法攻 58、物攻 18、法防 35、精神力 50'),
    ('pill_zhujidan', '筑基丹', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、市场挂单、背包、商铺快照旁证', '旧品阶 灵品；旧亚类 breakthrough；旧需求索引 9；旧目标索引 10；旧成功率上限 1.0；旧突破加成 0.4'),
    ('2001', '精铁', '材料', 'items.json、背包、商铺快照旁证', '旧品阶 凡品'),
    ('', '紫玉参', '材料', '背包', ''),
    ('', '紫芝种子', '种子', '灵田解锁、背包', ''),
    ('2003', '紫金沙', '材料', 'items.json、市场挂单、背包', '旧品阶 珍品'),
    ('pill_jiedandan', '结丹丹', 'pill', 'pills.json、alchemy_recipes.json（仅静态丹方）、市场挂单', '旧品阶 珍品；旧亚类 breakthrough；旧需求索引 12；旧目标索引 13；旧成功率上限 1.0；旧突破加成 0.7'),
    ('2020', '血莲子', '材料', 'items.json、市场挂单、灵田作物、背包、商铺快照旁证', '旧品阶 凡品'),
    ('', '血莲子种子', '种子', '市场挂单、灵田解锁、背包', ''),
    ('2007', '赤炎石', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('sword_004', '赤焰灵剑', 'weapon', 'weapons.json、角色档', '旧品阶 灵品；旧器类 剑；旧需求索引 10；法攻 35、物攻 35、物防 12、精神力 30'),
    ('', '赤血果', '材料', '背包', ''),
    ('', '赤铜矿', '材料', '背包', ''),
    ('4009', '道经', '功法', 'items.json、背包', '旧品阶 帝品'),
    ('', '道经残篇', '功法', '市场挂单、背包', ''),
    ('2026', '金刚果', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('', '金刚果种子', '种子', '灵田解锁、背包', ''),
    ('2225', '金刚藤', '材料', 'items.json、背包', '旧品阶 珍品'),
    ('', '金刚藤种子', '种子', '灵田解锁、背包', ''),
    ('blade_007', '镇国皇刀', 'weapon', 'weapons.json、角色档', '旧品阶 皇品；旧器类 刀；旧需求索引 16；法攻 260、物攻 340、物防 160、精神力 200'),
    ('3006', '镇魂幡', '法器', 'items.json、背包', '旧品阶 圣品；旧亚类 饰品；攻击 100、防御 50'),
    ('4001', '长春功残篇', '功法', 'items.json、角色档', '旧品阶 凡品'),
    ('', '青莲子', '材料', '背包', ''),
    ('3001', '青锋剑', '法器', 'items.json、市场挂单、背包、装备快照、商铺快照旁证', '旧品阶 凡品；旧亚类 武器；攻击 8；装备快照：旧需求索引 0，攻击 8；商铺快照：法攻 4、物攻 8、物防 2、精神力 5'),
    ('qin_004', '风雷灵琴', 'weapon', 'weapons.json、角色档', '旧品阶 灵品；旧器类 琴；旧需求索引 10；法攻 50、物攻 12、法防 28、精神力 45'),
    ('2217', '麒麟草', '材料', 'items.json、背包、商铺快照旁证', '旧品阶 珍品'),
    ('2104', '黄精', '材料', 'items.json、市场挂单、灵田作物、背包', '旧品阶 凡品'),
    ('', '黄精种子', '种子', '灵田解锁、背包', ''),
    ('2129', '黄芪', '材料', 'items.json、灵田作物、背包', '旧品阶 凡品'),
    ('', '黄芪种子', '种子', '灵田解锁', ''),
    ('', '龙血果', '材料', '背包', ''),
    ('2012', '龙骨髓', '材料', 'items.json、背包', '旧品阶 圣品'),
    ('4006', '龟息功', '功法', 'items.json、背包、装备快照', '旧品阶 凡品；装备快照：旧需求索引 0，全零'),
)

_OLD_SEED_IDS = {'2002': '灵草种子', '2004': '千年人参种子', '2020': '血莲子种子', '2022': '紫芝种子', '2026': '金刚果种子', '2104': '黄精种子', '2105': '当归种子', '2114': '白芍种子', '2127': '白术种子', '2128': '党参种子', '2129': '黄芪种子', '2225': '金刚藤种子', '5001': '灵草种子'}
_OBSERVED_LEARNED = ('九阳神功', '北冥神功', '御风诀', '焚天诀上卷', '长春功残篇', '龟息功')
# These five are the only equipment identities with multiple copies per owner
# in the current inventory, equipped snapshots, and still-escrowed goods.
_OBSERVED_DUPLICATES = frozenset(('cauldron_006', '3009', '3004', 'sword_003', '3001'))

LEGACY_ITEMS = tuple(_make_item(*row) for row in _ROWS)
LEGACY_ITEM_BY_ID = MappingProxyType({_selector(item.old_id): item for item in LEGACY_ITEMS if item.old_id})
LEGACY_ITEM_BY_NAME = MappingProxyType({_selector(item.old_name): item for item in LEGACY_ITEMS})
# Static definitions are ID evidence for the three corresponding complete
# manuals. They are not claims that a complete copy was in the v3 inventory.
_MANUAL_IDS_FROM_FRAGMENTS = {'他化自在大法': '4003', '不动明王经': '4004', '吞天魔功': '4010'}
LEGACY_MANUAL_NAMES = MappingProxyType({
    **{item.key: item.name for item in LEGACY_ITEMS if item.strategy == 'manual'},
    **{f'legacy:manual:{_MANUAL_IDS_FROM_FRAGMENTS.get(name, name)}': name
       for name in sorted(set(_FRAGMENT_MANUALS.values()) - _COMPLETE_MANUALS)},
})
_MANUAL_NAMES = frozenset(LEGACY_MANUAL_NAMES.values())
_VOLUME_SUFFIXES = ('上卷', '中卷', '下卷', '上篇', '中篇', '下篇', '残篇')
LEGACY_GEAR_ITEMS = MappingProxyType({item.key: item for item in LEGACY_ITEMS if item.strategy == 'gear'})
LEGACY_GEAR = MappingProxyType({key: Gear(item.name, item.slot, item.realm, _GEAR_RULES[item.old_id][2])
                               for key, item in LEGACY_GEAR_ITEMS.items()})
LEGACY_RELICS = MappingProxyType({item.key: item for item in (
    *(item for item in LEGACY_ITEMS if item.strategy == 'relic'),
    *(relic_copy(item) for item in LEGACY_GEAR_ITEMS.values() if item.old_id in _OBSERVED_DUPLICATES),
    *(_learned(LEGACY_ITEM_BY_NAME[name]) for name in _OBSERVED_LEARNED),
)})


def register_legacy_catalog() -> tuple[LegacyItem, ...]:
    """Return the immutable catalog; no caller-order dependency or registration side effects."""
    return LEGACY_ITEMS


def resolve_legacy_item(old_id=None, name=None, old_type=None, *, learned=False) -> LegacyItem | None:
    """Resolve v3 identity, never falling through to a guessed modern name.

    A known ID wins over the label, but an explicitly incompatible type is
    rejected. A herb ID is a different identity from the corresponding seed
    ID in the field namespace; pass `种子` or use `resolve_legacy_seed` there.
    """
    item_id = _selector(old_id)
    kind = _item_type(old_type)
    if kind == '种子' and item_id in _OLD_SEED_IDS:
        return LEGACY_ITEM_BY_NAME[_OLD_SEED_IDS[item_id]]
    item = LEGACY_ITEM_BY_ID.get(item_id)
    if item is None:
        selector = _selector(name) or item_id
        item = LEGACY_ITEM_BY_NAME.get(selector)
        if item is None:
            # Unknown IDs may identify another volume of a reviewed old title.
            for suffix in _VOLUME_SUFFIXES:
                if selector.endswith(suffix) and (title := selector.removesuffix(suffix)) in _MANUAL_NAMES:
                    fragment = f'{title}残篇'
                    item = LegacyItem(FRAGMENT_CATEGORY, fragment, fragment, 'fragment', '', selector, '功法',
                                      '旧卷册名称归并', note='每 10 份能合成对应实体秘籍。')
                    break
    if item is None or (kind and _item_type(item.old_type) != kind):
        return None
    return _learned(item) if learned else item


def resolve_legacy_seed(herb_id=None, herb_name=None) -> LegacyItem | None:
    """Resolve a field seed alias; unlocking one does not imply inventory quantity."""
    name = _selector(herb_name)
    if name and not name.endswith('种子'):
        name += '种子'
    return resolve_legacy_item(herb_id, name, '种子')


def relic_name(key: str) -> str:
    """Known relics display their real item names; importer fallbacks may use a literal label."""
    entry = LEGACY_RELICS.get(key)
    if entry is not None:
        return entry.name
    prefix, _, old_id = key.rpartition(':')
    if prefix in ('legacy:duplicate', 'legacy:learned'):
        entry = resolve_legacy_item(old_id, learned=prefix.endswith('learned'))
        if entry is not None:
            return (relic_copy(entry) if prefix.endswith('duplicate') else entry).name
    return key
