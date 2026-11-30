# Simulador de Warrior — WoW Forever (Arms 2M x Fury 2M)

Simulador Monte Carlo por eventos, em Python puro (sem dependências), que compara uma
build padrão de **Arms** e uma de **Fury com arma de 2 mãos** usando **a mesma arma e o
mesmo equipamento** nos níveis **36, 46, 54 e 60**, em vários cenários:

| Cenário | O que representa |
|---|---|
| 1 alvo — boss (2 min) | boss de dungeon (+2) / raide nível 63 no 60, com Death Wish liberado |
| 1, 2, 3, 4, 6 mobs | pulls de trash; os mobs morrem em tempos diferentes (o grupo foca um por vez) |
| Boss + 2 adds | boss de 2 min com 2 adds entre 30s e 55s |

Resultados: [`results/resultados.md`](results/resultados.md) (10.000 lutas por combinação) e
[`results/sensibilidade.json`](results/sensibilidade.json).

## Como rodar

```bash
python -m warrior_sim.run                          # matriz completa, 2000 lutas cada (~15s)
python -m warrior_sim.run --iterations 10000 --out warrior_sim/results/resultados.json
python -m warrior_sim.run --levels 60 --scenarios boss mob4
python -m warrior_sim.sensitivity --levels 46 60   # a conclusão muda se uma suposição estiver errada?
pytest warrior_sim -q
```

No GitHub, o workflow **Warrior Sim** (`.github/workflows/warrior-sim.yml`) roda os testes,
simula cada nível em paralelo (matrix) e publica o relatório no *summary* do job.
Dá para rodar na mão em *Actions → Warrior Sim → Run workflow* escolhendo o número de lutas.

## O que é simulado

- Swing timer, GCD de 1,5s, Slam que reinicia o swing, fila de Heroic Strike/Cleave.
- **Rage normalizada do Forever**: ~4,5 de rage por segundo de velocidade da arma (2M),
  sem bônus em crit branco (valores medidos pela comunidade no beta).
- Tabela de ataque do Classic: miss, dodge, glancing (40% contra +3), supressão de crit, armadura.
- Stances com Tactical Mastery (Arms dança para Whirlwind e volta para Battle).
- Flurry, Deep Wounds, Rend, Overpower (dodge + **Bloodthrill**), **Sweeping Strikes**,
  Whirlwind (até 4 alvos, **Improved Whirlwind**), Cleave, Execute, Bloodrage, Death Wish,
  Anger Management, Unbridled Wrath, **Weaponmaster**, **Spearing Strike**.
- A vida de cada alvo cai linearmente até o tempo de morte dele (como o "fixed time" do
  SimulationCraft), então a fase de Execute acontece naturalmente.
- As duas builds usam a mesma semente aleatória por cenário, então os mobs morrem nos
  mesmos tempos e a diferença entre elas fica mais precisa.

## O que você deve saber antes de confiar nos números

1. **Os números absolutos são mais baixos que os do MythicSim**: aqui não há buffs de
   raide, consumíveis nem gear BiS. Use os números para **comparar** as builds.
2. Vários valores do Forever vêm do beta e os guias discordam entre si. Cada valor em
   `data/*.toml` tem uma `fonte` (`classic`, `forever-beta` ou `assumido`).
3. **7 pontos da Fury 2M não têm efeito simulado** (Enrage 5, Reckless Swings 1,
   Gore Drinker 1): são talentos novos ou alterados do Forever e o efeito ainda é
   desconhecido. O relatório mostra quanto eles precisariam render para a Fury empatar.
4. Não há rage por dano recebido (o tank segura os mobs).

## Como mudar as coisas

| Quero mudar... | Arquivo |
|---|---|
| Gear, arma, ranks de habilidades por nível | `data/levels.toml` |
| Ordem de pontos das builds / criar outra build | `data/builds.toml` |
| Valores dos talentos (quando souber o tooltip real) | `data/talents.toml` |
| Rage, tabela de ataque, limite do Whirlwind | `data/mechanics.toml` |
| Cenários (quantidade de mobs, tempos de morte) | `data/scenarios.toml` |
| Prioridades da rotação | `data/apl.toml` |

Para incluir o efeito de um talento ainda desconhecido, coloque os números em
`data/talents.toml` e implemente o efeito em `engine.py`. Os pontos de entrada são
`on_crit`, `physical` e `ev_swing`.
