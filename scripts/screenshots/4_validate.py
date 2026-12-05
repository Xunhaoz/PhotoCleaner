"""Validate screenshot classification result files.

uv run scripts/screenshots/4_validate.py sheet_0001 sheet_0002 ...
uv run scripts/screenshots/4_validate.py --all
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SS = ROOT / "data" / "screenshots"
CONF = {"high", "medium", "low"}


def check(name):
    errs = []
    sp = SS / "sheets" / f"{name}.json"
    rp = SS / "results" / f"{name}.json"
    if not sp.exists():
        return [f"{name}: no such sheet"]
    if not rp.exists():
        return [f"{name}: missing results file {rp.relative_to(ROOT)}"]
    cells = json.loads(sp.read_text())["cells"]
    try:
        r = json.loads(rp.read_text())
    except Exception as e:
        return [f"{name}: invalid JSON ({e})"]
    if r.get("sheet") != name:
        errs.append(f"{name}: 'sheet' field must be '{name}'")
    seen = set()
    for it in r.get("items", []):
        c = str(it.get("cell"))
        if c not in cells:
            errs.append(f"{name}: cell {c} does not exist (sheet has {len(cells)} cells)")
        if c in seen:
            errs.append(f"{name}: cell {c} duplicated")
        seen.add(c)
        if not isinstance(it.get("app"), str) or not it["app"].strip():
            errs.append(f"{name}: cell {c} app missing")
        if it.get("confidence") not in CONF:
            errs.append(f"{name}: cell {c} confidence must be high/medium/low")
        if not isinstance(it.get("what"), str):
            errs.append(f"{name}: cell {c} 'what' missing")
    missing = set(cells) - seen
    if missing:
        errs.append(f"{name}: cells missing {sorted(missing, key=int)}")
    return errs


def main():
    ap = argparse.ArgumentParser(description="Validate screenshot classification result files.")
    ap.add_argument("sheets", nargs="*", help="Sheet names (e.g. sheet_0001) or pass --all")
    ap.add_argument("--all", action="store_true", help="Validate all non-pilot sheets")
    a = ap.parse_args()
    names = sorted(p.stem for p in (SS / "sheets").glob("*.json") if not p.stem.startswith("pilot")) if a.all else a.sheets
    if not names:
        print("No sheets to validate")
        return
    errs = [e for n in names for e in check(n)]
    if errs:
        print("\n".join(errs[:60]))
        print(f"FAIL: {len(errs)} problem(s)")
        sys.exit(1)
    print(f"OK: {len(names)} sheet(s) valid")


if __name__ == "__main__":
    main()
