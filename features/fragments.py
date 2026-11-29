"""实体秘籍的残篇库存、合成和首领额外掉落。"""
from random import SystemRandom

from . import loadout
from .character import Character

CATEGORY = '秘籍残篇'
PHYSICAL_MANUALS = '实体秘籍'
REQUIRED = 10
DROP_SCALE = 10_000  # Rates are in basis points; rolls are exclusive.
_RNG = SystemRandom()


def fragment_name(manual_name: str) -> str:
    return f'{manual_name}残篇'


def catalog() -> dict[str, tuple[str, loadout.Manual]]:
    """Canonical inventory names paired with physical-manual IDs and definitions."""
    return {fragment_name(manual.name): (key, manual) for key, manual in loadout.manual_catalog().items()}


def bag_lines(player: Character) -> tuple[str, ...]:
    owned = player.stacks.get(CATEGORY, {})
    return tuple(f'{name} ×{count}' for name, count in sorted(owned.items()) if count > 0)


def _add(player: Character, category: str, key: str) -> None:
    bag = player.stacks.setdefault(category, {})
    bag[key] = bag.get(key, 0) + 1


def synthesize(player: Character, name: str) -> str:
    """Consume ten matching fragments; the caller persists the character transactionally."""
    name = name.strip()
    if not name:
        raise ValueError('请输入要合成的秘籍名称，可在「背包」核对残篇。')
    entry = next(((fragment, key, manual) for fragment, (key, manual) in catalog().items()
                  if name in (fragment, key, manual.name)), None)
    if entry is None:
        raise ValueError('未找到该秘籍，请在「背包」核对残篇名称。')
    fragment, key, manual = entry
    owned = player.stacks.get(CATEGORY, {})
    count = owned.get(fragment, 0)
    if count < REQUIRED:
        raise ValueError(f'合成{manual.name}需要{REQUIRED}份同名残篇，现有{count}份。')
    if count == REQUIRED:
        del owned[fragment]
    else:
        owned[fragment] = count - REQUIRED
    _add(player, PHYSICAL_MANUALS, key)
    return f'已消耗{fragment} ×{REQUIRED}，合成实体秘籍「{manual.name}」×1。可发送「研习 {manual.name}」。'


def drop_rates(map_realm: int, map_stage: int = 0) -> tuple[int, int]:
    """Return (fragment, whole manual) rates in basis points for this map tier."""
    fragment_bp = min(600, 300 + 100 * max(0, map_realm - 1) + 25 * map_stage)
    return fragment_bp, fragment_bp // 20


def award_boss_drop(player: Character, map_realm: int, map_stage: int = 0, *, rng=None) -> str | None:
    """Roll once per surviving player using a stream separate from ordinary loot and combat."""
    rng = _RNG if rng is None else rng
    fragment_bp, manual_bp = drop_rates(map_realm, map_stage)
    roll = rng.randrange(DROP_SCALE)
    if roll >= fragment_bp + manual_bp:
        return None
    pool = tuple((fragment, key, manual) for fragment, (key, manual) in catalog().items()
                 if manual.realm <= player.realm and (manual.path is None or manual.path == player.path))
    if not pool:
        return None
    fragment, key, manual = pool[rng.randrange(len(pool))]
    if roll < manual_bp:
        _add(player, PHYSICAL_MANUALS, key)
        return f'实体秘籍「{manual.name}」×1'
    _add(player, CATEGORY, fragment)
    return f'{fragment} ×1'
