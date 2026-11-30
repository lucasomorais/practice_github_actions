"""Análise de sensibilidade: a conclusão Arms x Fury muda se uma suposição estiver errada?

Cada variante troca UM valor incerto (beta conflitante ou assumido) e roda as duas builds.
Uso:  python -m warrior_sim.sensitivity --levels 46 60 --iterations 3000
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import GameData, make_context
from .engine import simulate

# (rótulo, [(arquivo, seção, chave, valor), ...])
VARIANTS = [
    ("Base (valores do relatório)", []),
    ("Rage normalizada menor (3.5/s)", [("mechanics", "rage", "per_weapon_second_2h", 3.5)]),
    ("Rage normalizada maior (5.5/s)", [("mechanics", "rage", "per_weapon_second_2h", 5.5)]),
    ("Crit branco dá +100% de rage", [("mechanics", "rage", "white_crit_multiplier", 2.0)]),
    ("Whirlwind até 8 alvos", [("mechanics", "abilities", "whirlwind_max_targets", 8)]),
    ("Bloodthrill 10% no total (não 20%)", [("talents", "bloodthrill", "overpower_proc_chance", 0.05)]),
    ("Spearing Strike 40% (não 75%)", [("talents", "spearing_strike", "weapon_fraction", 0.40)]),
    ("2H Spec 1%/rank (não 2%)", [("talents", "two_handed_weapon_specialization", "damage", 0.01)]),
    ("Sweeping não copia Execute", [("talents", "sweeping_strikes", "copies_execute", False)]),
    ("Improved Slam -0.1s/rank (não -0.25s)", [("talents", "improved_slam", "cast_reduction", 0.10)]),
]


def run_one(args):
    label, changes, build, level, scenario, iterations = args
    data = GameData.load()
    for file, section, key, value in changes:
        getattr(data, file)[section][key] = value
    ctx = make_context(data, build, level, scenario)
    dps = statistics.fmean(simulate(ctx, 99_000 + i)[0] for i in range(iterations))
    return label, build, level, scenario, dps


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--levels", nargs="+", type=int, default=[46, 60])
    p.add_argument("--scenarios", nargs="+", default=["boss", "mob2", "mob4"])
    p.add_argument("--iterations", type=int, default=3000)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "results" / "sensibilidade.json")
    args = p.parse_args(argv)
    data = GameData.load()
    jobs = [(label, changes, b, lv, s, args.iterations)
            for label, changes in VARIANTS for lv in args.levels for s in args.scenarios for b in data.builds]
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as pool:
        rows = list(pool.map(run_one, jobs))
    table = {}
    for label, build, level, scenario, dps in rows:
        table.setdefault(label, {}).setdefault(f"{level}:{scenario}", {})[build] = dps
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"iterations": args.iterations, "levels": args.levels, "scenarios": args.scenarios,
               "scenario_names": {s: data.scenarios[s]["nome"] for s in args.scenarios}, "table": table}
    args.out.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    print(markdown(payload))


def markdown(payload) -> str:
    cols = [f"{lv}:{s}" for lv in payload["levels"] for s in payload["scenarios"]]
    names = payload["scenario_names"]
    head = "| Suposição | " + " | ".join(f"{c.split(':')[0]} {names[c.split(':')[1]].split(' (')[0]}" for c in cols) + " |"
    lines = ["Arms vs Fury (% de DPS a mais para Arms; negativo = Fury na frente)", "", head,
             "|---|" + "---:|" * len(cols)]
    for label, cells in payload["table"].items():
        vals = []
        for c in cols:
            a, f = cells[c]["arms"], cells[c]["fury_2h"]
            vals.append(f"{100 * (a / f - 1):+.1f}%")
        lines.append(f"| {label} | " + " | ".join(vals) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
