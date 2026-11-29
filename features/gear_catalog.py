"""装备、稳定货号与新器方数据；不依赖角色、市场或器炉。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Gear:
    name: str
    slot: str
    realm: int
    bonus: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class CraftGear:
    shop_code: str
    key: str
    gear: Gear
    seconds: int
    ingredients: tuple[tuple[str, int], ...]

    @property
    def recipe_number(self) -> int:
        # 1101 → 4；即使调整目录展示顺序，货号和器方号仍随装备固定。
        return int(self.shop_code) - 1097


_LEGACY_GEAR = {
    'iron_sword': Gear('粗铁剑', '武器', 0, (('物攻', 5),)),
    'wood_staff': Gear('青木杖', '武器', 0, (('法攻', 6), ('灵力', 5))),
    'cloth': Gear('布衣', '护甲', 0, (('物防', 5), ('法防', 5))),
    'swift_boots': Gear('踏风靴', '饰品', 0, (('速度', 2),)),
    'jade_armor': Gear('护心玉甲', '护甲', 1, (('气血', 24), ('物防', 8), ('法防', 7))),
    'forge_tempered': Gear('铜刀', '武器', 0, (('物攻', 8),)),
    'forge_inkplate': Gear('铁甲', '护甲', 1, (('气血', 30), ('物防', 10), ('法防', 8))),
    'forge_starward': Gear('灵砂坠', '饰品', 2, (('灵力', 16), ('法攻', 6), ('速度', 3))),
}

# 每境三种同阶新矿。主材放首位，沿用器炉的余材返还。
_MINERALS = (
    ('灰鳞铜', '琉屑锡', '灶心铁'),
    ('回箫银', '旗焰铅', '照关锑'),
    ('锁雷髓', '走弦晶', '龙齿玉'),
    ('断潮垒石', '悬瀑金', '雷埙晶心'),
)
_RECIPE_AMOUNTS = ((4, 2), (3, 2), (2, 1), (1, 1))
_BASE_SECONDS = (6000, 10800, 18000, 25200)
_SLOT_SECONDS = {'武器': 600, '护甲': 1200, '饰品': 0}


def _batch(realm, slot, rows):
    for code, key, name, primary, secondary, bonus in rows:
        ingredients = tuple((_MINERALS[realm][ore], amount) for ore, amount in
                            zip((primary, secondary), _RECIPE_AMOUNTS[realm], strict=True))
        yield CraftGear(code, key, Gear(name, slot, realm, bonus),
                        _BASE_SECONDS[realm] + _SLOT_SECONDS[slot], ingredients)


# 同境同部位不争全面上位：偏锋、续航、物法专守、走位与会心各有所长。
# 行格式：固定货号、存档 ID、显示名、主矿索引、副矿索引、增益。
NEW_CRAFT_GEAR = (
    *_batch(0, '武器', (
        ('1101', 'ashscale_spear', '灰鳞短枪', 0, 2, (('物攻', 7), ('气血', 5))),
        ('1102', 'hearth_axe', '灶铁手斧', 2, 0, (('物攻', 6), ('暴击伤害', 8))),
        ('1103', 'tin_crescent_bow', '锡月短弓', 1, 2, (('物攻', 5), ('暴击率', 4))),
        ('1104', 'glint_wand', '琉锡法杖', 1, 0, (('法攻', 7),)),
        ('1105', 'bronze_script_fan', '铜纹折扇', 0, 1, (('法攻', 4), ('灵力', 12))),
        ('1106', 'hearth_iron_chime', '炉铁法铃', 2, 1, (('法攻', 5), ('法防', 3))),
    )),
    *_batch(0, '护甲', (
        ('1107', 'ashscale_jacket', '灰鳞皮甲', 0, 2, (('物防', 7), ('法防', 2))),
        ('1108', 'tin_thread_robe', '锡丝法袍', 1, 2, (('物防', 2), ('法防', 7))),
        ('1109', 'hearth_lamellar', '灶铁札甲', 2, 0, (('气血', 18), ('物防', 3))),
        ('1110', 'bronze_rivet_coat', '铜钉短褂', 0, 1, (('气血', 10), ('物防', 4), ('法防', 4))),
        ('1111', 'tin_cloud_vest', '锡云背心', 1, 0, (('灵力', 9), ('物防', 3), ('法防', 5))),
        ('1112', 'hearth_bracers', '炉铁护腕', 2, 1, (('物攻', 2), ('物防', 4), ('法防', 3))),
    )),
    *_batch(0, '饰品', (
        ('1113', 'ashscale_thumb_ring', '灰铜扳指', 0, 2, (('物攻', 3),)),
        ('1114', 'glint_earrings', '琉锡耳坠', 1, 2, (('法攻', 2), ('灵力', 4))),
        ('1115', 'hearth_buckle', '灶铁带扣', 2, 1, (('气血', 13), ('物防', 2))),
        ('1116', 'bronze_wire_shoes', '铜丝行履', 0, 1, (('气血', 7), ('速度', 1))),
        ('1117', 'tin_brooch', '锡叶胸针', 1, 0, (('法防', 3), ('暴击率', 2))),
        ('1118', 'hearth_hairpin', '炉纹铁簪', 2, 0, (('暴击率', 3), ('暴击伤害', 5))),
    )),
    *_batch(1, '武器', (
        ('1119', 'echo_silver_saber', '回箫银刀', 0, 1, (('物攻', 11),)),
        ('1120', 'banner_lead_mace', '旗焰骨朵', 1, 2, (('物攻', 9), ('物防', 4))),
        ('1121', 'pass_halberd', '照关长戟', 2, 1, (('物攻', 8), ('暴击率', 5))),
        ('1122', 'echo_silver_flute', '回箫银笛', 0, 2, (('法攻', 8), ('灵力', 13))),
        ('1123', 'banner_pestle', '旗焰法杵', 1, 0, (('法攻', 11),)),
        ('1124', 'pass_script_brush', '照关法笔', 2, 0, (('法攻', 9), ('暴击伤害', 10))),
    )),
    *_batch(1, '护甲', (
        ('1125', 'echo_silver_mail', '回音银锁甲', 0, 2, (('气血', 12), ('物防', 12), ('法防', 5))),
        ('1126', 'banner_scale_armor', '旗火鳞甲', 1, 0, (('气血', 20), ('物防', 6), ('法防', 12))),
        ('1127', 'pass_gate_shield', '照关方盾', 2, 1, (('气血', 34), ('物防', 7), ('法防', 5))),
        ('1128', 'echo_silver_cape', '银箫披风', 0, 1, (('气血', 22), ('灵力', 14), ('物防', 5), ('法防', 7))),
        ('1129', 'banner_wristguards', '旗焰臂铠', 1, 2, (('物攻', 3), ('物防', 9), ('法防', 6))),
        ('1130', 'pass_silk_robe', '照关丝袍', 2, 0, (('法攻', 3), ('物防', 6), ('法防', 9))),
    )),
    *_batch(1, '饰品', (
        ('1131', 'echo_silver_torc', '回箫银项圈', 0, 2, (('灵力', 10), ('法攻', 3))),
        ('1132', 'banner_wrist_ring', '赤旗手镯', 1, 0, (('物攻', 4), ('暴击伤害', 7))),
        ('1133', 'pass_guard_token', '照关护符', 2, 1, (('气血', 15), ('物防', 3), ('法防', 2))),
        ('1134', 'echo_silver_travel_boots', '银纹短靴', 0, 1, (('法防', 3), ('速度', 1))),
        ('1135', 'banner_earrings', '旗焰耳扣', 1, 2, (('法攻', 2), ('暴击率', 5))),
        ('1136', 'pass_waist_hook', '照关带钩', 2, 0, (('物防', 3), ('暴击率', 3), ('暴击伤害', 8))),
    )),
    *_batch(2, '武器', (
        ('1137', 'thunder_guandao', '锁雷偃月刀', 0, 2, (('物攻', 16),)),
        ('1138', 'singing_crystal_crossbow', '走弦臂弩', 1, 0, (('物攻', 12), ('暴击率', 6))),
        ('1139', 'dragon_jade_hammer', '龙齿短锤', 2, 1, (('气血', 17), ('物攻', 13))),
        ('1140', 'thunder_chime', '锁雷法磬', 0, 1, (('法攻', 16),)),
        ('1141', 'singing_crystal_pipa', '弦晶琵琶', 1, 2, (('灵力', 19), ('法攻', 11))),
        ('1142', 'dragon_jade_ruling_rod', '龙齿玉尺', 2, 0, (('法攻', 13), ('法防', 5))),
    )),
    *_batch(2, '护甲', (
        ('1143', 'thunder_lamellar', '雷髓连身甲', 0, 2, (('气血', 25), ('物防', 17), ('法防', 8))),
        ('1144', 'singing_crystal_robe', '弦晶法衣', 1, 0, (('气血', 22), ('物防', 8), ('法防', 17))),
        ('1145', 'dragon_jade_shield', '龙齿玉圆盾', 2, 1, (('气血', 46), ('物防', 11), ('法防', 9))),
        ('1146', 'thunder_cuirass', '锁雷胸甲', 0, 1, (('气血', 30), ('物防', 13), ('法防', 13))),
        ('1147', 'singing_crystal_cape', '走弦斗篷', 1, 2, (('灵力', 18), ('法攻', 4), ('物防', 8), ('法防', 12))),
        ('1148', 'dragon_jade_vambraces', '龙齿玉臂甲', 2, 0, (('物攻', 4), ('物防', 13), ('法防', 8))),
    )),
    *_batch(2, '饰品', (
        ('1149', 'thunder_agate_ring', '雷髓指环', 0, 2, (('物攻', 6), ('暴击率', 3))),
        ('1150', 'singing_crystal_necklet', '弦晶颈链', 1, 2, (('灵力', 13), ('法攻', 7))),
        ('1151', 'dragon_jade_belt', '龙齿玉带', 2, 1, (('气血', 24), ('物防', 5))),
        ('1152', 'thundercloth_boots', '雷纹快靴', 0, 1, (('物防', 3), ('速度', 2))),
        ('1153', 'singing_crystal_brooch', '走弦领针', 1, 0, (('法防', 5), ('暴击率', 5))),
        ('1154', 'dragon_jade_hairpin', '龙齿玉簪', 2, 0, (('暴击率', 5), ('暴击伤害', 12))),
    )),
    *_batch(3, '武器', (
        ('1155', 'tidebreak_broadsword', '断潮重剑', 0, 1, (('物攻', 23),)),
        ('1156', 'cascade_gold_lance', '悬瀑挑枪', 1, 2, (('物攻', 18), ('暴击率', 7))),
        ('1157', 'thunder_core_flail', '雷埙连枷', 2, 0, (('物攻', 19), ('物防', 7))),
        ('1158', 'tidebreak_seal', '断潮方印', 0, 2, (('法攻', 20), ('法防', 6))),
        ('1159', 'cascade_gold_mirror', '悬瀑金镜', 1, 0, (('灵力', 27), ('法攻', 17))),
        ('1160', 'thunder_core_staff', '雷埙晶杖', 2, 1, (('法攻', 23),)),
    )),
    *_batch(3, '护甲', (
        ('1161', 'tidebreak_plate', '断潮重铠', 0, 2, (('气血', 34), ('物防', 23), ('法防', 12))),
        ('1162', 'cascade_gold_cloak', '悬瀑金缕衣', 1, 0, (('气血', 30), ('物防', 12), ('法防', 23))),
        ('1163', 'thunder_core_shield', '雷埙塔盾', 2, 0, (('气血', 64), ('物防', 15), ('法防', 13))),
        ('1164', 'tidebreak_armor', '叠潮片甲', 0, 1, (('气血', 40), ('物防', 18), ('法防', 18))),
        ('1165', 'cascade_gold_gloves', '悬瀑金护手', 1, 2, (('物攻', 6), ('物防', 18), ('法防', 11))),
        ('1166', 'thunder_core_robe', '雷埙法袍', 2, 1, (('灵力', 20), ('法攻', 5), ('物防', 10), ('法防', 17))),
    )),
    *_batch(3, '饰品', (
        ('1167', 'tidebreak_arm_ring', '断潮臂环', 0, 1, (('物攻', 8), ('暴击伤害', 10))),
        ('1168', 'cascade_gold_chain', '悬瀑金项链', 1, 2, (('灵力', 20), ('法攻', 9))),
        ('1169', 'thunder_core_buckle', '雷埙晶带扣', 2, 0, (('气血', 33), ('物防', 6), ('法防', 4))),
        ('1170', 'tidebreak_treads', '踏潮履', 0, 2, (('气血', 18), ('速度', 2))),
        ('1171', 'cascade_gold_crown', '悬瀑金冠', 1, 0, (('法防', 7), ('暴击率', 5))),
        ('1172', 'thunder_core_stud', '雷埙晶耳钉', 2, 1, (('暴击率', 7), ('暴击伤害', 14))),
    )),
)

NEW_SHOP_CODES = {entry.shop_code: entry.key for entry in NEW_CRAFT_GEAR}
GEAR = _LEGACY_GEAR | {entry.key: entry.gear for entry in NEW_CRAFT_GEAR}
