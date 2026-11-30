"""Motor de simulação por eventos (uma luta por chamada de `simulate`).

Modela: swing timer, GCD, rage normalizada, tabela de ataque (miss/dodge/glancing/crit),
stances com Tactical Mastery, Flurry, Deep Wounds, Rend, Overpower (dodge + Bloodthrill),
Sweeping Strikes, Whirlwind/Cleave multi-alvo, Slam com reset de swing, Execute,
Bloodrage, Death Wish, Anger Management e Unbridled Wrath.
"""
from __future__ import annotations

import heapq
import random
from collections import defaultdict

from .config import Context

MISS, DODGE, GLANCE, HIT, CRIT = range(5)
LANDED = (GLANCE, HIT, CRIT)


class Target:
    __slots__ = ("idx", "spec", "spawn", "death", "rend_ticks", "rend_tick_dmg", "rend_ver",
                 "dw_ticks", "dw_tick_dmg", "dw_ver", "taken")

    def __init__(self, idx, spec, spawn, death):
        self.idx = idx
        self.spec = spec
        self.spawn = spawn
        self.death = death
        self.rend_ticks = 0
        self.rend_tick_dmg = 0.0
        self.rend_ver = 0
        self.dw_ticks = 0
        self.dw_tick_dmg = 0.0
        self.dw_ver = 0
        self.taken = 0.0

    def alive(self, t: float) -> bool:
        return self.spawn <= t < self.death

    def health(self, t: float) -> float:
        if self.spec.hp_pool:
            return 1.0 - self.taken / self.spec.hp_pool
        return 1.0 - (t - self.spawn) / (self.death - self.spawn)

    def remaining(self, t: float) -> float:
        return self.death - t


class Fight:
    def __init__(self, ctx: Context, rng: random.Random):
        self.c = ctx
        self.rng = rng
        m = ctx.mech
        self.ab = m["abilities"]
        self.tm = m["timing"]
        self.rage_cfg = m["rage"]
        self.apl = ctx.apl
        self.now = 0.0
        self.events: list = []
        self.seq = 0
        self.damage = defaultdict(float)
        self.casts = defaultdict(int)
        self.rage_wasted = 0.0

        self.targets = []
        for i, spec in enumerate(ctx.targets):
            if spec.hp_pool:
                death = float("inf")  # morre quando a vida acaba
            else:
                j = spec.jitter
                death = spec.death + (rng.uniform(-j, j) if j else 0.0)
                death = max(death, spec.spawn + 5.0)
            self.targets.append(Target(i, spec, spec.spawn, death))
        self.start = min(t.spawn for t in self.targets)
        self.end = min(max(t.death for t in self.targets), self.start + 600.0)

        # vida do warrior (só o cenário solo acompanha)
        self.solo = ctx.solo
        self.max_hp = float(ctx.solo["player_hp"]) if ctx.solo else 0.0
        self.hp = self.max_hp
        self.dmg_taken = 0.0
        self.heal = defaultdict(float)
        self.rs_cost = 0.0
        self.enrage_until = -1.0
        self.gd_charges = 0
        self.bc_ver = 0
        self.bc_ticks = 0
        self.bc_tick = 0.0

        self.rage = 0.0
        self.stance = ctx.home_stance
        self.gcd_until = 0.0
        self.stance_cd_until = 0.0
        self.casting_until = -1.0
        self.retarget_until = 0.0
        self.primary: Target | None = None
        self.cd: dict[str, float] = defaultdict(float)
        if not ctx.long_cooldowns:
            self.cd["death_wish"] = 1e9

        self.swing_ver = 0
        self.next_swing = 0.0
        self.swing_haste = 1.0
        self.last_swing = -99.0
        self.in_swing = False
        self.queued: str | None = None
        self.flurry = 0
        self.flurry_haste = (ctx.talents["flurry"]["haste_by_rank"][ctx.rank("flurry") - 1]
                             if ctx.rank("flurry") else 0.0)
        self.op_until = -1.0
        self.op_ready = 0.0
        self.op_target: Target | None = None
        self.ss_charges = 0
        self.dw_buff_until = -1.0
        self.rs_charges = 0
        self.rs_until = -1.0
        self.swing_paused = False

    # ------------------------------------------------------------------ eventos
    def push(self, t, kind, *payload):
        self.seq += 1
        heapq.heappush(self.events, (t, self.seq, kind, payload))

    def run(self):
        for tg in self.targets:
            if tg.spawn > self.start:
                self.push(tg.spawn, "spawn", tg.idx)
            if tg.death != float("inf"):
                self.push(tg.death, "death", tg.idx)
                # acorda o APL quando o alvo entra na fase de Execute
                self.push(tg.spawn + 0.8 * (tg.death - tg.spawn), "wake")
        if self.solo:
            self.rage = float(self.solo["charge_rage"])  # puxa com Charge
            self.push(self.start + 0.5 * self.solo["mob_swing"], "mob_swing")
        self.now = self.start
        self.update_primary(initial=True)
        self.schedule_swing(self.start)
        self.push(self.start + 3.0, "anger_management")
        self.act()
        while self.events:
            t, _, kind, payload = heapq.heappop(self.events)
            if t > self.end:
                break
            self.now = t
            getattr(self, "ev_" + kind)(*payload)
            self.act()
        duration = self.end - self.start
        return sum(self.damage.values()) / duration

    def ev_wake(self):
        pass

    def ev_spawn(self, idx):
        self.update_primary()

    def ev_death(self, idx):
        if self.op_target is not None and self.op_target.idx == idx:
            self.op_until = -1.0
        self.update_primary()

    def deal(self, tg: Target, amount: float, source: str):
        self.damage[source] += amount
        tg.taken += amount
        if tg.spec.hp_pool and tg.taken >= tg.spec.hp_pool and tg.death > self.now:
            tg.death = self.now
            self.ev_death(tg.idx)
            if all(t.death <= self.now for t in self.targets):
                self.end = self.now

    def update_primary(self, initial=False):
        alive = [t for t in self.targets if t.alive(self.now)]
        new = min(alive, key=lambda t: t.death) if alive else None
        if new is not self.primary:
            if self.primary is not None and not initial:
                self.retarget_until = self.now + self.tm["retarget_delay"]
            self.primary = new

    def alive_targets(self):
        return [t for t in self.targets if t.alive(self.now)]

    def n_alive(self):
        return sum(1 for t in self.targets if t.alive(self.now))

    # ------------------------------------------------------------------ rage
    def add_rage(self, amount):
        new = self.rage + amount
        cap = self.rage_cfg["max"]
        if new > cap:
            self.rage_wasted += new - cap
            new = cap
        self.rage = new

    def ev_anger_management(self):
        if self.c.rank("anger_management"):
            self.add_rage(self.c.tal("anger_management", "rage_per_3s"))
        self.push(self.now + 3.0, "anger_management")

    def ev_bloodrage_tick(self, left):
        self.add_rage(1.0)
        if left > 1:
            self.push(self.now + 1.0, "bloodrage_tick", left - 1)

    # ------------------------------------------------------------------ solo: o mob bate no warrior
    def ev_mob_swing(self):
        if self.primary is None:
            return
        sm, so = self.c.mech["solo"], self.solo
        self.push(self.now + so["mob_swing"], "mob_swing")
        if self.rng.random() * 100.0 < so["avoidance"]:
            return
        dmg = so["mob_dps"] * so["mob_swing"] * self.rng.uniform(0.8, 1.2)
        crit = self.rng.random() * 100.0 < sm["mob_crit"]
        if crit:
            dmg *= 2.0
        mob_level = self.primary.spec.level
        dmg *= 1.0 - so["armor"] / (so["armor"] + 400 + 85 * mob_level)
        if self.stance == "berserker":
            dmg *= 1.0 + sm["berserker_damage_taken"]
        self.hp -= dmg
        self.dmg_taken += dmg
        lv = self.c.level
        conv = 0.0091107836 * lv * lv + 3.225598133 * lv + 4.2652911
        self.add_rage(2.5 * dmg / conv * sm["rage_from_damage_factor"])
        er = self.c.rank("enrage")
        if er and self.rng.random() < self.c.tal("enrage", "chance"):
            self.enrage_until = self.now + self.c.tal("enrage", "duration")
            self.gore_trigger()
        bc = self.c.rank("blood_craze")
        if bc and (crit or dmg > self.c.tal("blood_craze", "big_hit_fraction") * self.max_hp):
            total = bc * self.c.tal("blood_craze", "heal_fraction") * self.max_hp
            self.bc_ver += 1
            self.bc_ticks = 3
            self.bc_tick = total / 3
            self.push(self.now + 2.0, "bc_tick", self.bc_ver)

    def ev_bc_tick(self, ver):
        if ver != self.bc_ver or self.bc_ticks <= 0:
            return
        self.heal_hp(self.bc_tick, "blood_craze")
        self.bc_ticks -= 1
        if self.bc_ticks > 0:
            self.push(self.now + 2.0, "bc_tick", ver)

    def heal_hp(self, amount, source):
        if not self.solo or amount <= 0:
            return
        eff = min(amount, self.max_hp - self.hp)
        self.hp += eff
        self.heal[source] += eff

    # ------------------------------------------------------------------ atributos
    def crit_chance(self):
        c = self.c.base_crit
        if self.stance == "berserker":
            c += self.c.mech["stance"]["berserker_crit"]
        return c

    def dmg_mult(self):
        m = self.c.damage_mult
        if self.now < self.dw_buff_until:
            m *= 1 + self.c.tal("death_wish", "damage")
        if self.now < self.enrage_until:
            m *= 1 + self.c.rank("enrage") * self.c.tal("enrage", "damage")
        return m

    def weapon_damage(self, normalized=False):
        c = self.c
        speed = c.norm_speed if normalized else c.weapon_speed
        return self.rng.uniform(c.weapon_min, c.weapon_max) + c.attack_power / 14.0 * speed

    def avg_weapon_damage(self):
        c = self.c
        return (c.weapon_min + c.weapon_max) / 2 + c.attack_power / 14.0 * c.weapon_speed

    # ------------------------------------------------------------------ rolagens
    def roll_white(self, tg: Target):
        s = tg.spec
        r = self.rng.random() * 100.0
        if r < s.miss_white:
            return MISS
        r -= s.miss_white
        if r < s.dodge:
            return DODGE
        r -= s.dodge
        if r < s.parry:
            return MISS  # aparado
        r -= s.parry
        if r < s.glance:
            return GLANCE
        r -= s.glance
        if r < self.crit_chance() - s.crit_supp:
            return CRIT
        return HIT

    def roll_yellow(self, tg: Target, bonus_crit=0.0, can_dodge=True):
        s = tg.spec
        r = self.rng.random() * 100.0
        if r < s.miss_yellow:
            return MISS
        r -= s.miss_yellow
        if can_dodge and r < s.dodge:
            return DODGE
        if can_dodge:
            r -= s.dodge
        if r < s.parry:
            return MISS  # aparado
        if self.rng.random() * 100.0 < self.crit_chance() + bonus_crit - s.crit_supp:
            return CRIT
        return HIT

    def physical(self, tg: Target, raw: float, outcome: int, source: str, yellow: bool) -> float:
        if outcome == DODGE:
            self.on_dodge(tg)
        if outcome not in LANDED:
            return 0.0
        if outcome == CRIT:
            raw *= self.c.yellow_crit_mult if yellow else self.c.mech["attack_table"]["crit_damage"]
        elif outcome == GLANCE:
            raw *= self.rng.uniform(tg.spec.glance_lo, tg.spec.glance_hi)
        dmg = raw * self.dmg_mult() * (1.0 - tg.spec.dr)
        self.deal(tg, dmg, source)
        if self.gd_charges > 0:
            self.gd_charges -= 1
            self.heal_hp(self.c.rank("gore_drinker") * self.c.tal("gore_drinker", "heal_per_hit") * self.max_hp, "gore_drinker")
        uw = self.c.rank("unbridled_wrath")
        if uw and self.rng.random() < uw * self.c.tal("unbridled_wrath", "chance"):
            self.add_rage(self.c.tal("unbridled_wrath", "rage"))
        if outcome == CRIT:
            self.on_crit(tg)
        return dmg

    # ------------------------------------------------------------------ procs
    def on_dodge(self, tg: Target):
        self.open_overpower(tg)

    def open_overpower(self, tg: Target):
        self.op_target = tg
        self.op_until = self.now + self.ab["overpower_window"]
        self.op_ready = self.now + self.tm["reaction_time"]
        self.push(self.op_ready, "wake")

    def on_crit(self, tg: Target):
        rank = self.c.rank("deep_wounds")
        if rank:
            total = self.avg_weapon_damage() * self.c.tal("deep_wounds", "weapon_fraction") * rank
            tg.dw_tick_dmg = total / 4.0
            if tg.dw_ticks <= 0:
                tg.dw_ver += 1
                self.push(self.now + 3.0, "dw_tick", tg.idx, tg.dw_ver)
            tg.dw_ticks = 4
        if self.flurry_haste:
            was_hasted = self.flurry > 0
            self.flurry = 3
            if not was_hasted and not self.in_swing and not self.swing_paused:
                self.retime_swing(1.0 + self.flurry_haste)

    def on_main_hand_landed(self, tg: Target):
        """Bloodthrill: ataques de mão principal num alvo com Rend podem liberar Overpower."""
        rank = self.c.rank("bloodthrill")
        if rank and tg.rend_ticks > 0 and self.rng.random() < rank * self.c.tal("bloodthrill", "overpower_proc_chance"):
            self.open_overpower(tg)

    def sweeping(self, tg: Target, dmg: float):
        if self.ss_charges <= 0 or dmg <= 0:
            return
        others = [t for t in self.targets if t is not tg and t.alive(self.now)]
        if not others:
            if not self.c.tal("sweeping_strikes", "keeps_charges_without_target"):
                self.ss_charges -= 1
            return
        self.deal(self.rng.choice(others), dmg, "sweeping_strikes")
        self.ss_charges -= 1

    # ------------------------------------------------------------------ sangramentos
    def ev_dw_tick(self, idx, ver):
        tg = self.targets[idx]
        if ver != tg.dw_ver or tg.dw_ticks <= 0 or not tg.alive(self.now):
            return
        self.deal(tg, tg.dw_tick_dmg * self.dmg_mult(), "deep_wounds")
        tg.dw_ticks -= 1
        if tg.dw_ticks > 0:
            self.push(self.now + 3.0, "dw_tick", idx, ver)

    def ev_rend_tick(self, idx, ver):
        tg = self.targets[idx]
        if ver != tg.rend_ver or tg.rend_ticks <= 0 or not tg.alive(self.now):
            return
        self.deal(tg, tg.rend_tick_dmg * self.dmg_mult(), "rend")
        tg.rend_ticks -= 1
        if tg.rend_ticks > 0:
            self.push(self.now + 3.0, "rend_tick", idx, ver)

    # ------------------------------------------------------------------ auto-attack
    def schedule_swing(self, at: float, haste: float = 1.0):
        self.swing_ver += 1
        self.next_swing = at
        self.swing_haste = haste
        self.push(at, "swing", self.swing_ver)

    def retime_swing(self, new_haste: float):
        remaining = self.next_swing - self.now
        if remaining <= 0:
            return
        self.schedule_swing(self.now + remaining * self.swing_haste / new_haste, new_haste)

    def current_haste(self):
        return 1.0 + self.flurry_haste if self.flurry > 0 else 1.0

    def ev_swing(self, ver):
        if ver != self.swing_ver:
            return
        tg = self.primary
        if tg is None:
            future = [t.spawn for t in self.targets if t.spawn > self.now]
            if future:
                self.schedule_swing(min(future))
            return
        if self.now < self.retarget_until:
            self.schedule_swing(self.retarget_until, self.swing_haste)
            return
        self.in_swing = True
        self.last_swing = self.now
        crit_before = self.flurry
        queued, self.queued = self.queued, None
        if queued == "heroic_strike" and self.rage >= self.hs_cost():
            got_crit, landed = self.do_heroic_strike(tg)
        elif queued == "cleave" and self.rage >= self.cleave_cost():
            got_crit, landed = self.do_cleave(tg)
        else:
            out = self.roll_white(tg)
            dmg = self.physical(tg, self.weapon_damage(), out, "melee", yellow=False)
            got_crit = out == CRIT
            landed = out in LANDED
            if landed:
                rage = self.c.rage_per_swing
                if got_crit:
                    rage *= self.rage_cfg["white_crit_multiplier"]
                self.add_rage(rage)
                self.on_main_hand_landed(tg)
                self.sweeping(tg, dmg)
        if landed and self.rs_charges > 0 and self.now <= self.rs_until:
            self.rs_charges -= 1
            self.add_rage(self.c.tal("reckless_swings", "rage_per_swing"))
        if self.flurry_haste and not got_crit and crit_before > 0 and self.flurry > 0:
            self.flurry -= 1
        self.in_swing = False
        haste = self.current_haste()
        self.schedule_swing(self.now + self.c.weapon_speed / haste, haste)

    def hs_cost(self):
        return self.ab["heroic_strike_cost"] - self.c.rank("improved_heroic_strike") * \
            self.c.tal("improved_heroic_strike", "heroic_strike_cost_reduction")

    def cleave_cost(self):
        return self.ab["cleave_cost"]

    def do_heroic_strike(self, tg):
        cost = self.hs_cost()
        self.rage -= cost
        self.casts["heroic_strike"] += 1
        out = self.roll_yellow(tg)
        raw = self.weapon_damage() + self.c.lvl["heroic_strike"]
        dmg = self.physical(tg, raw, out, "heroic_strike", yellow=True)
        if out in LANDED:
            self.on_main_hand_landed(tg)
            self.sweeping(tg, dmg)
        else:
            self.add_rage(cost * self.rage_cfg["miss_refund_fraction"])
        return out == CRIT, out in LANDED

    def do_cleave(self, tg):
        cost = self.cleave_cost()
        self.rage -= cost
        self.casts["cleave"] += 1
        hits = [tg] + [t for t in sorted(self.alive_targets(), key=lambda t: t.death) if t is not tg][:1]
        crit = False
        first = 0.0
        landed = False
        for i, t in enumerate(hits):
            out = self.roll_yellow(t)
            raw = self.weapon_damage() + self.c.lvl["cleave"]
            dmg = self.physical(t, raw, out, "cleave", yellow=True)
            crit |= out == CRIT
            if i == 0:
                first = dmg
                landed = out in LANDED
                if landed:
                    self.on_main_hand_landed(t)
        self.sweeping(tg, first)
        return crit, landed

    # ------------------------------------------------------------------ habilidades
    def ready(self, name):
        return self.cd[name] <= self.now

    def use_gcd(self, duration=None):
        self.gcd_until = self.now + (duration if duration is not None else self.tm["gcd"])
        self.push(self.gcd_until, "wake")

    def set_cd(self, name, seconds):
        self.cd[name] = self.now + seconds
        self.push(self.cd[name], "wake")

    def stance_keep(self):
        return self.c.mech["stance"]["rage_kept_base"] + \
            self.c.rank("tactical_mastery") * self.c.tal("tactical_mastery", "rage_kept_on_stance_swap")

    def swap_stance(self, stance):
        keep = self.stance_keep()
        if self.rage > keep:
            self.rage_wasted += self.rage - keep
            self.rage = keep
        self.stance = stance
        self.stance_cd_until = self.now + self.tm["stance_cooldown"]
        self.push(self.stance_cd_until, "wake")
        self.casts["stance_swap"] += 1

    def instant_strike(self, name, raw, bonus_crit=0.0, can_dodge=True):
        tg = self.primary
        out = self.roll_yellow(tg, bonus_crit, can_dodge)
        dmg = self.physical(tg, raw, out, name, yellow=True)
        if out in LANDED:
            self.on_main_hand_landed(tg)
            if name != "execute" or self.c.tal("sweeping_strikes", "copies_execute"):
                self.sweeping(tg, dmg)
        return out

    def cast_mortal_strike(self):
        cost = self.c.tal("mortal_strike", "cost")
        self.rage -= cost
        self.casts["mortal_strike"] += 1
        self.use_gcd()
        self.set_cd("mortal_strike", self.c.tal("mortal_strike", "cooldown"))
        out = self.instant_strike("mortal_strike", self.weapon_damage(True) + self.c.lvl["mortal_strike"])
        if out not in LANDED:
            self.add_rage(cost * self.rage_cfg["miss_refund_fraction"])

    def cast_bloodthirst(self):
        cost = self.c.tal("bloodthirst", "cost")
        self.rage -= cost
        self.casts["bloodthirst"] += 1
        self.use_gcd()
        self.set_cd("bloodthirst", self.c.tal("bloodthirst", "cooldown"))
        self.gore_trigger()
        raw = self.c.attack_power * self.c.tal("bloodthirst", "ap_fraction") + self.c.lvl["bloodthirst"]
        out = self.instant_strike("bloodthirst", raw)
        if out not in LANDED:
            self.add_rage(cost * self.rage_cfg["miss_refund_fraction"])

    def cast_whirlwind(self):
        self.rage -= self.ab["whirlwind_cost"]
        self.casts["whirlwind"] += 1
        self.use_gcd()
        rank = self.c.rank("improved_whirlwind")
        cd = self.ab["whirlwind_cooldown"] - rank * self.c.tal("improved_whirlwind", "cooldown_reduction")
        self.set_cd("whirlwind", cd)
        primary = self.primary
        others = sorted((t for t in self.alive_targets() if t is not primary), key=lambda t: t.death)
        hits = [primary] + others[: self.ab["whirlwind_max_targets"] - 1]
        first = 0.0
        for t in hits:
            raw = self.weapon_damage(True)
            if t is primary:
                raw *= 1 + rank * self.c.tal("improved_whirlwind", "closest_target_bonus")
            out = self.roll_yellow(t)
            dmg = self.physical(t, raw, out, "whirlwind", yellow=True)
            if t is primary:
                first = dmg
                if out in LANDED:
                    self.on_main_hand_landed(t)
        self.sweeping(primary, first)

    def cast_overpower(self):
        self.rage -= self.ab["overpower_cost"]
        self.casts["overpower"] += 1
        self.use_gcd()
        self.set_cd("overpower", self.ab["overpower_cooldown"])
        self.op_until = -1.0
        bonus = self.c.rank("improved_overpower") * self.c.tal("improved_overpower", "overpower_crit")
        self.instant_strike("overpower", self.weapon_damage(True) + self.c.lvl["overpower"],
                            bonus_crit=bonus, can_dodge=False)

    def cast_rend(self):
        self.rage -= self.ab["rend_cost"]
        self.casts["rend"] += 1
        self.use_gcd()
        tg = self.primary
        out = self.roll_yellow(tg, can_dodge=True)
        if out == DODGE:
            self.on_dodge(tg)
        if out in (MISS, DODGE):
            return
        rend = self.c.lvl["rend"]
        ticks = int(rend["duration"] // 3)
        rank = self.c.rank("improved_rend")
        bonus = self.c.tal("improved_rend", "rend_bonus_by_rank")[rank - 1] if rank else 0.0
        tg.rend_tick_dmg = rend["total"] * (1 + bonus) / ticks
        tg.rend_ticks = ticks
        tg.rend_ver += 1
        self.push(self.now + 3.0, "rend_tick", tg.idx, tg.rend_ver)

    def cast_spearing_strike(self):
        cost = self.c.tal("spearing_strike", "cost")
        self.rage -= cost
        self.casts["spearing_strike"] += 1
        self.use_gcd()
        self.set_cd("spearing_strike", self.c.tal("spearing_strike", "cooldown"))
        raw = self.weapon_damage(True) * self.c.tal("spearing_strike", "weapon_fraction")
        out = self.instant_strike("spearing_strike", raw)
        if out not in LANDED:
            self.add_rage(cost * self.rage_cfg["miss_refund_fraction"])

    def cast_sweeping_strikes(self):
        self.rage -= self.c.tal("sweeping_strikes", "cost")
        self.casts["sweeping_strikes"] += 1
        self.use_gcd()
        self.set_cd("sweeping_strikes", self.c.tal("sweeping_strikes", "cooldown"))
        self.ss_charges = self.c.tal("sweeping_strikes", "charges")

    def cast_death_wish(self):
        self.rage -= self.c.tal("death_wish", "cost")
        self.casts["death_wish"] += 1
        self.use_gcd()
        self.set_cd("death_wish", self.c.tal("death_wish", "cooldown"))
        self.dw_buff_until = self.now + self.c.tal("death_wish", "duration")
        self.gore_trigger()

    def execute_cost(self):
        rank = self.c.rank("improved_execute")
        red = self.c.tal("improved_execute", "cost_reduction_by_rank")[rank - 1] if rank else 0
        return self.ab["execute_cost"] - red

    def cast_execute(self):
        cost = self.execute_cost()
        ex = self.c.lvl["execute"]
        extra = self.rage - cost
        self.casts["execute"] += 1
        self.use_gcd()
        out = self.instant_strike("execute", ex["base"] + ex["per_rage"] * extra)
        if out in LANDED:
            self.rage = 0.0
        else:
            self.rage -= cost * (1 - self.rage_cfg["miss_refund_fraction"])

    def cast_slam(self):
        rank = self.c.rank("improved_slam")
        t = self.c.talents["improved_slam"]
        cast = self.ab["slam_cast"] - rank * t["cast_reduction"]
        self.rage -= self.ab["slam_cost"]
        self.casts["slam"] += 1
        self.use_gcd(self.tm["gcd"] - rank * t["gcd_reduction"])
        self.set_cd("slam", self.ab["slam_cooldown"] - rank * t["cooldown_reduction"])
        self.casting_until = self.now + cast
        if rank == 0:
            # sem Improved Slam, o Slam pausa o auto-attack e reinicia o swing
            self.swing_ver += 1
            self.swing_paused = True
        self.push(self.casting_until, "slam_end")

    def ev_slam_end(self):
        tg = self.primary
        if tg is not None:
            out = self.instant_strike("slam", self.weapon_damage() + self.c.lvl["slam"])
            if out not in LANDED:
                self.add_rage(self.ab["slam_cost"] * self.rage_cfg["miss_refund_fraction"])
        if self.swing_paused:
            self.swing_paused = False
            haste = self.current_haste()
            self.schedule_swing(self.now + self.c.weapon_speed / haste, haste)

    def use_bloodrage(self):
        self.gore_trigger()
        self.casts["bloodrage"] += 1
        self.add_rage(self.ab["bloodrage_instant"])
        self.set_cd("bloodrage", self.ab["bloodrage_cooldown"])
        self.push(self.now + 1.0, "bloodrage_tick", int(self.ab["bloodrage_over_time"]))

    # ------------------------------------------------------------------ APL
    def act(self):
        if self.primary is None or self.now < self.retarget_until:
            if self.now < self.retarget_until:
                self.push(self.retarget_until, "wake")
            return
        cap = self.rage_cfg["max"]
        if self.ready("bloodrage") and self.rage <= cap - 20:
            self.use_bloodrage()
        hp_ok = not self.solo or self.hp > self.c.mech["solo"]["reckless_hp_min"] * self.max_hp
        if self.c.rank("reckless_swings") and self.ready("reckless_swings") and self.rage <= cap - 20 and hp_ok:
            self.use_reckless_swings()
        ibr = self.c.rank("improved_berserker_rage")
        if ibr and self.stance == "berserker" and self.ready("berserker_rage") and self.c.level >= 30:
            gain = self.c.tal("improved_berserker_rage", "rage_by_rank")[ibr - 1]
            if self.rage <= cap - gain:
                self.use_berserker_rage(gain)
        if self.casting_until > self.now:
            return
        rot = self.c.rotation
        if rot == "auto":  # híbrida com Sweeping/Bloodthrill (sem eles o config já troca para "fury")
            rot = "fury_dance"
        if rot == "arms":
            self.apl_arms()
        elif rot == "fury_dance":
            self.apl_fury_dance()
        else:
            self.apl_fury()

    def gore_trigger(self):
        if self.c.rank("gore_drinker"):
            self.gd_charges = self.c.tal("gore_drinker", "hits")

    def use_reckless_swings(self):
        t = self.c.talents["reckless_swings"]
        if self.solo:
            cost = t["health_cost_base"] * self.solo["base_hp"]
            self.hp -= cost
            self.rs_cost += cost
        self.gore_trigger()
        self.casts["reckless_swings"] += 1
        self.set_cd("reckless_swings", t["cooldown"])
        self.rs_charges = t["swings"]
        self.rs_until = self.now + t["duration"]

    def use_berserker_rage(self, gain):
        self.gore_trigger()
        self.casts["berserker_rage"] += 1
        self.set_cd("berserker_rage", self.ab["berserker_rage_cooldown"])
        self.add_rage(gain)

    def gcd_ready(self):
        return self.gcd_until <= self.now and self.casting_until <= self.now

    def in_execute(self):
        return self.c.lvl["execute"] and self.primary.health(self.now) < 0.2

    def queue_dump(self, hs_rage, cleave_rage):
        if self.queued is not None or self.in_execute():
            return
        if self.n_alive() >= 2 and self.c.lvl["cleave"] and self.rage >= cleave_rage:
            self.queued = "cleave"
        elif self.rage >= hs_rage:
            self.queued = "heroic_strike"

    def slam_ok(self, min_rage):
        if not self.c.lvl["slam"] or not self.ready("slam"):
            return False
        # sem Improved Slam o swing reinicia: só vale logo depois de um swing
        if not self.c.rank("improved_slam") and self.now - self.last_swing > self.tm["slam_weave_window"]:
            return False
        return self.rage >= self.ab["slam_cost"] + min_rage and self.primary.remaining(self.now) > 2.0

    def apl_arms(self):
        a = self.apl
        n = self.n_alive()
        tg = self.primary
        has_ms = self.c.rank("mortal_strike") and self.c.lvl["mortal_strike"]
        ms_cost = self.c.tal("mortal_strike", "cost")
        ww_cost = self.ab["whirlwind_cost"]

        # volta para Battle Stance depois do Whirlwind
        if self.stance != "battle" and self.stance_cd_until <= self.now and \
                (not self.ready("whirlwind") or self.rage < ww_cost):
            self.swap_stance("battle")

        if self.gcd_ready():
            if self.in_execute() and self.rage >= self.execute_cost():
                return self.cast_execute()
            if self.c.rank("death_wish") and self.ready("death_wish") and self.rage >= self.c.tal("death_wish", "cost"):
                return self.cast_death_wish()
            if self.stance == "battle" and n >= 2 and self.c.rank("sweeping_strikes") \
                    and self.ready("sweeping_strikes") and self.rage >= self.c.tal("sweeping_strikes", "cost"):
                return self.cast_sweeping_strikes()
            ww_first = n >= a["ww_before_ms_targets"]
            if ww_first and self.try_arms_whirlwind(n):
                return
            if has_ms and self.ready("mortal_strike") and self.rage >= ms_cost:
                return self.cast_mortal_strike()
            if self.stance == "battle" and self.op_until > self.now and self.op_ready <= self.now \
                    and self.op_target is tg and self.ready("overpower") and self.rage >= self.ab["overpower_cost"]:
                return self.cast_overpower()
            if not ww_first and self.try_arms_whirlwind(n):
                return
            if self.stance == "battle" and n <= a["rend_max_targets"] and tg.rend_ticks <= 0 \
                    and tg.remaining(self.now) >= a["rend_min_remaining"] \
                    and self.rage >= self.ab["rend_cost"] and not self.in_execute():
                return self.cast_rend()
            ms_soon = has_ms and self.cd["mortal_strike"] - self.now < 2.0
            reserve = ms_cost if ms_soon else 0
            if self.stance == "battle" and self.c.rank("spearing_strike") and self.ready("spearing_strike") \
                    and self.rage >= max(a["spearing_strike_min_rage"], self.c.tal("spearing_strike", "cost") + reserve):
                return self.cast_spearing_strike()
            if a["use_slam"] and self.slam_ok(a["slam_min_rage"] + reserve):
                return self.cast_slam()
        self.queue_dump(a["heroic_strike_rage"], a["cleave_rage"])

    def try_arms_whirlwind(self, n) -> bool:
        a = self.apl
        if not self.c.lvl["whirlwind"] or n < a["ww_min_targets"] or not self.ready("whirlwind"):
            return False
        cost = self.ab["whirlwind_cost"]
        if self.stance == "berserker":
            if self.rage >= cost:
                self.cast_whirlwind()
                return True
            return False
        if self.stance_cd_until > self.now:
            return False
        kept = min(self.rage, self.stance_keep())
        lost = self.rage - kept
        max_lost = a["ww_dance_max_rage_lost_multi"] if n >= 2 else a["ww_dance_max_rage_lost"]
        if kept >= cost and lost <= max_lost:
            self.swap_stance("berserker")
            self.cast_whirlwind()
            return True
        return False

    def apl_fury(self):
        a = self.apl
        n = self.n_alive()
        has_bt = self.c.rank("bloodthirst") > 0
        bt_cost = self.c.tal("bloodthirst", "cost")
        ww_cost = self.ab["whirlwind_cost"]
        if self.gcd_ready():
            if self.in_execute() and self.rage >= self.execute_cost():
                return self.cast_execute()
            if self.c.rank("death_wish") and self.ready("death_wish") and self.rage >= self.c.tal("death_wish", "cost"):
                return self.cast_death_wish()
            can_ww = self.c.lvl["whirlwind"] and self.ready("whirlwind") and self.rage >= ww_cost
            if can_ww and n >= a["ww_before_bt_targets"]:
                return self.cast_whirlwind()
            if has_bt and self.ready("bloodthirst") and self.rage >= bt_cost:
                return self.cast_bloodthirst()
            if can_ww:
                return self.cast_whirlwind()
            if a["use_slam"] and n <= 1 and self.slam_ok(a["slam_min_rage"]):
                return self.cast_slam()
        self.queue_dump(a["heroic_strike_rage"], a["cleave_rage"])


    def apl_fury_dance(self):
        """Fury que mora em Berserker Stance e dança para Battle Stance só para
        Sweeping Strikes, Rend (Bloodthrill) e Overpower."""
        a = self.apl
        n = self.n_alive()
        tg = self.primary
        ww_cost = self.ab["whirlwind_cost"]
        ss_cost = self.c.tal("sweeping_strikes", "cost")
        want_ss = self.c.rank("sweeping_strikes") and n >= 2 and self.ready("sweeping_strikes")
        want_op = self.op_until > self.now and self.op_ready <= self.now and self.op_target is tg \
            and self.ready("overpower")
        want_rend = self.c.rank("bloodthrill") and n <= a["rend_max_targets"] and tg.rend_ticks <= 0 \
            and tg.remaining(self.now) >= a["rend_min_remaining"] and not self.in_execute()
        ww_soon = self.c.lvl["whirlwind"] and self.cd["whirlwind"] - self.now < 1.0

        if self.stance == "battle":
            if self.gcd_ready():
                if self.in_execute() and self.rage >= self.execute_cost():
                    return self.cast_execute()
                if want_ss and self.rage >= ss_cost:
                    return self.cast_sweeping_strikes()
                if want_op and self.rage >= self.ab["overpower_cost"]:
                    return self.cast_overpower()
                if want_rend and self.rage >= self.ab["rend_cost"]:
                    return self.cast_rend()
            nothing_left = not (want_ss or want_op or want_rend)
            if self.stance_cd_until <= self.now and (nothing_left or ww_soon):
                self.swap_stance("berserker")
            else:
                self.queue_dump(a["heroic_strike_rage"], a["cleave_rage"])
                return
        if not self.gcd_ready():
            self.queue_dump(a["heroic_strike_rage"], a["cleave_rage"])
            return
        if self.in_execute() and self.rage >= self.execute_cost():
            return self.cast_execute()
        if self.c.rank("death_wish") and self.ready("death_wish") and self.rage >= self.c.tal("death_wish", "cost"):
            return self.cast_death_wish()
        if self.c.lvl["whirlwind"] and self.ready("whirlwind") and self.rage >= ww_cost:
            return self.cast_whirlwind()
        lost = self.rage - min(self.rage, self.stance_keep())
        if self.stance_cd_until <= self.now and not ww_soon and lost <= a["dance_max_rage_lost"]:
            if (want_ss and self.rage >= ss_cost - 5) or (want_op and self.rage >= 5) or \
                    (want_rend and self.rage >= self.ab["rend_cost"]):
                self.swap_stance("battle")
                return self.act()
        if a["use_slam"] and n <= 1 and self.slam_ok(a["slam_min_rage"]):
            return self.cast_slam()
        self.queue_dump(a["heroic_strike_rage"], a["cleave_rage"])


def simulate(ctx: Context, seed: int):
    fight = Fight(ctx, random.Random(seed))
    dps = fight.run()
    duration = fight.end - fight.start
    breakdown = {k: v / duration for k, v in fight.damage.items()}
    extra = {}
    if fight.solo:
        extra = {"ttk": duration, "dmg_taken": fight.dmg_taken, "rs_cost": fight.rs_cost,
                 "heal_blood_craze": fight.heal.get("blood_craze", 0.0),
                 "heal_gore_drinker": fight.heal.get("gore_drinker", 0.0),
                 "hp_lost": fight.max_hp - fight.hp}
    return dps, breakdown, dict(fight.casts), fight.rage_wasted / duration, extra
