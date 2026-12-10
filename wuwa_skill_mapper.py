#!/usr/bin/env python3
"""
Wuthering Waves Skill Mapper
Fetches character data from encore.moe API and maps SkillAttributes to DamageList hits.
Outputs a CSV with aggregated skill data at skill level 10.
Also records Resonance Liberation cost in re_requirements.json.
Cast Concerto Regen and on-hit Concerto Energy are separate gains; the
Concerto Energy column is their sum. Comments still notes the cast portion.
"""

import json
import re
import csv
import sys
import urllib.request
from pathlib import Path
from typing import List, Dict, Any, Optional, Set, Tuple

API_BASE = "https://api-v2.encore.moe/api/en/character/{}"
RE_REQUIREMENTS_FILE = Path("re_requirements.json")
CONCERTO_SUFFIX = "Concerto Regen"
# Site rates are printed to 0.01. A gap of 0.02 still matches; wider does not.
# The extra 1e-9 only covers binary float noise on an exact boundary.
RATE_MATCH_TOLERANCE = 0.02

def fetch_character(char_id: int, beta: bool = False) -> Dict:
    url = API_BASE.format(char_id)
    if beta:
        url += "?v=Beta"
    print(f"Fetching {url}...", file=sys.stderr)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; WuWaMapper/1.0)"})
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)

def parse_expression(expr: str) -> List[tuple]:
    """Parse expression like '15.15%*2+68.14%+53.00%' into list of (rate, mult)."""
    if not expr or '%' not in expr:
        return []
    terms = []
    for part in expr.split('+'):
        part = part.strip()
        if not part:
            continue
        m = re.match(r'([\d.]+)%(?:\*(\d+))?', part)
        if not m:
            raise ValueError(f"Cannot parse term: {part} in {expr}")
        rate = float(m.group(1))
        mult = int(m.group(2)) if m.group(2) else 1
        terms.append((rate, mult))
    return terms

def level10_value(attr: Dict) -> Optional[str]:
    values = attr.get("values") or []
    if len(values) <= 9:
        return None
    return str(values[9]).strip()


def parse_flat_number(expr: str) -> Optional[float]:
    """Parse a single level-10 number such as '125' or '20'. Percent signs are stripped."""
    s = (expr or "").strip().replace(",", "")
    if s.endswith("%"):
        s = s[:-1].strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def format_amount(n: float) -> str:
    if abs(n - round(n)) < 1e-9:
        return str(int(round(n)))
    return f"{n:g}"


def normalize_attr_name(name: str) -> str:
    """Collapse whitespace so 'Concerto  Regen' matches 'Concerto Regen'."""
    return " ".join((name or "").split())


def is_dmg_name(name: str) -> bool:
    """Damage lines end in DMG or Damage. 'DMG Reduction' does not."""
    name = normalize_attr_name(name)
    return name.endswith("DMG") or name.endswith("Damage")


def is_concerto_name(name: str) -> bool:
    return normalize_attr_name(name).endswith(CONCERTO_SUFFIX)


def is_base_concerto_name(name: str) -> bool:
    """Bare, Skill, or Resonance Skill Concerto Regen is the cast of the base skill."""
    name = normalize_attr_name(name)
    return name in {
        CONCERTO_SUFFIX,
        f"Skill {CONCERTO_SUFFIX}",
        f"Resonance Skill {CONCERTO_SUFFIX}",
    }


# Alternate forms in one DamageList reuse the base hit at one of these multiples.
SCALE_FACTORS = (1.3, 1.5, 1.7, 1.8, 2.0)


def compact_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def stems_equal(a: str, b: str) -> bool:
    """Hyphens and spaces are ignored. A single trailing s still matches."""
    ca, cb = compact_name(a), compact_name(b)
    if not ca or not cb:
        return False
    return ca == cb or ca + "s" == cb or cb + "s" == ca


def clean_concerto_base(base: str) -> str:
    """Drop a trailing dash or the word Extra from a concerto's skill name."""
    base = normalize_attr_name(base)
    while base:
        if base.endswith(" -"):
            base = base[:-2].strip()
            continue
        if base.endswith(" Extra"):
            base = base[: -len(" Extra")].strip()
            continue
        break
    return base


def damage_stem(name: str) -> str:
    name = normalize_attr_name(name)
    if name.endswith(" DMG"):
        return name[:-4].strip()
    if name.endswith(" Damage"):
        return name[:-7].strip()
    return name


def prefix_hit(stem: str, base: str) -> bool:
    if len(compact_name(base)) < 8:
        return False
    return stem.startswith(base + " ") or stem.startswith(base + ":")


def suffix_hit(stem: str, base: str) -> bool:
    if len(compact_name(base)) < 8:
        return False
    return stem.endswith(" " + base) or stem.endswith(": " + base)


def sorted_attributes(attributes: List) -> List:
    """Site order is attributeId. The raw array is not."""
    indexed = list(enumerate(attributes or []))

    def key(item):
        i, attr = item
        if not isinstance(attr, dict):
            return (1, 0, i)
        try:
            return (0, int(attr.get("attributeId")), i)
        except (TypeError, ValueError):
            return (1, 0, i)

    indexed.sort(key=key)
    return [attr for _, attr in indexed]


def level10_rate(hit: Dict) -> Optional[float]:
    rates = hit.get("RateLv") or []
    if len(rates) <= 9:
        return None
    raw = str(rates[9]).replace("%", "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def rates_close(a: float, b: float) -> bool:
    return abs(a - b) <= RATE_MATCH_TOLERANCE + 1e-9


def first_hit(damage_list: List[Dict], blocked: Set[int], target: float) -> Optional[int]:
    for i, hit in enumerate(damage_list):
        if i in blocked:
            continue
        hr = level10_rate(hit)
        if hr is None:
            continue
        if rates_close(hr, target):
            return i
    return None


def is_resonance_cost_name(name: str) -> bool:
    name = normalize_attr_name(name)
    return name == "Resonance Cost" or name.endswith(" Resonance Cost")


def row_skill_name(raw_name: str, skill_name: str) -> str:
    """'Skill DMG' / 'Skill Damage' is the skill titled on that page. Other names are already specific."""
    name = normalize_attr_name(raw_name)
    if name in ("Skill DMG", "Skill Damage") and skill_name:
        return f"{skill_name} DMG"
    return name


def concerto_bases(name: str) -> List[str]:
    """Skill-name bases from '{Name} Concerto Regen', including 'A/B' alternatives."""
    name = normalize_attr_name(name)
    if not name.endswith(CONCERTO_SUFFIX):
        return []
    base = name[:-len(CONCERTO_SUFFIX)].strip()
    if not base or "/" not in base:
        raw = [base] if base else []
    else:
        parts = [p.strip() for p in base.split("/") if p.strip()]
        if not parts:
            raw = []
        else:
            sep = " - "
            first = parts[0]
            prefix = first[:first.rfind(sep) + len(sep)] if sep in first else ""
            raw = []
            for i, part in enumerate(parts):
                if i == 0 or sep in part:
                    raw.append(part)
                else:
                    raw.append(prefix + part)
    cleaned = []
    for item in raw:
        item = clean_concerto_base(item)
        if item:
            cleaned.append(item)
    return cleaned


def bare_concerto_names(skill_name: str, row_names: List[str]) -> List[str]:
    """A base-skill Concerto Regen belongs to one row. Several titled rows get a 0% row instead."""
    if skill_name:
        skill_dmg = [
            n for n in row_names
            if n == f"{skill_name} DMG" or n == f"{skill_name} Damage"
        ]
        if skill_dmg:
            return skill_dmg
        titled = [n for n in row_names if skill_name in n]
        if len(titled) == 1:
            return titled
        if len(titled) > 1:
            return []
    if len(row_names) == 1:
        return list(row_names)
    return []


def cast_concerto_for(
    dmg_name: str,
    attached: Dict[str, float],
    bare_names: Set[str],
    bare: Optional[float],
) -> Optional[float]:
    """Cast Concerto Regen attached to this damage row. None when this row has only on-hit concerto."""
    if dmg_name in attached:
        return attached[dmg_name]
    if bare is not None and dmg_name in bare_names:
        return bare
    return None


def comment_for(dmg_name: str, attached: Dict[str, float], bare_names: Set[str], bare: Optional[float]) -> str:
    amt = cast_concerto_for(dmg_name, attached, bare_names, bare)
    if amt is None:
        return ""
    return f"Extra Concerto: {format_amount(amt)}"


def zero_damage_row(row_id: int, skill_name: str, skill_type: str, cast: float, row_name: Optional[str] = None) -> Dict:
    """Cast concerto with no single damage line. DMG is 0; Concerto Energy is the cast amount."""
    return {
        "ID": row_id,
        "Skill Name": row_name or f"{skill_name} DMG",
        "Property": "",
        "Type": skill_type or "",
        "DMG": 0,
        "Resonance Energy": 0,
        "Concerto Energy": round(cast, 2),
        "Off-Tune": 0,
        "SpecialEnergy1": 0,
        "SpecialEnergy2": 0,
        "SpecialEnergy3": 0,
        "SpecialEnergy4": 0,
        "SpecialEnergy5": 0,
        "Comments": f"Extra Concerto: {format_amount(cast)}",
    }


def collect_concerto(
    attributes: List[Dict], skill_label: str, skill_name: str
) -> Tuple[Dict[str, float], Set[str], Optional[float], Dict[str, List[Tuple[str, float]]], Set[str], List[Tuple[str, str, float]]]:
    """Return attached row amounts, base-skill row names, bare amount, shared 0% rows, placeholder triggers.

    A named concerto attaches to one damage row when the names match, ignoring hyphens,
    a trailing s, a trailing dash, or the word Extra, and also when the base is a unique
    prefix or suffix of one damage row. A base that prefixes several rows becomes one
    0% row so the cast is not added on every stage. Leftover concertos are returned
    for a later one-row pairing.
    """
    attached: Dict[str, float] = {}
    attached_len: Dict[str, int] = {}
    shared: Dict[str, List[Tuple[str, float]]] = {}
    bare: Optional[float] = None
    bare_triggers: Set[str] = set()
    unmatched: List[Tuple[str, str, float]] = []
    row_names = [
        row_skill_name(a.get("attributeName") or "", skill_name)
        for a in attributes
        if isinstance(a, dict) and is_dmg_name(a.get("attributeName") or "")
    ]
    stems = [(damage_stem(n), n) for n in row_names]

    def set_bare(amount: float, attr_name: str) -> None:
        nonlocal bare
        if bare is not None and abs(bare - amount) > 1e-9:
            print(
                f"WARNING: Multiple base-skill Concerto Regen values on {skill_label}: "
                f"{format_amount(bare)} and {format_amount(amount)}.",
                file=sys.stderr,
            )
        elif bare is None:
            bare = amount
        bare_triggers.add(attr_name)

    def attach(row: str, base: str, amount: float) -> None:
        if row in attached and attached_len.get(row, 0) >= len(base):
            return
        attached[row] = amount
        attached_len[row] = len(base)

    for attr in attributes:
        if not isinstance(attr, dict):
            continue
        name = attr.get("attributeName", "") or ""
        if not is_concerto_name(name):
            continue
        expr = level10_value(attr)
        amount = parse_flat_number(expr or "")
        if amount is None:
            print(f"WARNING: Could not read Concerto Regen '{name}' ({expr!r}) on {skill_label}.", file=sys.stderr)
            continue
        if is_base_concerto_name(name):
            set_bare(amount, name)
            continue
        for base in concerto_bases(name):
            if skill_name and base == skill_name:
                set_bare(amount, name)
                continue
            exact = [row for stem, row in stems if stems_equal(stem, base)]
            if exact:
                for row in exact:
                    attach(row, base, amount)
                continue
            prefixed = [row for stem, row in stems if prefix_hit(stem, base)]
            if len(prefixed) == 1:
                attach(prefixed[0], base, amount)
                continue
            if len(prefixed) > 1:
                shared.setdefault(name, []).append((f"{base} DMG", amount))
                print(
                    f"Concerto Regen '{base}' on {skill_label} covers {len(prefixed)} damage rows. "
                    f"Wrote one 0% row.",
                    file=sys.stderr,
                )
                continue
            suffixed = [row for stem, row in stems if suffix_hit(stem, base)]
            if len(suffixed) == 1:
                attach(suffixed[0], base, amount)
                continue
            unmatched.append((name, base, amount))

    bare_names: Set[str] = set()
    if bare is not None:
        bare_names = set(bare_concerto_names(skill_name, row_names))

    covered = set(attached) | bare_names
    uncovered = [n for n in row_names if n not in covered]
    # One row name can repeat. Pair only when a single distinct uncovered name remains.
    return attached, bare_names, bare, shared, bare_triggers, unmatched


def find_resonance_cost(data: Dict) -> Optional[float]:
    """Liberation cost from a Resonance Liberation attribute named 'Resonance Cost' or ending with it."""
    found: List[Tuple[str, float]] = []
    for skill in data.get("Skills", []) or []:
        if not isinstance(skill, dict) or skill.get("SkillType") != "Resonance Liberation":
            continue
        label = skill.get("SkillName") or "Resonance Liberation"
        for attr in skill.get("SkillAttributes", []):
            name = attr.get("attributeName", "") or ""
            if not is_resonance_cost_name(name):
                continue
            expr = level10_value(attr)
            amount = parse_flat_number(expr or "")
            if amount is None:
                print(f"WARNING: Could not read Resonance Cost '{name}' ({expr!r}) on {label}.", file=sys.stderr)
                continue
            found.append((name, amount))
    if not found:
        return None
    amounts = {format_amount(amt) for _, amt in found}
    if len(amounts) > 1:
        detail = ", ".join(f"{name}={format_amount(amt)}" for name, amt in found)
        print(f"WARNING: Disagreeing Resonance Cost values ({detail}). re_requirements.json was left unchanged.", file=sys.stderr)
        return None
    return found[0][1]


def store_resonance_cost(char_id: int, cost: float) -> None:
    reqs: Dict[str, float] = {}
    if RE_REQUIREMENTS_FILE.exists():
        with open(RE_REQUIREMENTS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        reqs = {str(k): float(v) for k, v in raw.items()}
    reqs[str(char_id)] = float(cost)
    with open(RE_REQUIREMENTS_FILE, "w", encoding="utf-8") as f:
        json.dump(reqs, f, indent=2)
        f.write("\n")
    print(f"Resonance Cost {format_amount(cost)} written to {RE_REQUIREMENTS_FILE} for {char_id}", file=sys.stderr)


def assign_terms(
    damage_list: List[Dict],
    terms: List[tuple],
    used: Set[int],
    scale: float,
    allow_reuse: bool,
) -> Optional[List[Tuple[int, float]]]:
    """Match every term at `scale`. Repeated rates stack onto one hit when no second hit exists.

    Returns (hit index, energy multiplier) for each hit this expression uses.
    """
    taken: Set[int] = set()
    acc: Dict[int, float] = {}
    order: List[int] = []
    for rate, mult in terms:
        target = rate * scale
        blocked = set(used) | taken
        idx = first_hit(damage_list, blocked, target)
        if idx is None:
            idx = next(
                (j for j in order if rates_close(level10_rate(damage_list[j]) or 0.0, target)),
                None,
            )
            if idx is not None:
                acc[idx] += mult
                continue
        if idx is None and allow_reuse:
            idx = first_hit(damage_list, taken, target)
        if idx is None:
            return None
        taken.add(idx)
        if idx not in acc:
            order.append(idx)
            acc[idx] = 0.0
        acc[idx] += mult
    return [(i, acc[i]) for i in order]


def best_scaled_hits(
    damage_list: List[Dict], terms: List[tuple], used: Set[int]
) -> Optional[Tuple[float, List[Tuple[int, float]]]]:
    """One scale for the whole expression, using unused hits. Several terms are required."""
    if len(terms) < 2:
        return None
    seen: List[float] = []
    found: List[Tuple[float, List[Tuple[int, float]]]] = []
    for rate, _ in terms:
        if rate <= 0:
            continue
        for i, hit in enumerate(damage_list):
            if i in used:
                continue
            hr = level10_rate(hit)
            if hr is None or hr <= 0:
                continue
            scale = hr / rate
            if scale < 1.05:
                continue
            if any(abs(scale - prev) < 1e-3 for prev in seen):
                continue
            assigned = assign_terms(damage_list, terms, used, scale, allow_reuse=False)
            if assigned is None:
                continue
            seen.append(scale)
            if not any(abs(scale - factor) <= 0.02 for factor in SCALE_FACTORS):
                continue
            found.append((scale, assigned))
    if not found:
        return None
    found.sort(key=lambda item: item[0])
    return found[0]


def single_term_scaled_hit(
    damage_list: List[Dict], terms: List[tuple], used: Set[int]
) -> Optional[Tuple[float, List[Tuple[int, float]]]]:
    """A one-rate line can use the 1.3/1.5/1.7/1.8/2 copy of a hit that is already used."""
    if len(terms) != 1:
        return None
    rate, mult = terms[0]
    if not any(rates_close(level10_rate(hit) or -1.0, rate) for hit in damage_list):
        return None
    found: List[Tuple[float, int]] = []
    for factor in SCALE_FACTORS:
        idx = first_hit(damage_list, used, rate * factor)
        if idx is not None:
            found.append((factor, idx))
    if len(found) != 1:
        return None
    factor, idx = found[0]
    return factor, [(idx, float(mult))]


def sum_split_hits(
    damage_list: List[Dict], terms: List[tuple], used: Set[int]
) -> Optional[List[Tuple[int, float]]]:
    """One printed rate that is N equal hits added together. Each hit is counted once."""
    if len(terms) != 1:
        return None
    rate, mult = terms[0]
    if mult != 1:
        return None
    groups: Dict[int, List[int]] = {}
    for i, hit in enumerate(damage_list):
        if i in used:
            continue
        hr = level10_rate(hit)
        if hr is None or hr <= 0:
            continue
        groups.setdefault(round(hr * 100), []).append(i)
    best: Optional[Tuple[int, float, List[int]]] = None
    for idxs in groups.values():
        hr = level10_rate(damage_list[idxs[0]])
        if hr is None or hr <= 0:
            continue
        k = int(round(rate / hr))
        if k < 2 or k > len(idxs):
            continue
        if not rates_close(hr * k, rate):
            continue
        gap = abs(hr * k - rate)
        cand = (k, gap, idxs[:k])
        if best is None or cand < best:
            best = cand
    if best is None:
        return None
    return [(i, 1.0) for i in best[2]]


def skill_owns_rates(skill: Dict, terms: List[tuple]) -> bool:
    """True when this skill already has a damage line at every one of these rates."""
    mentioned: List[float] = []
    for attr in skill.get("SkillAttributes") or []:
        if not isinstance(attr, dict) or not is_dmg_name(attr.get("attributeName") or ""):
            continue
        values = attr.get("values") or []
        if len(values) <= 9:
            continue
        try:
            parsed = parse_expression(str(values[9]))
        except ValueError:
            continue
        mentioned.extend(rate for rate, _ in parsed)
    if not mentioned:
        return False
    return all(any(rates_close(rate, have) for have in mentioned) for rate, _ in terms)


def find_matching_hits(
    damage_list: List[Dict],
    terms: List[tuple],
    used: Set[int],
    source_index: int,
    other_lists: List[Tuple[int, List[Dict]]],
    other_skills: List[Dict],
    cross_used: Set[Tuple[int, int]],
) -> Tuple[Optional[List[Tuple[int, int, float]]], str]:
    """Match terms to hits. Returns (source index, hit index, energy multiplier) and how it matched.

    Order: unused hits, one shared scale, a known single-term scale, a sum of equal hits,
    hits this skill already used, then the same rates on another skill.
    """
    exact = assign_terms(damage_list, terms, used, 1.0, allow_reuse=False)
    if exact is not None:
        return [(source_index, i, em) for i, em in exact], ""

    scaled = best_scaled_hits(damage_list, terms, used)
    if scaled is not None:
        factor, assigned = scaled
        return [(source_index, i, em) for i, em in assigned], f"scaled hits (x{factor:.2f})"

    single = single_term_scaled_hit(damage_list, terms, used)
    if single is not None:
        factor, assigned = single
        return [(source_index, i, em) for i, em in assigned], f"scaled hit (x{factor:.1f})"

    split = sum_split_hits(damage_list, terms, used)
    if split is not None:
        return [(source_index, i, em) for i, em in split], f"sum of {len(split)} equal hits"

    reused = assign_terms(damage_list, terms, used, 1.0, allow_reuse=True)
    if reused is not None:
        return [(source_index, i, em) for i, em in reused], "reused hits already used on this skill"

    absent = True
    for rate, _ in terms:
        if any(rates_close(level10_rate(hit) or -1.0, rate) for hit in damage_list):
            absent = False
            break
    if absent:
        for other_index, other in other_lists:
            if skill_owns_rates(other_skills[other_index], terms):
                continue
            blocked = {hit_i for src_i, hit_i in cross_used if src_i == other_index}
            assigned = assign_terms(other, terms, blocked, 1.0, allow_reuse=False)
            if assigned is not None:
                return [(other_index, i, em) for i, em in assigned], "hits from another skill"
    return None, ""

def _hit_field(hit: Dict, key: str) -> float:
    values = hit.get(key) or [0]
    if not values:
        return 0.0
    try:
        return float(values[0] or 0)
    except (TypeError, ValueError):
        return 0.0


def process_character(data: Dict) -> List[Dict]:
    results = []
    row_id = 1
    seen_skills = set()
    raw_skills: List[Dict] = []
    for skill in data.get("Skills", []) or []:
        if not isinstance(skill, dict):
            print(f"WARNING: Skipping a skill entry that is not an object: {skill!r}", file=sys.stderr)
            continue
        raw_skills.append(skill)
    damage_lists = [skill.get("DamageList") or [] for skill in raw_skills]
    cross_used: Set[Tuple[int, int]] = set()

    for si, skill in enumerate(raw_skills):
        damage_list = damage_lists[si]
        attributes = sorted_attributes(skill.get("SkillAttributes") or [])
        skill_name = skill.get("SkillName") or ""
        skill_label = f"{skill.get('SkillType') or 'Skill'} / {skill_name or '?'}"
        skill_key = (skill.get("SkillType") or "", skill_name)
        if skill_name and skill_key in seen_skills:
            print(f"Skipping repeated skill {skill_label}.", file=sys.stderr)
            continue
        seen_skills.add(skill_key)
        try:
            attached, bare_names, bare, shared, bare_triggers, unmatched = collect_concerto(
                attributes, skill_label, skill_name
            )
        except Exception as e:
            print(f"WARNING: Could not read Concerto Regen on {skill_label}: {e}. Skipping those comments.", file=sys.stderr)
            attached, bare_names, bare, shared, bare_triggers, unmatched = {}, set(), None, {}, set(), []
        used: Set[int] = set()
        placed_placeholder = False
        skill_type = skill.get("SkillType") or ""
        other_lists = [(i, damage_lists[i]) for i in range(len(damage_lists)) if i != si]
        has_damage_attr = any(
            isinstance(a, dict) and is_dmg_name(a.get("attributeName") or "") for a in attributes
        )
        skill_row_start = len(results)

        for attr in attributes:
            name = ""
            expr = ""
            try:
                if not isinstance(attr, dict):
                    print(f"WARNING: Skipping a non-object attribute on {skill_label}: {attr!r}", file=sys.stderr)
                    continue
                name = attr.get("attributeName", "") or ""
                emitted_concerto_row = False
                for row_name, amount in shared.get(name, []):
                    results.append(zero_damage_row(row_id, skill_name, skill_type, amount, row_name))
                    row_id += 1
                    emitted_concerto_row = True
                # Base-skill cast with no single damage row becomes one 0% row.
                if (
                    bare is not None
                    and not bare_names
                    and not placed_placeholder
                    and name in bare_triggers
                ):
                    placed_placeholder = True
                    emitted_concerto_row = True
                    if not skill_name:
                        print(
                            f"WARNING: Concerto Regen {format_amount(bare)} on {skill_label} has no skill name.",
                            file=sys.stderr,
                        )
                    else:
                        titled = [
                            a for a in attributes
                            if isinstance(a, dict)
                            and is_dmg_name(a.get("attributeName") or "")
                            and skill_name in row_skill_name(a.get("attributeName") or "", skill_name)
                        ]
                        if len(titled) > 1:
                            print(
                                f"Base skill '{skill_name}' concerto covers more than one damage row. "
                                f"Wrote 0% DMG with Concerto Regen {format_amount(bare)}.",
                                file=sys.stderr,
                            )
                        elif has_damage_attr:
                            print(
                                f"Base skill '{skill_name}' has no damage line named after it. "
                                f"Wrote 0% DMG with Concerto Regen {format_amount(bare)}.",
                                file=sys.stderr,
                            )
                        else:
                            print(
                                f"Base skill '{skill_name}' has no damage line. "
                                f"Wrote 0% DMG with Concerto Regen {format_amount(bare)}.",
                                file=sys.stderr,
                            )
                        results.append(zero_damage_row(row_id, skill_name, skill_type, bare))
                        row_id += 1
                if emitted_concerto_row:
                    continue
                # Damage rows end with DMG or Damage. Healing, shields, and "DMG Reduction" do not.
                if not is_dmg_name(name):
                    continue
                values = attr.get("values") or []
                if len(values) < 10:
                    continue
                expr = str(values[9])  # level 10
                written_name = row_skill_name(name, skill_name)

                terms = parse_expression(expr)
                if not terms:
                    print(f"WARNING: Could not parse expression for '{written_name}'. Skipping.", file=sys.stderr)
                    print(f"  Expression: {expr}", file=sys.stderr)
                    continue

                cast = cast_concerto_for(written_name, attached, bare_names, bare)
                comment = comment_for(written_name, attached, bare_names, bare)
                matches, how = find_matching_hits(
                    damage_list, terms, used, si, other_lists, raw_skills, cross_used
                )
                if matches is None:
                    print(f"WARNING: Could not find matching DamageList sequence for '{written_name}'. Skipping (add manually if needed).", file=sys.stderr)
                    print(f"  Expression: {expr}", file=sys.stderr)
                    print(f"  Expected rates: {[r for r, _ in terms]}", file=sys.stderr)
                    if comment:
                        print(f"  {comment}", file=sys.stderr)
                    continue
                if how:
                    print(f"Matched '{written_name}' by {how}.", file=sys.stderr)

                dmg_sum = sum(rate * mult for rate, mult in terms)
                energy_sum = 0.0
                elem_sum = 0.0
                off_tune_sum = 0.0
                special_sums = [0.0] * 5
                property_name = None
                hit_type = None

                for src, idx, emult in matches:
                    hit = damage_lists[src][idx]
                    energy_sum += _hit_field(hit, "Energy") * emult
                    elem_sum += _hit_field(hit, "ElementPower") * emult
                    off_tune_sum += _hit_field(hit, "WeaknessLvl") * emult
                    for i in range(5):
                        special_sums[i] += _hit_field(hit, f"SpecialEnergy{i+1}") * emult
                    if property_name is None:
                        property_name = hit.get("PropertyName", "")
                    if hit_type is None:
                        hit_type = hit.get("Type", "")
                    if src == si:
                        used.add(idx)
                    else:
                        cross_used.add((src, idx))

                if cast is not None:
                    elem_sum += cast
                results.append({
                    "ID": row_id,
                    "Skill Name": written_name,
                    "Property": property_name or "",
                    "Type": hit_type or "",
                    "DMG": round(dmg_sum, 2),
                    "Resonance Energy": round(energy_sum, 2),
                    "Concerto Energy": round(elem_sum, 2),
                    "Off-Tune": round(off_tune_sum, 4),
                    "SpecialEnergy1": round(special_sums[0], 2),
                    "SpecialEnergy2": round(special_sums[1], 2),
                    "SpecialEnergy3": round(special_sums[2], 2),
                    "SpecialEnergy4": round(special_sums[3], 2),
                    "SpecialEnergy5": round(special_sums[4], 2),
                    "Comments": comment,
                })
                row_id += 1
            except Exception as e:
                print(f"WARNING: Problem processing '{name}': {e}. Skipping.", file=sys.stderr)
                print(f"  Expression: {expr}", file=sys.stderr)
                continue

        pair_leftover_concerto(results, skill_row_start, unmatched, skill_label)

    return results


def pair_leftover_concerto(
    results: List[Dict], start: int, unmatched: List[Tuple[str, str, float]], skill_label: str
) -> None:
    """Pair one leftover concerto with the one damage row that already generates energy.

    A zero-energy tick is not a target, so Formshift is not added onto Soaring Pillar.
    DAKA DAKA! still lands on Boom Boom, which already has on-hit concerto.
    """
    if not unmatched:
        return
    eligible = [
        row for row in results[start:]
        if not row["Comments"] and (row["Resonance Energy"] > 0 or row["Concerto Energy"] > 0)
    ]
    if len(unmatched) == 1 and len(eligible) == 1:
        attr_name, _base, amount = unmatched[0]
        row = eligible[0]
        row["Concerto Energy"] = round(row["Concerto Energy"] + amount, 2)
        row["Comments"] = f"Extra Concerto: {format_amount(amount)}"
        print(
            f"Paired Concerto Regen '{attr_name}' with '{row['Skill Name']}' on {skill_label}.",
            file=sys.stderr,
        )
        return
    for attr_name, _base, _amount in unmatched:
        print(
            f"WARNING: Concerto Regen '{attr_name}' on {skill_label} did not match a damage line.",
            file=sys.stderr,
        )

def main():
    argv = sys.argv[1:]
    beta = "--beta" in argv
    args = [a for a in argv if a != "--beta"]
    if len(args) < 1 or len(args) > 2:
        print("Usage: python wuwa_skill_mapper.py <character_id> [output.csv] [--beta]", file=sys.stderr)
        print("Default output: datamine/<character_id>.csv", file=sys.stderr)
        print("--beta requests /character/<id>?v=Beta", file=sys.stderr)
        sys.exit(1)
    
    char_id = int(args[0])
    
    # Default output path: datamine/{id}.csv
    if len(args) > 1:
        output_path = args[1]
    else:
        datamine_dir = Path("datamine")
        datamine_dir.mkdir(exist_ok=True)
        output_path = datamine_dir / f"{char_id}.csv"
    
    data = fetch_character(char_id, beta=beta)
    # Name field is sometimes nested
    char_name = data.get("Name")
    if isinstance(char_name, dict):
        char_name = char_name.get("Content") or char_name.get("Title") or f"ID_{char_id}"
    else:
        char_name = char_name or f"ID_{char_id}"
    print(f"Processing {char_name} (ID {char_id})...", file=sys.stderr)
    
    rows = process_character(data)
    cost = find_resonance_cost(data)
    if cost is None:
        print(f"No Resonance Cost found for {char_id}. re_requirements.json was left unchanged.", file=sys.stderr)
    else:
        store_resonance_cost(char_id, cost)
    
    if not rows:
        print("No skill data found.", file=sys.stderr)
        sys.exit(1)
    
    fieldnames = [
        "ID", "Skill Name", "Property", "Type", "DMG",
        "Resonance Energy", "Concerto Energy", "Off-Tune",
        "SpecialEnergy1", "SpecialEnergy2", "SpecialEnergy3", "SpecialEnergy4", "SpecialEnergy5",
        "Comments"
    ]
    
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    
    print(f"Wrote {len(rows)} rows to {output_path}", file=sys.stderr)
    print(f"Character: {char_name}")

if __name__ == "__main__":
    main()
