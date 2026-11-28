# GHB 2026–27 (The Aqshy Season) — Verbatim Rules & 5-Battleplan Reference Pack

> 客户端核验底稿归档。原件为 `scratch/official/ghb_2026_27/verified_aqshy_pack_spec.md`。以下保留原文与其客户端来源标识。五图坐标原件与[项目内坐标](../../arena/fixtures/aqshy_battleplans_60x44.json)字节一致。已验收规则与后续修补见[专项总案](stress_2000pt_dossier.md)及[工程回执](../feedback/v13_engineering_baseline.md)。

> Compiled & cross-checked from:
> - `scratch/official/ghb_2026_27/season.txt`
> - `scratch/official/ghb_2026_27/battleplans_*.txt` & `*-map.svg` (`five_battleplans_60x44.json`)
> - `scratch/official/ghb_2026_27/tactics_*.txt`
> - `scratch/official/errata_core_2026_11.txt` (Core Rules §32.1–§32.3)
> - `scratch/official/errata_ghb_2026_27.txt` (p.25 Nov 2026 Rules Updates & FAQ)
> - Wahapedia / official GHB 2026–27 Advanced Rules verification

---

## 1. Battlepack-Level Season Rules (The Aqshy Season)
- **Board size**: `60″ × 44″` (4×4 grid = `15″ × 11″` cells). Battle length: **5 battle rounds**.
- **Victory margins**: `>= 5 VP` ahead = Major Victory; `1..4 VP` ahead = Minor Victory; tied VP → more completed battle tactics = Minor Victory; else Draw.
- **Seizing the Initiative (Double Turn)**:
  - If the player who went second in the previous battle round wins priority and chooses to go first, **unless their opponent is leading by 11 or more VP**, that player **seizes the initiative**.
  - When a player seizes the initiative: (a) they **cannot complete any battle tactics in that turn**; (b) their opponent **automatically counts as the underdog** until that opponent seizes the initiative themselves (overriding raw VP underdog comparison).
  - Otherwise, underdog = player with strictly fewer VP (tied = no underdog).
- **Terrain Setup Spacing (non-Faction Terrain)**:
  - Recommended 4 Small + 4 Medium terrain features (Core Rules §1.3–§1.4: Small `≤ 7″×7″`, Medium `≤ 7″×12″`; our canonical verified boxes: Small `4″×4″`, Medium `6″×4″`).
  - Each terrain feature MUST be `> 3″` from all battlefield edges, `> 3″` from all objective markers (40mm circle), and `> 6″` from all other terrain features.
  - Terrain traits: `Domicile Shell` / `Guardian Idol` (Small Obstacle: `Cover + Unstable`); `Wyldwood` (Medium Obscuring: `Cover + Obscuring + Unstable`); `Cleansing Aqualith` (Medium Place of Power: `Cover + Place of Power + Unstable`); `Nexus Syphon` (Small Place of Power: `Cover + Place of Power + Unstable`).
- **Core Rules §32.1–§32.3 Objective & Terrain Control (Nov 2026 Errata p.3)**:
  - Objective control is sticky; **terrain control is NOT sticky** ("terrain features do not remain in your control if your units are no longer contesting them").
  - Terrain contested within `3″` of any part of the terrain footprint, using Control score identically to objectives.
  - Each unit can contest **1 objective AND 1 terrain feature simultaneously** for determining control (choosing when contesting multiple of the same type; active player picks first, then opponent).
- **Shared Fury & Rage Abilities**:
  1. `Raising the Heat` (`Once Per Battle (Army), Deployment Phase`): Attacker sets `fury_level = 1`; Defender sets `fury_level = 2`.
  2. `Simmering Rage` (`Once Per Turn (Army), Start of Battle Round`, mandatory): Gain `rage_dice = fury_level`. At end of battle round, any unspent `rage_dice` are lost.
  3. `Activate Place of Power` (`Once Per Turn (Army), Start of Any Turn`): Pick a friendly `HERO` within `3″` of any `Place of Power`. Roll D6:
     - `1`: Inflict `D3` mortal damage on that Hero.
     - `2+`: Choose one:
       - `Ignite Fury`: Gain `2` Rage dice AND increase `fury_level` by `2` (max `7`).
       - `Channel Wrath`: If Hero is `WIZARD` or `PRIEST`, `+1` to casting or chanting rolls for that Hero for rest of turn.
       - `Dizzying Rage`: If Hero is NOT `WIZARD` or `PRIEST`, can use `Unbind` or `Banish Manifestation` as if `Wizard (1)` for rest of turn.
  4. `Eruption of Fury` (`Once Per Turn (Army), End of Any Turn`, Keywords: `Attack`, `Fight`):
     - Pick a friendly unit (NOT Manifestation / Faction Terrain per FAQ p.25) and an enemy unit in combat with it (enemy Manifestation/Faction Terrain only if `move > 0` per FAQ p.25).
     - Pick 1 melee weapon of that unit; spend `1..3` Rage dice.
     - Resolve exactly `spent` combat attacks with that weapon against the target (**not** adding to Attacks characteristic; Strike-first/Strike-last do NOT apply; reactions allowed EXCEPT reactions that trigger another Fight ability outside combat phase).
     - **Cannot score critical hits** (Crits disabled).
     - For each unmodified hit roll of `6`: inflict `D3` mortal damage on **each** enemy unit in combat with the using unit (at declare), AND opponent increases `fury_level` by `1` (max `7`).
     - For each unmodified hit roll of `1`: **after the damage sequence has been resolved**, directly allocate `D3` mortal damage to the using unit (**ward rolls cannot be made** and **no Fight Through the Pain** — direct allocation).
     - Stays in `end_turn`, returns to `end_turn` (does NOT emit normal `FightFinished` or advance phase).
  5. `Fight Through the Pain` (`Passive`, before allocating damage to a friendly unit — AFTER Ward, BEFORE Allocation; Manifestations & Faction Terrain excluded per FAQ p.25; direct-allocated damage excluded):
     - Spend any number of Rage dice **all at once** (FAQ p.25).
     - For each Rage die spent: reduce `fury_level` by `1` (min `0`), roll D6; on `3+`, remove `1` damage point from that unit's damage pool (before clamping to remaining health!).

---

## 2. Five Real GHB 2026–27 Battleplans (`five_battleplans_60x44.json`)
1. **BP1 · `into_the_fire`** (Table 1, 5 objs, 4 O + 2 P + 2 W, L-shaped territories):
   - `Secure the Gateway` (Combat, Passive): While controlling the `Place of Power` wholly within friendly territory, friendly melee weapons gain `Anti-charge (+1 Rend)` while contesting an objective you control.
   - `Determined Defenders` (Underdog, End of Turn, Passive): `+3` control score for friendly units wholly outside enemy territory.
   - Primary (End of Your Turn): 3 VP (`>= 1` obj), 3 VP (`>= 2` objs), 4 VP (`more` objs).
2. **BP2 · `bloodstained_coasts`** (Table 1, 6 objs, 2 O + 2 P + 4 W):
   - From Round 2+: `Emberstone Cache` (`Once Per Turn (Army), Your Hero Phase`): pick friendly unit contesting an objective you control → give 1 `emberstone sliver`.
   - From Round 2+: `Emberstone-Augmented Weapons` (`Any Combat Phase`): pick friendly unit that **charged this turn** and has `emberstone slivers` → choose `+1 hit` OR `+1 wound` for rest of turn; then if Underdog, remove all slivers from target only; otherwise remove all slivers from **each friendly unit**.
   - Primary: 3 VP (`>= 1` obj), 3 VP (`>= 2` objs), Round 1: 4 VP (`more` objs); Round 2+: 4 VP (control an objective controlled by opponent at start of turn).
3. **BP3 · `avalanche_of_ash`** (Table 1, 6 objs, 2 O + 2 P + 4 W):
   - `Collapsing Pass` (Underdog MUST use, Start of Battle Round): target all live objectives, pick 1 `focus`. Roll D6 per objective, `+1` per contesting unit (friendly + enemy); for `focus`, may `+3` or `-3`. On `8+`, emit `ObjectiveRemoved` (remove objective from battlefield).
   - Primary: 3 VP (`>= 1`), 3 VP (`>= 2`), 4 VP (`more`), 3 VP (`<= 1` live objs AND control a non-Faction Terrain feature within enemy territory), 7 VP (`0` live objs AND control more non-Faction Terrain features than opponent).
4. **BP5 · `whats_yours_is_ours`** (Table 1, 5 objs, 2 O + 2 P + 4 W, **split `MultiPolygon` territories**):
   - Odd rounds: `Golden Lions` pair is `coveted`; Even rounds: `Sun Seekers` pair is `coveted`.
   - `All the Rage` (Underdog optional, Start of Battle Round): pick a pair (`Golden Lions` or `Sun Seekers`) to be `coveted` instead for rest of battle round.
   - Primary: 3 VP (`>= 1`), 3 VP (control BOTH objectives in `coveted` pair), 4 VP (`more`).
5. **BP7 · `warped_ruins`** (Table 2, 6 objs, 2 O + 2 P + 4 W):
   - Setup rule: each non-Faction Terrain feature must be within `12″` of at least 1 other non-Faction Terrain feature.
   - `Spreading Warpfire` (Underdog MUST use, Start of Battle Round): if no `flaming` terrain, pick any non-Faction Terrain; else pick a non-`flaming` non-Faction Terrain within `12″` of a `flaming` terrain. Target becomes `flaming` for rest of battle. Inflict `D3` mortal damage **once** on each unit (friendly & enemy) within `6″` of **any** `flaming` terrain feature.
   - Primary: 3 VP (`>= 1`), 3 VP (control ANY pair of objectives = both `Sun Seekers` OR both `Golden Lions`), 4 VP (`more`).

---

## 3. Six Official GHB 2026–27 Battle Tactics Cards
- Each player picks **2 distinct cards** during army composition and reveals them before battle.
- Pre-battle setup (after Deployment Phase abilities, before Priority Roll Round 1):
  - `Blazing Onslaught`: opponent picks 1 non-Faction Terrain within opponent's territory as their `hideout` (cannot be removed).
  - `Burning for Vengeance`: you pick 1 enemy `HERO` (on battlefield or in reserve) as the `fugitive`.
- Scoring rule: Strict linear tier order **`Affray` → `Strike` → `Domination`** (`5 VP` each). At end of your turn, you can complete **at most 1 tactic per card** (up to 2 per turn across 2 cards), and **must** complete if conditions met (unless you Seized the Initiative this turn → 0 tactics).
- Cards & exact verified tiers (with Nov 2026 p.25 Errata & FAQ):
  1. **`blazing_onslaught`**: Affray `Master of Arms` (same enemy unit allocated ≥1 damage in 3 different phases this turn) → Strike `Break Their Defences` (control enemy `hideout`) → Domination `No Survivors` (≥2 enemy units destroyed this turn AND control enemy `hideout`).
  2. **`burning_for_vengeance`**: Affray `Search Every Inch` (different friendly unit wholly within each large quarter, >9″ from board centre, ≤1 of them set up this turn) → Strike `Quick Pursuit` (≥3 friendly units not in combat within 12″ of enemy `fugitive`, OR no enemy `fugitive` on battlefield) → Domination `Bring Them In` (≥3 friendly units in combat with enemy `fugitive`, OR no enemy `fugitive` on battlefield AND ≥3 friendly units contesting same objective wholly outside friendly territory).
  3. **`flanking_firestorm`**: Affray `Ambuscade` (≥2 objectives or **non-Faction Terrain** features you control [p.25 errata], each contested by a different friendly unit >6″ from friendly territory [no model within 6″, FAQ p.25] and not set up this turn) → Strike `Surround the Enemy` (≥2 friendly units not set up this turn each within 9″ of a different board corner and wholly outside friendly territory) → Domination `Claim What's Yours` (more friendly units within enemy territory than enemy units AND ≥1 friendly `HERO` wholly within enemy territory).
  4. **`legend_of_the_parch`**: Affray `Daring Rescue` (enemy unit that was in combat at start of turn destroyed by combat attack of friendly unit that charged this turn) → Strike `Command From the Front` (≥2 friendly `HEROES` on battlefield, ALL friendly `HEROES` [including reserves → fails if any in reserve per FAQ p.25] within 9″ of visible enemy unit, no friendly `HEROES` slain this turn) → Domination `Hero of Legend` (control objective wholly outside friendly territory not controlled at start of turn AND friendly `HERO` contesting it).
  5. **`siege_of_ashes`**: Affray `Form a Wall` (≥2 friendly units wholly outside friendly territory, wholly within 6″ of friendly territory, and within 3″ of each other) → Strike `Outpost Resupply` (control objective within enemy territory contested by ≥1 friendly unit that did NOT use a `MOVE` ability this turn AND ≥1 other friendly unit that charged this turn) → Domination `Repel the Attackers` (≥3 friendly units within 3″ of board centre not in combat).
  6. **`smokescreen`**: Affray `Keep the Enemy Close` (control objective contested by ≥1 enemy unit) → Strike `Feign Weakness` (more friendly units destroyed this turn than enemy units) → Domination `Execute the Plan` (control EVERY objective within enemy territory).
