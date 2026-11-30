import random

import pytest

from warrior_sim.config import GameData, armor_reduction, make_context
from warrior_sim.engine import Fight, simulate
from warrior_sim.report import breakeven_rows

DATA = GameData.load()
LEVELS = [int(k) for k in DATA.levels]


@pytest.mark.parametrize("build", list(DATA.builds))
@pytest.mark.parametrize("level", LEVELS)
def test_talent_points_match_level(build, level):
    ctx = make_context(DATA, build, level, "boss")
    assert sum(ctx.ranks.values()) == level - 9


def test_capstones_only_from_40():
    assert make_context(DATA, "arms", 36, "boss").rank("mortal_strike") == 0
    assert make_context(DATA, "arms", 46, "boss").rank("mortal_strike") == 1
    assert make_context(DATA, "fury_2h", 36, "boss").rank("bloodthirst") == 0
    assert make_context(DATA, "fury_2h", 46, "boss").rank("bloodthirst") == 1


def test_both_builds_use_same_weapon_and_gear():
    for level in LEVELS:
        a = make_context(DATA, "arms", level, "boss")
        f = make_context(DATA, "fury_2h", level, "boss")
        assert (a.weapon_min, a.weapon_max, a.weapon_speed) == (f.weapon_min, f.weapon_max, f.weapon_speed)


def test_armor_reduction_boss_63():
    assert armor_reduction(3731, 60) == pytest.approx(0.388, abs=0.001)


def test_attack_table_vs_boss_63():
    t = make_context(DATA, "fury_2h", 60, "boss").targets[0]
    assert t.level == 63
    # 8% de miss, 6% de hit no gear, 1% suprimido -> 3% de miss
    assert t.miss_white == pytest.approx(3.0)
    assert t.dodge == pytest.approx(6.5)
    assert t.glance == pytest.approx(40.0)


def test_deterministic_with_same_seed():
    ctx = make_context(DATA, "arms", 60, "mob4")
    assert simulate(ctx, 123)[0] == simulate(ctx, 123)[0]


@pytest.mark.parametrize("build", list(DATA.builds))
def test_rage_stays_in_bounds(build):
    ctx = make_context(DATA, build, 60, "mob4")
    seen = []

    class Probe(Fight):
        def act(self):
            seen.append(self.rage)
            super().act()

    for seed in range(50):
        Probe(ctx, random.Random(seed)).run()
    assert min(seen) >= -1e-9
    assert max(seen) <= DATA.mechanics["rage"]["max"] + 1e-9


def mean_dps(build, level, scenario, n=300):
    ctx = make_context(DATA, build, level, scenario)
    return sum(simulate(ctx, s)[0] for s in range(n)) / n


def test_more_targets_more_damage():
    for build in DATA.builds:
        assert mean_dps(build, 60, "mob4") > mean_dps(build, 60, "mob1")


def test_whirlwind_respects_target_cap():
    ctx = make_context(DATA, "fury_2h", 60, "mob6")
    fight = Fight(ctx, random.Random(1))
    hit = []
    original = fight.physical

    def spy(tg, raw, outcome, source, yellow):
        if source == "whirlwind":
            hit.append(tg.idx)
        return original(tg, raw, outcome, source, yellow)

    fight.physical = spy
    fight.now = 0.0
    fight.update_primary(initial=True)
    fight.rage = 100
    fight.cast_whirlwind()
    assert len(hit) == DATA.mechanics["abilities"]["whirlwind_max_targets"]


def test_unmodeled_talents_are_reported():
    rows = breakeven_rows(DATA)
    # as builds atuais não usam talentos de efeito desconhecido
    assert all(r["unknown_points"] == 0 for r in rows)
    fury60 = next(r for r in rows if r["build"] == "fury_2h" and r["level"] == 60)
    assert fury60["utility_points"] == 0  # cura (Blood Craze, Gore Drinker) agora é simulada no solo


def test_hybrid_matches_fury_before_it_has_battle_stance_tools():
    # no 36 as duas builds têm os mesmos talentos: o resultado tem de ser idêntico
    a = make_context(DATA, "fury_2h", 36, "mob4")
    b = make_context(DATA, "fury_2h_hibrida", 36, "mob4")
    assert a.ranks == b.ranks
    assert simulate(a, 5)[0] == simulate(b, 5)[0]


def test_solo_fight_ends_when_mob_dies_and_tracks_healing():
    arms = make_context(DATA, "arms", 46, "solo")
    fury = make_context(DATA, "fury_2h", 46, "solo")
    a = [simulate(arms, s)[4] for s in range(200)]
    f = [simulate(fury, s)[4] for s in range(200)]
    assert all(0 < x["ttk"] < 120 for x in a + f)
    assert sum(x["heal_gore_drinker"] for x in a) == 0          # Arms não tem Gore Drinker
    assert sum(x["heal_gore_drinker"] for x in f) > 0
    fight = Fight(arms, random.Random(3))
    fight.run()
    assert fight.targets[0].taken >= arms.targets[0].hp_pool


def test_enrage_only_procs_when_hit():
    # em grupo (sem o mob bater no warrior) o Enrage nunca ativa
    ctx = make_context(DATA, "fury_2h", 60, "boss")
    fight = Fight(ctx, random.Random(1))
    fight.run()
    assert fight.enrage_until < 0
