"""Gera o relatório em Markdown a partir do JSON de resultados.

Uso:  python -m warrior_sim.report warrior_sim/results/results.json > RELATORIO.md
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from .config import GameData, talent_ranks


def breakeven_rows(data: GameData) -> list[dict]:
    """Quantos pontos de cada build não estão simulados (efeito desconhecido ou utilidade)."""
    rows = []
    for build_key, build in data.builds.items():
        for level, lvl in data.levels.items():
            ranks = talent_ranks(build, data.talents, lvl["talent_points"])
            unknown = {n: r for n, r in ranks.items()
                       if data.talents[n].get("unknown")}
            utility = {n: r for n, r in ranks.items()
                       if data.talents[n].get("modeled") is False and not data.talents[n].get("unknown")}
            rows.append({
                "build": build_key, "level": int(level),
                "unknown": unknown, "unknown_points": sum(unknown.values()),
                "utility_points": sum(utility.values()),
            })
    return rows


def index_results(results):
    by = defaultdict(dict)
    for r in results:
        by[(r["level"], r["scenario"])][r["build"]] = r
    return by


def markdown_table(results: list[dict]) -> str:
    by = index_results(results)
    scen_order = list(dict.fromkeys(r["scenario"] for r in results))
    scen_names = {r["scenario"]: r["scenario_name"] for r in results}
    builds = list(dict.fromkeys(r["build"] for r in results))
    names = {r["build"]: f"{r['build_name']}" for r in results}
    lines = ["| Nível | Cenário | " + " | ".join(names[b] for b in builds) + " | Arms vs Fury |",
             "|---|---|" + "---:|" * len(builds) + "---:|"]
    for (level, scen), row in sorted(by.items(), key=lambda kv: (kv[0][0], scen_order.index(kv[0][1]))):
        cells = []
        for b in builds:
            cells.append(f"{row[b]['dps']:.0f} ± {row[b]['ci95']:.1f}" if b in row else "-")
        diff = ""
        if "arms" in row and "fury_2h" in row:
            pct = 100 * (row["arms"]["dps"] / row["fury_2h"]["dps"] - 1)
            diff = f"**{pct:+.1f}%**"
        lines.append(f"| {level} | {scen_names[scen]} | " + " | ".join(cells) + f" | {diff} |")
    return "\n".join(lines)


def breakdown_table(results: list[dict], level: int, scenario: str) -> str:
    by = index_results(results)
    row = by.get((level, scenario), {})
    if not row:
        return ""
    lines = [f"**Nível {level} — {next(iter(row.values()))['scenario_name']}** (DPS por fonte)", "",
             "| Fonte | " + " | ".join(r["build_name"] for r in row.values()) + " |",
             "|---|" + "---:|" * len(row)]
    sources = sorted({k for r in row.values() for k in r["breakdown"]},
                     key=lambda k: -max(r["breakdown"].get(k, 0) for r in row.values()))
    for s in sources:
        lines.append(f"| {s} | " + " | ".join(f"{r['breakdown'].get(s, 0):.1f}" for r in row.values()) + " |")
    return "\n".join(lines)


def markdown_report(payload: dict, data: GameData) -> str:
    results = payload["results"]
    iters = results[0]["iterations"] if results else 0
    out = [
        "# Warrior WoW Forever — Arms 2M x Fury 2M",
        "",
        f"Monte Carlo com {iters} lutas por combinação (± = intervalo de confiança de 95%). "
        "As duas builds usam a mesma arma de 2 mãos e o mesmo equipamento em cada nível; "
        "sem buffs externos, só o próprio Battle Shout.",
        "",
        markdown_table(results),
        "",
        "## Talentos sem efeito simulado",
        "",
        "Talentos novos do Forever cujo efeito ainda não conhecemos contam como **zero**. "
        "A coluna mostra quanto de DPS extra eles precisariam dar para a build empatar "
        "no boss alvo único.",
        "",
        "| Build | Nível | Pontos com efeito desconhecido | Pontos de utilidade | Precisaria valer (boss) |",
        "|---|---|---|---:|---:|",
    ]
    by = index_results(results)
    for row in breakeven_rows(data):
        if not any(r["build"] == row["build"] and r["level"] == row["level"] for r in results):
            continue
        unknown = ", ".join(f"{n} {r}" for n, r in row["unknown"].items()) or "—"
        needed = "—"
        boss = by.get((row["level"], "boss"), {})
        other = "arms" if row["build"] == "fury_2h" else "fury_2h"
        if row["unknown_points"] and row["build"] in boss and other in boss:
            gap = boss[other]["dps"] / boss[row["build"]]["dps"] - 1
            needed = f"+{100 * gap:.1f}% de DPS" if gap > 0 else "já empata/vence"
        out.append(f"| {row['build']} | {row['level']} | {row['unknown_points']} ({unknown}) "
                   f"| {row['utility_points']} | {needed} |")
    out += ["", "## De onde vem o dano", ""]
    for level in sorted({r["level"] for r in results}):
        for scen in ("boss", "mob4"):
            t = breakdown_table(results, level, scen)
            if t:
                out += [t, ""]
    return "\n".join(out)


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    payload = json.loads(Path(argv[0]).read_text())
    print(markdown_report(payload, GameData.load()))


if __name__ == "__main__":
    main()
