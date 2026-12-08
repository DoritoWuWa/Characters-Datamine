# Characters Datamine

Wuthering Waves theorycrafting toolkit. It turns [encore.moe](https://encore.moe/?lang=en) character kits into stable skill tables, then computes the Energy Regen each member of a 3-person team needs to cast Resonance Liberation once per rotation.

The spec was settled in [this conversation](https://grok.com/share/c2hhcmQtMw_b776cc24-6303-4fd9-a184-38bfa01fc64f). Keep the formulas, column names, and ID stability below. Confirm before changing them.

Run both scripts from this folder on Windows (`python`, not `python3`). Paths are relative to the current working directory.

## Layout

| Path | Role |
|---|---|
| `wuwa_skill_mapper.py` | Fetch one character and write `datamine/<id>.csv` |
| `wuwa_er_calculator.py` | Energy Regen for a team of exactly 3 |
| `datamine/<id>.csv` | Skill table. The `ID` column is what rotations refer to |
| `re_requirements.json` | Liberation cost per character ID. The skill mapper writes it from Resonance Cost; the calculator reads it |
| `team_rotation/<name>.json` | Saved team: three characters, rotations, costs, echo RE |

```cmd
python wuwa_skill_mapper.py 1311
python wuwa_skill_mapper.py 1213 --beta
python wuwa_er_calculator.py
python wuwa_er_calculator.py hsin_suoming_sk.json
```

The calculator’s only argument is a filename inside `team_rotation/` (`.json` is optional). No argument starts the interactive prompts, then asks for a filename and saves the team there.

The character list repeats each Rover element as two IDs with the same kit, male and female. When walking that list, map the first ID of each identical Rover name and skip the second. A Rover with a different element is a different kit and still gets one CSV. Some payloads also repeat a skill name with an empty hit table; the mapper keeps the first copy.

## Skill mapper

Source: `https://api-v2.encore.moe/api/en/character/{id}` (OpenAPI at `https://api-v2.encore.moe/_docs/scalar`). English only. Skill level 10 only: `SkillAttributes.values[9]` and `DamageList[].RateLv[9]`.

`--beta` may appear anywhere on the command. It fetches `https://api-v2.encore.moe/api/en/character/{id}?v=Beta`. Use it for kits that are still in beta: the live URL 404s, and the Beta URL returns the character (Anna, ID `1213`, is one). Without the flag the query string is omitted. An optional output path is still the other argument, in either order relative to `--beta`.

Each `Skills[]` entry has `SkillAttributes` (the aggregated lines on the site) and `DamageList` (one row per hit). They are not linked by ID. Match them.

Only three kinds of attribute are read. Whitespace inside a name is collapsed first, so `Concerto  Regen` is `Concerto Regen`. Anything else is ignored with no warning and no row. That includes healing, `HP recovery`, shields, cooldowns, and names such as `Heavy Attack DMG Reduction` that do not end in `DMG` or `Damage`.

- A name that ends with `DMG` or `Damage` is a damage line. `Chi Counter Damage` is the same kind of line as `Chi Counter DMG`. Parse it as `+`-separated terms of `rate%` or `rate%*N` (example: `15.15%*2+68.14%+53.00%`). For each term, take the first still-unused hit in that skill’s `DamageList` whose level-10 rate is within `0.02` of the term’s base rate. `0.02` is the limit; a wider gap does not match. Matching is by rate, not by list order. An attribute named exactly `Skill DMG` or `Skill Damage` is the skill titled on that page: the CSV name is `{SkillName} DMG` (`Arboreal Flourish`, `Resonating Slashes`). Every other damage name is written as it appears (`Chi Counter Damage` stays `Chi Counter Damage`).
- A name that ends with `Concerto Regen` is cast concerto, described below.
- `Resonance Cost`, or a name ending in ` Resonance Cost`, on Resonance Liberation is the Liberation cost, described below.

Resonance Cost is the Liberation cost. On the Resonance Liberation skill, read the level-10 value of an attribute named `Resonance Cost` or ending in ` Resonance Cost` (some kits prefix the skill name). When every such value agrees, write it to `re_requirements.json` under the character ID, keeping every other ID already in the file. When the attribute is missing, or the values disagree, leave the file unchanged and say so. A hand-entered `0` stays until a Resonance Cost is actually present.

Cast Concerto Regen and on-hit Concerto Energy are separate gains, and they add up. Concerto Regen on the skill page is concerto granted for casting. `DamageList` `ElementPower` is concerto granted only when that hit lands. The `Concerto Energy` column is the on-hit sum plus the cast amount attached to that row. `Comments` still records the cast portion as `Extra Concerto: X`, with `X` taken from the level-10 value (`20`, not `20.0`). The on-hit portion is the column minus that number. Rows with only on-hit concerto have an empty comment.

Match the cast amount inside the same skill. Only the damage row with that exact name gets it.

- An attribute ending in ` Concerto Regen` names the skill. `{Name} Concerto Regen` goes on the row named exactly `{Name} DMG` or `{Name} Damage`. A slash names two skills: `Reverie Blend/Nightmare Blend Concerto Regen` goes on `Reverie Blend DMG` and `Nightmare Blend DMG`, reusing the text before the last ` - ` for the second name.
- An attribute that is only `Concerto Regen`, or exactly `Skill Concerto Regen`, is the base skill. That is the `Skill DMG` line, written as `{SkillName} DMG`. A later line on the same page, such as Blight Rain or Coordinated Attack DMG, does not get it. If the page has no `Skill DMG` line, the damage row whose name contains the skill title gets it (`Umbral Canopy: Miasma Lock`). If the title is not in any damage name and the skill has exactly one damage line, that line gets it. If the base skill has no damage line at all, write `{SkillName} DMG` with DMG `0` and Concerto Energy equal to that regen (`Emerald Storm - Prelude`, `Calming Air`). The row’s Type is the skill type, and Property is empty.
- A named Concerto Regen line that matches no damage line is a warning, and no row is created for it. Misnames such as `"Lion's Spirit"` and `Minor Zhoutian` against `Minor Zhoutian Shock` are left for a hand-added row. A skipped damage row still prints its `Extra Concerto: X` on that warning, so a hand-added row can be labeled.

The multiplier counts for every summed field, because the DamageList row is one hit. Hsin’s Answering Form Stage 2 is `15.15%*2+68.14%+53.00%` → DMG `151.44` and Resonance Energy `0.28*2+1.23+0.96 = 2.75`.

| CSV column | Source |
|---|---|
| `ID` | 1, 2, 3, … in output order. Never an ID from the JSON |
| `Skill Name` | `attributeName`, except `Skill DMG`, which is written `{SkillName} DMG` |
| `Property` | `PropertyName` of the first matched hit (`ATK`, `HP`, `DEF`) |
| `Type` | `Type` of the first matched hit. This is the hit’s type, so a basic-attack line can be `Resonance Skill` or `Resonance Liberation` |
| `DMG` | Sum of `rate * multiplier` |
| `Resonance Energy` | Sum of `Energy[0] * multiplier` |
| `Concerto Energy` | On-hit sum of `ElementPower[0] * multiplier`, plus the cast Concerto Regen attached to that row |
| `Off-Tune` | Sum of `WeaknessLvl[0] * multiplier` |
| `SpecialEnergy1` … `SpecialEnergy5` | Same, from `SpecialEnergy1` … `SpecialEnergy5` |
| `Comments` | `Extra Concerto: X` for the cast portion included in `Concerto Energy`, otherwise empty |

Row order follows the API `Skills` array, then attributes inside each skill. That matches the site: Normal Attack, Resonance Skill, Resonance Liberation, Intro Skill, Forte Circuit.

When a term cannot be parsed, no unused hit matches, or filling the row raises any error, log the skill name, the expression, and the problem, skip that row, and continue with the next expression. One bad line does not stop the character. The user adds skipped rows by hand.

A second argument overrides the output path. Default is `datamine/<id>.csv`, and the folder is created if needed.

## Energy Regen calculator

A team is exactly three characters. Each rotation is that character’s own action IDs (space- or comma-separated), not a shared timeline. Order does not matter. Exactly one Liberation cast per rotation; only the total has to reach the requirement.

An action worth `X` Resonance Energy gives the caster `X * caster ER`. Each teammate gains `0.5 * X * that teammate's own ER`. The caster’s Energy Regen does not change what teammates receive.

```text
sum_self      = sum of Resonance Energy for this character's action IDs + echo_re
teammates_sum = sum_self of the other two characters
base          = sum_self + 0.5 * teammates_sum
ER            = re_requirement / base
ER%           = ceil to 2 decimal places   # math.ceil(x * 100) / 100
```

`echo_re` is the Resonance Energy of the main-slot Echo Skill, if that character casts it. It is one extra action on `sum_self` (teammates still receive half). Blank or `0` means no echo cast. Older configs with no `echo_re` mean `0`.

Requirement `0` prints `100.00% (special character, no RE requirement)` and skips the division. That character’s `sum_self` is still included for the other two.

Print the arithmetic, not only the final percent:

1. Per character, the action Resonance Energy values in rotation order, echo appended when it is non-zero, then the sum. Example shape: `1312: 10.00 + 3.16 + 3.16 + 10.00 + 5.56 + 20.53 = 52.41 RE`
2. For each character: self RE, `0.5 * (teammate + teammate)`, base, then `requirement / base` shown to 4 decimal places in the percent, then the ceiled result.

Missing CSV, unknown action ID, a team that is not 3 characters, zero base generation, or a missing requirement in both the team file and `re_requirements.json` is a hard error. Interactive mode does not ask for a Liberation cost. It reads `re_requirements.json`, which the skill mapper fills from Resonance Cost, and stops if that character is missing. A requirement present in a team file overwrites the stored value.

The calculator reads only `ID` and `Resonance Energy`. DMG, Concerto, Off-Tune, Special Energy, and Comments are for theorycrafting outside this script. Action IDs are looked up in a dict, so two CSV rows with the same `ID` collapse to whichever row was read last. Older CSVs with no `Comments` column still load.

## ID stability

Rotations store CSV `ID`s. Regenerating a CSV can drop hand-added rows and renumber everything after a skipped skill, which silently changes saved rotations.

Suoming’s `Basic Attack - Umbral Canopy: Engraved Heart DMG` (`1551.41%`) does not match a DamageList row, because the site collapsed a long expression into one number. `datamine/1312.csv` already contains that line as ID 23 (`20.53` Resonance Energy) and a Hold variant as ID 24. Those rows are maintained by hand. The skill’s Concerto Regen is 40, so the hand-added Engraved Heart DMG row needs the comment `Extra Concerto: 40`, and its Concerto Energy includes that 40 on top of the on-hit concerto. The Hold name ends in `(Hold)`, so the mapper does not treat it as a damage line. The mapper prints the comment on the skip warning.

`datamine/1512.csv` has two rows with ID `7` (Reverie Blend and Nightmare Blend). Their numbers match, so a lookup is numerically safe today. A second duplicate with different numbers would not be.

Ask before regenerating a CSV that already exists. After a regen, diff IDs against `team_rotation/` before trusting old rotations.

## Working in this folder

Show the formula with the numbers filled in when changing or checking a rotation. The user uses these printouts as the proof of the result.

When a script’s behavior, flags, or formulas change, update this file in the same change. Do that without waiting to be asked. Keep character rosters and saved rotations out of this file; those live in `datamine/` and `team_rotation/`.

New mechanics get a short restatement of the rule, then implementation after the user says to go. Energy Regen sharing, the half-credit for teammates, ceil-to-2-decimals, requirement `0` → `100.00%`, echo as a typed number on `sum_self`, and warn-and-skip matching are already decided.
