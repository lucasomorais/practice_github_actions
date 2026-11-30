"""Gera o relatório em Markdown a partir do JSON de resultados.

Uso:  python -m warrior_sim.report warrior_sim/results/resultados.json > RELATORIO.md
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from .config import GameData, talent_ranks


def breakeven_rows(data: GameData) -> list[dict]:
    """Pontos de cada build sem efeito simulado (desconhecidos ou utilidade/cura)."""
    rows = []
    for build_key, build in data.builds.items():
        for level, lvl in data.levels.items():
            ranks = talent_ranks(build, data.talents, lvl["talent_points"])
            unknown = {n: r for n, r in ranks.items() if data.talents[n].get("unknown")}
            utility = {n: r for n, r in ranks.items()
                       if data.talents[n].get("modeled") is False and not data.talents[n].get("unknown")}
            rows.append({
                "build": build_key, "level": int(level),
                "unknown": unknown, "unknown_points": sum(unknown.values()),
                "utility": utility, "utility_points": sum(utility.values()),
            })
    return rows


def index_results(results):
    by = defaultdict(dict)
    for r in results:
        by[(r["level"], r["scenario"])][r["build"]] = r
    return by


def best_of(row: dict) -> tuple[str, float]:
    ranked = sorted(row.items(), key=lambda kv: -kv[1]["dps"])
    top = ranked[0]
    rest = [kv for kv in ranked[1:] if abs(kv[1]["dps"] - top[1]["dps"]) > 1e-9] or ranked[1:]
    return top[0], 100 * (top[1]["dps"] / rest[0][1]["dps"] - 1)


def markdown_table(results: list[dict], short: dict | None = None) -> str:
    by = index_results(results)
    short = short or {}
    scen_order = list(dict.fromkeys(r["scenario"] for r in results))
    scen_names = {r["scenario"]: r["scenario_name"] for r in results}
    builds = list(dict.fromkeys(r["build"] for r in results))
    names = {r["build"]: r["build_name"] for r in results}
    lines = ["| Nível | Cenário | " + " | ".join(names[b] for b in builds) + " | Melhor |",
             "|---|---|" + "---:|" * len(builds) + "---|"]
    for (level, scen), row in sorted(by.items(), key=lambda kv: (kv[0][0], scen_order.index(kv[0][1]))):
        cells = [f"{row[b]['dps']:.0f} ± {row[b]['ci95']:.1f}" if b in row else "-" for b in builds]
        best = ""
        if len(row) >= 2:
            b, pct = best_of(row)
            best = f"**{short.get(b, names[b])}** +{pct:.1f}%"
        lines.append(f"| {level} | {scen_names[scen]} | " + " | ".join(cells) + f" | {best} |")
    return "\n".join(lines)


def breakdown_table(results: list[dict], level: int, scenario: str) -> str:
    row = index_results(results).get((level, scenario), {})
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
    short = {k: b.get("curto", b["nome"]) for k, b in data.builds.items()}
    out = [
        "# Warrior WoW Forever — Arms x Fury 2M x Fury 2M híbrida",
        "",
        f"Monte Carlo com {iters} lutas por combinação (± = intervalo de confiança de 95%). "
        "Todas as builds usam a mesma arma de 2 mãos e o mesmo equipamento em cada nível; "
        "sem buffs externos, só o próprio Battle Shout. \"Melhor\" mostra quanto a build da "
        "frente tira a mais que a segunda colocada (builds com talentos idênticos naquele nível não contam).",
        "",
        markdown_table(results, short),
        "",
        "## Talentos sem efeito de DPS",
        "",
        "| Build | Nível | Pontos de cura/utilidade | Pontos com efeito desconhecido |",
        "|---|---|---|---|",
    ]
    for row in breakeven_rows(data):
        if not any(r["build"] == row["build"] and r["level"] == row["level"] for r in results):
            continue
        util = ", ".join(f"{n} {r}" for n, r in row["utility"].items()) or "—"
        unk = ", ".join(f"{n} {r}" for n, r in row["unknown"].items()) or "—"
        out.append(f"| {data.builds[row['build']]['nome']} | {row['level']} | {util} | {unk} |")
    solo = [r for r in results if r.get("solo")]
    if solo:
        out += ["", "## Upando sozinho (sustain)", "",
                "Um mob do mesmo nível, puxado com Charge e tankado pelo warrior. Sem Reckless Swings "
                "(o custo de vida não compensa sozinho). Mobs por hora = 3600 / (luta + 10s de caminhada + tempo comendo).",
                "",
                "| Nível | Build | Tempo p/ matar | Dano recebido | Cura (Blood Craze + Gore Drinker) | Comendo por mob | Mobs/hora |",
                "|---|---|---:|---:|---:|---:|---:|"]
        for r in sorted(solo, key=lambda r: (r["level"], r["build"])):
            x = r["solo"]
            heal = x["heal_blood_craze"] + x["heal_gore_drinker"]
            out.append(f"| {r['level']} | {r['build_name']} | {x['ttk']:.1f}s | {x['dmg_taken']:.0f} | {heal:.0f} "
                       f"| {x['eat_time']:.1f}s | **{x['kills_per_hour']:.0f}** |")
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
