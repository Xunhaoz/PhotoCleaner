"""Validate event annotation worker outputs.

uv run scripts/events/3_validate.py ev_0001 ev_0002 ...
uv run scripts/events/3_validate.py --all
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "data" / "events"
KINDS = {"event", "theme", "casual", "utility", "unclear"}
CONFS = {"high", "medium", "low"}


def check(name):
    errs = []
    sp = EV / "sheets" / f"{name}.json"
    rp = EV / "results" / f"{name}.json"
    if not sp.exists():
        return [f"{name}: no such sheet"]
    if not rp.exists():
        return [f"{name}: missing result {rp.relative_to(ROOT)}"]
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
            errs.append(f"{name}: invalid cell {c}")
        if c in seen:
            errs.append(f"{name}: duplicate cell {c}")
        seen.add(c)
        if it.get("kind") not in KINDS:
            errs.append(f"{name}: cell {c} kind must be one of {sorted(KINDS)}")
        if it.get("confidence") not in CONFS:
            errs.append(f"{name}: cell {c} confidence must be high/medium/low")
        if not isinstance(it.get("event_hint"), str) or not it["event_hint"].strip():
            errs.append(f"{name}: cell {c} event_hint missing")
        if not isinstance(it.get("scene"), str) or not it["scene"].strip():
            errs.append(f"{name}: cell {c} scene missing")
    missing = set(cells) - seen
    if missing:
        errs.append(f"{name}: missing cells {sorted(missing, key=int)}")
    return errs


def main():
    ap = argparse.ArgumentParser(description="Validate event annotation worker outputs.")
    ap.add_argument("sheets", nargs="*", help="Sheet names (e.g. ev_0001) or pass --all")
    ap.add_argument("--all", action="store_true", help="Validate all non-pilot sheets")
    a = ap.parse_args()
    names = sorted(p.stem for p in (EV / "sheets").glob("*.json") if not p.stem.startswith("pilot")) if a.all else a.sheets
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
