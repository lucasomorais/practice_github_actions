"""Comparações extras no nível 60: peso dos atributos e velocidade da arma.

Uso:  python -m warrior_sim.extras --iterations 6000
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import statistics
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import GameData, make_context
from .engine import simulate

LEVEL = "60"
SCENARIOS = ["boss", "mob4"]

# (rótulo, função que altera os dados do nível 60, quantidade do atributo)
STATS = {
    "base": None,
    "ap": ("+50 de Attack Power", lambda lv: lv["gear"].__setitem__("attack_power", lv["gear"]["attack_power"] + 50), 50),
    "crit": ("+1% de crit", lambda lv: lv["gear"].__setitem__("crit", lv["gear"]["crit"] + 1), 1),
    "hit": ("+1% de hit", lambda lv: lv["gear"].__setitem__("hit", lv["gear"]["hit"] + 1), 1),
    "wdps": ("+5 de DPS da arma", None, 5),
}


def weapon_with_dps(weapon: dict, dps: float, speed: float) -> dict:
    """Mesma proporção min/max, com o DPS e a velocidade pedidos."""
    avg = dps * speed
    ratio = weapon["max"] / weapon["min"]
    lo = 2 * avg / (1 + ratio)
    return {**weapon, "min": lo, "max": lo * ratio, "speed": speed}


def run_job(args):
    kind, key, build, scenario, iterations = args
    data = GameData.load()
    lv = data.levels[LEVEL]
    if kind == "stat" and key != "base":
        if key == "wdps":
            w = lv["weapon"]
            cur = (w["min"] + w["max"]) / 2 / w["speed"]
            lv["weapon"] = weapon_with_dps(w, cur + 5, w["speed"])
        else:
            STATS[key][1](lv)
    if kind == "speed":
        w = lv["weapon"]
        cur = (w["min"] + w["max"]) / 2 / w["speed"]
        lv["weapon"] = weapon_with_dps(w, cur, key)
    ctx = make_context(data, build, int(LEVEL), scenario)
    dps = statistics.fmean(simulate(ctx, 777_000 + i)[0] for i in range(iterations))
    return kind, key, build, scenario, dps


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--iterations", type=int, default=6000)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "results" / "extras.json")
    args = p.parse_args(argv)
    data = GameData.load()
    builds = list(data.builds)
    speeds = [2.9, 3.3, 3.6, 3.8, 4.0]
    jobs = [("stat", k, b, s, args.iterations) for k in STATS for b in builds for s in SCENARIOS]
    jobs += [("speed", sp, b, s, args.iterations) for sp in speeds for b in builds for s in SCENARIOS]
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as pool:
        rows = list(pool.map(run_job, jobs))
    res = {}
    for kind, key, build, scen, dps in rows:
        res.setdefault(kind, {}).setdefault(str(key), {}).setdefault(build, {})[scen] = dps

    weights = {}
    for b in builds:
        for s in SCENARIOS:
            base = res["stat"]["base"][b][s]
            per_ap = (res["stat"]["ap"][b][s] - base) / STATS["ap"][2]
            weights.setdefault(b, {})[s] = {
                k: {"dps_gain": res["stat"][k][b][s] - base,
                    "ap_equivalent": (res["stat"][k][b][s] - base) / per_ap if per_ap > 0 else None,
                    "label": STATS[k][0]}
                for k in ("ap", "crit", "hit", "wdps")
            }
    payload = {"iterations": args.iterations, "level": int(LEVEL), "scenarios": SCENARIOS,
               "builds": {b: data.builds[b]["nome"] for b in builds},
               "weights": weights, "speeds": speeds, "speed_dps": res["speed"]}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    print(markdown(payload))


def markdown(payload) -> str:
    out = ["## Peso dos atributos (nível 60, em Attack Power equivalente)", "",
           "| Build | Cenário | 1% crit | 1% hit | 1 DPS de arma |", "|---|---|---:|---:|---:|"]
    for b, by_s in payload["weights"].items():
        for s, w in by_s.items():
            def f(k, per=1):
                v = w[k]["ap_equivalent"]
                return f"{max(0.0, v) / per:.0f} AP" if v is not None else "—"
            out.append(f"| {payload['builds'][b]} | {s} | {f('crit')} | {f('hit')} | {f('wdps', 5)} |")
    out += ["", "## Velocidade da arma (mesmo DPS de arma, nível 60)", "",
            "| Build | Cenário | " + " | ".join(f"{sp}s" for sp in payload["speeds"]) + " |",
            "|---|---|" + "---:|" * len(payload["speeds"])]
    for b in payload["builds"]:
        for s in payload["scenarios"]:
            cells = [f"{payload['speed_dps'][str(sp)][b][s]:.0f}" for sp in payload["speeds"]]
            out.append(f"| {payload['builds'][b]} | {s} | " + " | ".join(cells) + " |")
    return "\n".join(out)


if __name__ == "__main__":
    main()
