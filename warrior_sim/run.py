"""Roda a matriz build x nível x cenário e grava resultados em JSON + Markdown.

Uso:
    python -m warrior_sim.run                       # tudo, 2000 lutas por combinação
    python -m warrior_sim.run --levels 60 --iterations 10000
    python -m warrior_sim.run --scenarios boss mob4 --builds arms
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import GameData, make_context
from .engine import simulate
from .report import markdown_report, markdown_table

RESULTS_DIR = Path(__file__).parent / "results"


def run_combo(args):
    build, level, scenario, iterations, seed = args
    data = GameData.load()
    ctx = make_context(data, build, level, scenario)
    dps_values = []
    breakdown = defaultdict(float)
    casts = defaultdict(float)
    wasted = 0.0
    solo = defaultdict(float)
    for i in range(iterations):
        dps, bd, cs, w, extra = simulate(ctx, seed * 1_000_003 + i)
        dps_values.append(dps)
        for k, v in extra.items():
            solo[k] += v / iterations
        for k, v in bd.items():
            breakdown[k] += v / iterations
        for k, v in cs.items():
            casts[k] += v / iterations
        wasted += w / iterations
    mean = statistics.fmean(dps_values)
    sd = statistics.pstdev(dps_values)
    return {
        "build": build,
        "build_name": ctx.build_name,
        "split": ctx.split,
        "level": level,
        "scenario": scenario,
        "scenario_name": ctx.scenario_name,
        "iterations": iterations,
        "dps": mean,
        "stdev": sd,
        "ci95": 1.96 * sd / math.sqrt(iterations),
        "p10": sorted(dps_values)[int(0.10 * (iterations - 1))],
        "p90": sorted(dps_values)[int(0.90 * (iterations - 1))],
        "breakdown": dict(sorted(breakdown.items(), key=lambda kv: -kv[1])),
        "casts_per_fight": dict(sorted(casts.items(), key=lambda kv: -kv[1])),
        "rage_wasted_per_sec": wasted,
        "talents": ctx.ranks,
        "solo": leveling_metrics(dict(solo), ctx) if solo else None,
    }


def leveling_metrics(solo: dict, ctx) -> dict:
    """Mobs por hora upando: luta + caminhada até o próximo mob + tempo comendo
    para repor a vida que a regeneração fora de combate não cobriu."""
    so, travel = ctx.solo, ctx.mech["solo"]["travel_time"]
    eat = max(0.0, solo["hp_lost"] - so["regen_hps"] * travel) / so["food_hps"]
    solo.update(eat_time=eat, travel=travel, kills_per_hour=3600.0 / (solo["ttk"] + travel + eat))
    return solo


def main(argv=None):
    data = GameData.load()
    p = argparse.ArgumentParser(description="Simulador Warrior WoW Forever (Arms x Fury 2M)")
    p.add_argument("--builds", nargs="+", default=list(data.builds))
    p.add_argument("--levels", nargs="+", type=int, default=[int(k) for k in data.levels])
    p.add_argument("--scenarios", nargs="+", default=list(data.scenarios))
    p.add_argument("--iterations", type=int, default=2000)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--workers", type=int, default=os.cpu_count())
    p.add_argument("--out", type=Path, default=None, help="arquivo JSON de saída (o .md é gravado ao lado)")
    args = p.parse_args(argv)

    # Mesma semente para as duas builds no mesmo nível/cenário (common random numbers):
    # as mortes dos mobs são idênticas e a diferença Arms x Fury fica mais precisa.
    jobs = [(b, lv, s, args.iterations, args.seed + lv * 100 + list(data.scenarios).index(s))
            for lv in args.levels for s in args.scenarios for b in args.builds]
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(run_combo, jobs))
    elapsed = time.time() - t0

    out = args.out or RESULTS_DIR / ("results_" + "_".join(map(str, args.levels)) + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"elapsed_s": elapsed, "results": results}
    out.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    out.with_suffix(".md").write_text(markdown_report(payload, data), encoding="utf-8")
    print(markdown_table(results, {k: b.get("curto", b["nome"]) for k, b in data.builds.items()}))
    print(f"\n{len(jobs)} combinações x {args.iterations} lutas em {elapsed:.1f}s -> {out} (+ .md)")


if __name__ == "__main__":
    main()
