"""Carrega os arquivos TOML de data/ e monta o contexto de cada build/nível/cenário."""
from __future__ import annotations

import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


def load(name: str, data_dir: Path = DATA_DIR) -> dict:
    return tomllib.loads((data_dir / f"{name}.toml").read_text(encoding="utf-8"))


@dataclass
class GameData:
    mechanics: dict
    levels: dict
    talents: dict
    builds: dict
    scenarios: dict
    apl: dict

    @classmethod
    def load(cls, data_dir: Path = DATA_DIR) -> "GameData":
        return cls(
            mechanics=load("mechanics", data_dir),
            levels=load("levels", data_dir),
            talents=load("talents", data_dir),
            builds=load("builds", data_dir),
            scenarios=load("scenarios", data_dir),
            apl=load("apl", data_dir),
        )


def talent_ranks(build: dict, talents: dict, points: int) -> dict[str, int]:
    """Pega os primeiros `points` pontos da ordem da build."""
    picks: list[str] = []
    for entry in build["order"]:
        name, _, count = entry.partition(":")
        if name not in talents:
            raise ValueError(f"talento desconhecido na build: {name}")
        picks.extend([name] * int(count or 1))
    if len(picks) < points:
        raise ValueError(f"build '{build['nome']}' só tem {len(picks)} pontos, precisa de {points}")
    ranks = Counter(picks[:points])
    for name, rank in ranks.items():
        if rank > talents[name]["max"]:
            raise ValueError(f"{name} com {rank} pontos (máximo {talents[name]['max']})")
    return dict(ranks)


def tree_split(ranks: dict[str, int], talents: dict) -> str:
    split = {"arms": 0, "fury": 0, "protection": 0}
    for name, rank in ranks.items():
        split[talents[name]["tree"]] += rank
    return f"{split['arms']}/{split['fury']}/{split['protection']}"


def armor_reduction(armor: float, attacker_level: int) -> float:
    if attacker_level < 60:
        k = 400 + 85 * attacker_level
    else:
        k = 467.5 * attacker_level - 22167.5
    return armor / (armor + k)


@dataclass
class TargetSpec:
    spawn: float
    death: float
    jitter: float
    level: int
    armor: float
    # tabela de ataque já calculada contra este alvo
    miss_white: float
    miss_yellow: float
    dodge: float
    glance: float
    glance_lo: float
    glance_hi: float
    crit_supp: float
    dr: float
    hp_pool: float | None = None   # vida do mob (cenário solo); None = morre por tempo
    parry: float = 0.0             # golpes de frente podem ser aparados (solo)


@dataclass
class Context:
    """Tudo o que a simulação precisa, já pré-calculado."""
    build_key: str
    build_name: str
    level: int
    scenario_key: str
    scenario_name: str
    ranks: dict[str, int]
    split: str
    home_stance: str
    long_cooldowns: bool
    targets: list[TargetSpec]
    solo: dict | None
    apl: dict
    mech: dict
    lvl: dict
    talents: dict

    # atributos derivados
    attack_power: float = 0.0
    base_crit: float = 0.0
    weapon_min: float = 0.0
    weapon_max: float = 0.0
    weapon_speed: float = 0.0
    norm_speed: float = 3.3
    damage_mult: float = 1.0
    yellow_crit_mult: float = 2.0
    rage_per_swing: float = 0.0
    rotation: str = "arms"
    extra: dict = field(default_factory=dict)

    def rank(self, name: str) -> int:
        return self.ranks.get(name, 0)

    def tal(self, name: str, key: str):
        return self.talents[name][key]


def make_context(data: GameData, build_key: str, level: int, scenario_key: str) -> Context:
    mech = data.mechanics
    lvl = data.levels[str(level)]
    build = data.builds[build_key]
    scen = data.scenarios[scenario_key]
    ranks = talent_ranks(build, data.talents, lvl["talent_points"])
    at = mech["attack_table"]

    targets: list[TargetSpec] = []
    for t in scen["targets"]:
        boss60 = t.get("boss", False) and level >= 60
        mob_level = level + (3 if boss60 else t["level_offset"])
        if boss60:
            armor = mech["armor"]["boss63_armor"]
        else:
            armor = mech["armor"]["linear"] * mob_level + mech["armor"]["quadratic"] * mob_level**2
        level_diff = mob_level - level
        d = 5 * level_diff  # defesa do mob - skill de arma do jogador
        if d <= 10:
            miss = at["base_miss"] + 0.1 * d
        else:
            miss = at["base_miss"] + 1.0 + 0.4 * (d - 10)
        hit_supp = 1.0 if d > 10 else 0.0
        hit = lvl["gear"]["hit"]
        miss = max(0.0, miss - max(0.0, hit - hit_supp))
        dodge = max(0.0, at["base_dodge"] + 0.1 * d)
        glance = at["glancing_base"] + at["glancing_per_level"] * level_diff if level_diff >= 0 else 0.0
        glance_lo = max(0.01, min(0.91, 1.3 - 0.05 * d))
        glance_hi = max(0.2, min(0.99, 1.2 - 0.03 * d))
        crit_supp = at["crit_suppression_per_skill"] * max(0, d)
        if level_diff >= 3:
            crit_supp += at["crit_suppression_boss_aura"]
        hp_pool = float(lvl["solo"]["mob_hp"]) if t.get("hp_pool") else None
        targets.append(TargetSpec(
            spawn=float(t["spawn"]), death=float(t["death"]), jitter=float(t.get("jitter", 0)),
            level=mob_level, armor=armor,
            miss_white=miss, miss_yellow=miss, dodge=dodge, glance=glance,
            glance_lo=glance_lo, glance_hi=glance_hi, crit_supp=crit_supp,
            dr=armor_reduction(armor, level),
            hp_pool=hp_pool, parry=mech["solo"]["mob_parry"] if scen.get("solo") else 0.0,
        ))

    ctx = Context(
        build_key=build_key, build_name=build["nome"], level=level,
        scenario_key=scenario_key, scenario_name=scen["nome"],
        ranks=ranks, split=tree_split(ranks, data.talents),
        home_stance=build["home_stance"], long_cooldowns=scen.get("long_cooldowns", False),
        targets=targets, solo=lvl["solo"] if scen.get("solo") else None,
        apl=data.apl[build_key], mech=mech, lvl=lvl, talents=data.talents,
    )

    gear = lvl["gear"]
    weapon = lvl["weapon"]
    bs = lvl["battle_shout"] * (1 + ctx.rank("improved_battle_shout") * data.talents["improved_battle_shout"]["bonus"])
    ctx.attack_power = 3 * level - 20 + 2 * gear["strength"] + gear["attack_power"] + bs
    crit = gear["crit"] + ctx.rank("cruelty") * data.talents["cruelty"]["crit"]
    if weapon["type"] in ("axe", "polearm"):
        crit += ctx.rank("weaponmaster") * data.talents["weaponmaster"]["axe_crit"]
    ctx.base_crit = crit
    ctx.weapon_min, ctx.weapon_max, ctx.weapon_speed = weapon["min"], weapon["max"], weapon["speed"]
    ctx.norm_speed = mech["normalization"]["two_hand_speed"]
    ctx.damage_mult = 1 + ctx.rank("two_handed_weapon_specialization") * data.talents["two_handed_weapon_specialization"]["damage"]
    ctx.yellow_crit_mult = at["crit_damage"] + ctx.rank("impale") * data.talents["impale"]["ability_crit_damage"]
    ctx.rage_per_swing = mech["rage"]["per_weapon_second_2h"] * weapon["speed"]
    ctx.rotation = build.get("rotation", build_key)
    if ctx.rotation == "auto" and not (ctx.rank("sweeping_strikes") or ctx.rank("bloodthrill")):
        # antes de ter as ferramentas de Battle Stance, a híbrida joga igual à build base
        ctx.rotation = "fury"
        ctx.apl = data.apl[build.get("fallback_apl", build_key)]
    return ctx
