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
    ("Flurry 5/10/15% (não 10/20/30%)", [("talents", "flurry", "haste_by_rank", [0.05, 0.10, 0.15])]),
    ("Unbridled Wrath com 2 de rage (bônus 2M antigo)", [("talents", "unbridled_wrath", "rage", 2)]),
    ("Bloodthirst 35% do AP (valor antigo)", [("talents", "bloodthirst", "ap_fraction", 0.35)]),
    ("Sweeping não copia Execute", [("talents", "sweeping_strikes", "copies_execute", False)]),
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
    p.add_argument("--levels", nargs="+", type=int, default=[36, 46, 60])
    p.add_argument("--scenarios", nargs="+", default=["boss", "mob2", "mob4", "mob6"])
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
               "scenario_names": {s: data.scenarios[s]["nome"] for s in args.scenarios},
               "build_short": {b: data.builds[b].get("curto", b) for b in data.builds}, "table": table}
    args.out.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    print(markdown(payload))


def winner(cells: dict) -> tuple[str, float]:
    """Build com mais DPS e quanto ela tira a mais que a segunda colocada (%)."""
    ranked = sorted(cells.items(), key=lambda kv: -kv[1])
    # builds idênticas naquele nível (mesmos talentos) não contam como "segunda colocada"
    rest = [kv for kv in ranked[1:] if abs(kv[1] - ranked[0][1]) > 1e-9] or ranked[1:]
    return ranked[0][0], 100 * (ranked[0][1] / rest[0][1] - 1)


def markdown(payload) -> str:
    cols = [f"{lv}:{s}" for lv in payload["levels"] for s in payload["scenarios"]]
    names = payload["scenario_names"]
    short = payload.get("build_short", {})
    head = "| Suposição | " + " | ".join(f"{c.split(':')[0]} {names[c.split(':')[1]].split(' (')[0]}" for c in cols) + " |"
    lines = ["Melhor build em cada caso e quanto ela tira a mais que a segunda colocada", "", head,
             "|---|" + "---:|" * len(cols)]
    for label, cells in payload["table"].items():
        vals = []
        for c in cols:
            b, pct = winner(cells[c])
            vals.append(f"{short.get(b, b)} +{pct:.1f}%")
        lines.append(f"| {label} | " + " | ".join(vals) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
