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
    """Bare Concerto Regen, or Skill Concerto Regen, is the cast of the base skill."""
    name = normalize_attr_name(name)
    return name == CONCERTO_SUFFIX or name == f"Skill {CONCERTO_SUFFIX}"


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
        return [base] if base else []
    parts = [p.strip() for p in base.split("/") if p.strip()]
    if not parts:
        return []
    sep = " - "
    first = parts[0]
    prefix = first[:first.rfind(sep) + len(sep)] if sep in first else ""
    bases = []
    for i, part in enumerate(parts):
        if i == 0 or sep in part:
            bases.append(part)
        else:
            bases.append(prefix + part)
    return bases


def dmg_matches_base(dmg_name: str, base: str) -> bool:
    """'{base} Concerto Regen' belongs on '{base} DMG' or '{base} Damage'."""
    return dmg_name == base + " DMG" or dmg_name == base + " Damage"


def bare_concerto_names(skill_name: str, row_names: List[str]) -> List[str]:
    """A base-skill Concerto Regen belongs to the base skill, not to later damage lines."""
    if skill_name:
        skill_dmg = [
            n for n in row_names
            if n == f"{skill_name} DMG" or n == f"{skill_name} Damage"
        ]
        if skill_dmg:
            return skill_dmg
        titled = [n for n in row_names if skill_name in n]
        if titled:
            return titled
    if len(row_names) == 1:
        return list(row_names)
    return []


def cast_concerto_for(
    dmg_name: str,
    bases: List[Tuple[str, float]],
    bare_names: Set[str],
    bare: Optional[float],
) -> Optional[float]:
    """Cast Concerto Regen attached to this damage row. None when this row has only on-hit concerto."""
    matched = [(base, amt) for base, amt in bases if dmg_matches_base(dmg_name, base)]
    if matched:
        _, amt = max(matched, key=lambda item: len(item[0]))
        return amt
    if bare is not None and dmg_name in bare_names:
        return bare
    return None


def comment_for(dmg_name: str, bases: List[Tuple[str, float]], bare_names: Set[str], bare: Optional[float]) -> str:
    amt = cast_concerto_for(dmg_name, bases, bare_names, bare)
    if amt is None:
        return ""
    return f"Extra Concerto: {format_amount(amt)}"


def zero_damage_row(row_id: int, skill_name: str, skill_type: str, cast: float) -> Dict:
    """Base skill that grants Concerto on cast and has no damage line."""
    return {
        "ID": row_id,
        "Skill Name": f"{skill_name} DMG",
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


def collect_concerto(attributes: List[Dict], skill_label: str, skill_name: str) -> Tuple[List[Tuple[str, float]], Set[str], Optional[float]]:
    """Return (exact name bases, base-skill row names, bare amount)."""
    bases: List[Tuple[str, float]] = []
    bare: Optional[float] = None
    row_names = [
        row_skill_name(a.get("attributeName") or "", skill_name)
        for a in attributes
        if isinstance(a, dict) and is_dmg_name(a.get("attributeName") or "")
    ]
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
            if bare is not None and abs(bare - amount) > 1e-9:
                print(
                    f"WARNING: Multiple base-skill Concerto Regen values on {skill_label}: "
                    f"{format_amount(bare)} and {format_amount(amount)}.",
                    file=sys.stderr,
                )
            elif bare is None:
                bare = amount
            continue
        named = concerto_bases(name)
        if not any(dmg_matches_base(row, base) for base in named for row in row_names):
            print(f"WARNING: Concerto Regen '{name}' on {skill_label} did not match a damage line.", file=sys.stderr)
        for base in named:
            bases.append((base, amount))
    bare_names: Set[str] = set()
    if bare is not None:
        bare_names = set(bare_concerto_names(skill_name, row_names))
    return bases, bare_names, bare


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


def find_matching_hits(damage_list: List[Dict], terms: List[tuple], used: Set[int]) -> Optional[List[int]]:
    """Find unused hits matching each term's base rate (order-independent, first unused match per term)."""
    indices = []
    local_used = set(used)
    for rate, _ in terms:
        found = None
        for i, hit in enumerate(damage_list):
            if i in local_used:
                continue
            rate_str = hit.get("RateLv", [""])[9] if len(hit.get("RateLv", [])) > 9 else ""
            hit_rate = float(rate_str.replace('%', '')) if rate_str else 0.0
            if abs(hit_rate - rate) <= RATE_MATCH_TOLERANCE + 1e-9:
                found = i
                break
        if found is None:
            return None
        indices.append(found)
        local_used.add(found)
    return indices

def process_character(data: Dict) -> List[Dict]:
    results = []
    row_id = 1
    seen_skills = set()
    
    for skill in data.get("Skills", []) or []:
        if not isinstance(skill, dict):
            print(f"WARNING: Skipping a skill entry that is not an object: {skill!r}", file=sys.stderr)
            continue
        damage_list = skill.get("DamageList") or []
        attributes = skill.get("SkillAttributes") or []
        skill_name = skill.get("SkillName") or ""
        skill_label = f"{skill.get('SkillType') or 'Skill'} / {skill_name or '?'}"
        skill_key = (skill.get("SkillType") or "", skill_name)
        if skill_name and skill_key in seen_skills:
            print(f"Skipping repeated skill {skill_label}.", file=sys.stderr)
            continue
        seen_skills.add(skill_key)
        try:
            bases, bare_names, bare = collect_concerto(attributes, skill_label, skill_name)
        except Exception as e:
            print(f"WARNING: Could not read Concerto Regen on {skill_label}: {e}. Skipping those comments.", file=sys.stderr)
            bases, bare_names, bare = [], set(), None
        used: Set[int] = set()
        placed_placeholder = False
        skill_type = skill.get("SkillType") or ""
        
        for attr in attributes:
            name = ""
            expr = ""
            try:
                if not isinstance(attr, dict):
                    print(f"WARNING: Skipping a non-object attribute on {skill_label}: {attr!r}", file=sys.stderr)
                    continue
                name = attr.get("attributeName", "") or ""
                # Base-skill cast concerto with no damage line becomes a 0% row.
                if (
                    bare is not None
                    and not bare_names
                    and not placed_placeholder
                    and is_base_concerto_name(name)
                ):
                    placed_placeholder = True
                    if not skill_name:
                        print(
                            f"WARNING: Concerto Regen {format_amount(bare)} on {skill_label} has no skill name.",
                            file=sys.stderr,
                        )
                        continue
                    print(
                        f"Base skill '{skill_name}' has no damage line. "
                        f"Wrote 0% DMG with Concerto Regen {format_amount(bare)}.",
                        file=sys.stderr,
                    )
                    results.append(zero_damage_row(row_id, skill_name, skill_type, bare))
                    row_id += 1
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
                
                cast = cast_concerto_for(written_name, bases, bare_names, bare)
                comment = comment_for(written_name, bases, bare_names, bare)
                indices = find_matching_hits(damage_list, terms, used)
                if indices is None:
                    print(f"WARNING: Could not find matching DamageList sequence for '{written_name}'. Skipping (add manually if needed).", file=sys.stderr)
                    print(f"  Expression: {expr}", file=sys.stderr)
                    print(f"  Expected rates: {[r for r, _ in terms]}", file=sys.stderr)
                    if comment:
                        print(f"  {comment}", file=sys.stderr)
                    continue
                
                dmg_sum = 0.0
                energy_sum = 0.0
                elem_sum = 0.0
                off_tune_sum = 0.0
                special_sums = [0.0] * 5
                property_name = None
                hit_type = None
                
                for j, idx in enumerate(indices):
                    hit = damage_list[idx]
                    rate, mult = terms[j]
                    dmg_sum += rate * mult
                    energy_sum += (hit.get("Energy") or [0])[0] * mult
                    elem_sum += (hit.get("ElementPower") or [0])[0] * mult
                    off_tune_sum += (hit.get("WeaknessLvl") or [0])[0] * mult
                    
                    for i in range(5):
                        se_key = f"SpecialEnergy{i+1}"
                        se_val = hit.get(se_key) or [0]
                        special_sums[i] += se_val[0] * mult
                    
                    if property_name is None:
                        property_name = hit.get("PropertyName", "")
                    if hit_type is None:
                        hit_type = hit.get("Type", "")
                    
                    used.add(idx)
                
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
    
    return results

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
