# Simulador de Warrior — WoW Forever (Arms x Fury 2M x Fury 2M híbrida)

Simulador Monte Carlo por eventos, em Python puro (sem dependências), que compara três
builds com **arma de 2 mãos** usando **a mesma arma e o mesmo equipamento** nos níveis
**36, 46, 54 e 60**, em vários cenários:

| Build | No 60 | Ideia |
|---|---|---|
| Arms | 31/20/0 | Mortal Strike, Bloodthrill + Overpower, Improved Slam, Weaponmaster |
| Fury 2M | 20/31/0 | Bloodthirst, Improved Whirlwind, Flurry, Improved Berserker Rage |
| Fury 2M híbrida | 23/28/0 | Sem Bloodthirst; pega Sweeping Strikes e Bloodthrill e dança de stance |

Os talentos de cada build estão em `data/builds.toml` como ordem de pontos (o simulador
usa os primeiros `nível - 9` pontos em cada nível). As posições foram conferidas contra a
calculadora do Wowhead (ícone + tooltip oficial de cada talento).

| Cenário | O que representa |
|---|---|
| 1 alvo — boss (2 min) | boss de dungeon (+2) / raide nível 63 no 60, com Death Wish liberado |
| 1, 2, 3, 4, 6 mobs | pulls de trash; os mobs morrem em tempos diferentes (o grupo foca um por vez) |
| Boss + 2 adds | boss de 2 min com 2 adds entre 30s e 55s |
| Solo (upando) | 1 mob do mesmo nível tankado por você: tempo para matar, dano recebido, cura (Blood Craze, Gore Drinker), Enrage, tempo comendo e **mobs por hora** |

Resultados: [`results/resultados.md`](results/resultados.md) (10.000 lutas por combinação),
[`results/sensibilidade.md`](results/sensibilidade.md) e [`results/extras.md`](results/extras.md)
(peso dos atributos e velocidade da arma).

## Como rodar

```bash
python -m warrior_sim.run                          # matriz completa, 2000 lutas cada (~15s)
python -m warrior_sim.run --iterations 10000 --out warrior_sim/results/resultados.json
python -m warrior_sim.run --levels 60 --scenarios boss mob4
python -m warrior_sim.sensitivity --levels 46 60   # a conclusão muda se uma suposição estiver errada?
python -m warrior_sim.extras                       # peso dos atributos e velocidade da arma (nível 60)
pytest warrior_sim -q
```

No GitHub, o workflow **Warrior Sim** (`.github/workflows/warrior-sim.yml`) roda os testes,
simula cada nível em paralelo (matrix) e publica o relatório no *summary* do job.
Dá para rodar na mão em *Actions → Warrior Sim → Run workflow* escolhendo o número de lutas.

## O que é simulado

- Swing timer, GCD de 1,5s, Slam (reinicia o swing sem Improved Slam), fila de Heroic Strike/Cleave.
- **Rage normalizada do Forever**: ~4,5 de rage por segundo de velocidade da arma (2M),
  sem bônus em crit branco (valores medidos pela comunidade no beta).
- **Mudanças do Forever**: Slam com 15s de cooldown (Improved Slam: -0,25s de cast/GCD e
  -2,5s de cooldown por rank, sem atrasar o swing); Tactical Mastery base guardando 10 de
  rage (+5 por rank do talento); Unbridled Wrath 12%/rank com 1 de rage; Reckless Swings
  (+5 de rage nos próximos 4 golpes, 15s); Improved Berserker Rage (+5/10 de rage, 30s);
  Improved Execute (-3/-5); Bloodthirst 45% do AP + bônus por rank; Flurry com 3 ranks.
- Tabela de ataque do Classic: miss, dodge, glancing (40% contra +3), supressão de crit, armadura.
- Stances com Tactical Mastery: Arms dança para Whirlwind e volta para Battle; a híbrida
  mora em Berserker e dança para Battle para Sweeping Strikes, Rend e Overpower.
- Flurry, Deep Wounds, Rend, Overpower (dodge + **Bloodthrill**), **Sweeping Strikes**,
  Whirlwind (até 4 alvos, **Improved Whirlwind**), Cleave, Execute, Bloodrage, Death Wish,
  Anger Management, Unbridled Wrath, **Weaponmaster**, **Reckless Swings**, Berserker Rage.
- A vida de cada alvo cai linearmente até o tempo de morte dele (como o "fixed time" do
  SimulationCraft), então a fase de Execute acontece naturalmente.
- Todas as builds usam a mesma semente aleatória por cenário, então os mobs morrem nos
  mesmos tempos e a diferença entre elas fica mais precisa.

## O que você deve saber antes de confiar nos números

1. **Os números absolutos são mais baixos que os do MythicSim**: aqui não há buffs de
   raide, consumíveis nem gear BiS. Use os números para **comparar** as builds.
2. Vários valores do Forever vêm do beta e os guias discordam entre si. Cada valor em
   `data/*.toml` tem uma `fonte` (`classic`, `forever-beta` ou `assumido`).
3. Blood Craze, Gore Drinker e Enrage (que só ativa quando você apanha) quase não mudam
   o DPS em grupo; eles entram no cenário solo. Vida, armadura, dano dos mobs, comida e
   regeneração do cenário solo são valores típicos de leveling (`solo` em `data/levels.toml`).
   Sozinho, o simulador não usa Reckless Swings: o custo de 25% da vida base vira tempo
   comendo e reduz os mobs por hora de todas as builds.
4. Não há rage por dano recebido (o tank segura os mobs).

## Como validar a precisão

1. **Tooltips**: confira no jogo os valores marcados como `forever-beta` ou `assumido`
   em `data/talents.toml` e `data/mechanics.toml`.
2. **Boneco de treino + combat log**: `/combatlog`, 5 minutos por build. Compare rage por
   swing, taxa de crit/glancing/dodge, procs de Overpower e casts por minuto com a saída
   do simulador (`casts_per_fight` e `breakdown` em `results/resultados.json`).
3. **MythicSim**: mesma build e gear, sem buffs, alvo único. Diferença acima de 2–3%
   indica uma regra diferente.
4. **Warcraft Logs**: porcentagem de dano por habilidade de jogadores com build parecida.

## Como mudar as coisas

| Quero mudar... | Arquivo |
|---|---|
| Gear, arma, ranks de habilidades por nível | `data/levels.toml` |
| Ordem de pontos das builds / criar outra build | `data/builds.toml` |
| Valores dos talentos (quando souber o tooltip real) | `data/talents.toml` |
| Rage, tabela de ataque, limite do Whirlwind | `data/mechanics.toml` |
| Cenários (quantidade de mobs, tempos de morte) | `data/scenarios.toml` |
| Prioridades da rotação | `data/apl.toml` |

Para mudar o efeito de um talento, coloque os números em
`data/talents.toml` e implemente o efeito em `engine.py`. Os pontos de entrada são
`on_crit`, `physical` e `ev_swing`.
