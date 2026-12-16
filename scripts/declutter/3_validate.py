"""Validate declutter vision annotation worker outputs.

Usage:
  uv run scripts/declutter/3_validate.py dc_0001 dc_0002 ...
  uv run scripts/declutter/3_validate.py --all
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("PHOTOCLEANER_DATA_DIR", str(ROOT / "data")))
DC = DATA_DIR / "declutter"

VERDICTS = {"delete_strong", "delete_likely", "borderline", "keep"}
BUCKETS = {
    "failed_blurry",
    "ephemeral_utility",
    "downloaded_irrelevant",
    "mundane_filler",
    "irrelevant_others",
    "keep_memory",
}
CONFS = {"high", "medium", "low"}


def check(name):
    errs = []
    sp = DC / "sheets" / f"{name}.json"
    rp = DC / "results" / f"{name}.json"
    if not sp.exists():
        return [f"{name}: no such sheet ({sp})"]
    if not rp.exists():
        return [f"{name}: missing result ({rp})"]
    try:
        sheet_data = json.loads(sp.read_text())
        cells = sheet_data["cells"]
    except Exception as e:
        return [f"{name}: invalid sheet JSON ({e})"]
    try:
        r = json.loads(rp.read_text())
    except Exception as e:
        return [f"{name}: invalid result JSON ({e})"]
    if not isinstance(r, dict):
        return [f"{name}: result root must be a JSON object"]
    if r.get("sheet") != name:
        errs.append(f"{name}: 'sheet' field must be '{name}' (got {r.get('sheet')!r})")

    items = r.get("items")
    if not isinstance(items, list):
        return errs + [f"{name}: 'items' must be a list"]

    seen = set()
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            errs.append(f"{name}: items[{idx}] must be an object")
            continue
        c = str(it.get("cell"))
        if c not in cells:
            errs.append(f"{name}: invalid cell {c}")
        if c in seen:
            errs.append(f"{name}: duplicate cell {c}")
        seen.add(c)

        verdict = it.get("verdict")
        bucket = it.get("bucket")
        mv = it.get("memory_value")
        conf = it.get("confidence")

        if verdict not in VERDICTS:
            errs.append(f"{name}: cell {c} verdict must be one of {sorted(VERDICTS)} (got {verdict!r})")
        if bucket not in BUCKETS:
            errs.append(f"{name}: cell {c} bucket must be one of {sorted(BUCKETS)} (got {bucket!r})")
        if not (isinstance(mv, int) and not isinstance(mv, bool) and 1 <= mv <= 5):
            errs.append(f"{name}: cell {c} memory_value must be int 1..5 (got {mv!r})")
        if conf not in CONFS:
            errs.append(f"{name}: cell {c} confidence must be high/medium/low (got {conf!r})")

        for field in ("sub_tag", "topic", "why"):
            val = it.get(field)
            if not isinstance(val, str) or not val.strip():
                errs.append(f"{name}: cell {c} {field} must be a non-empty string")

        # Consistency rules
        if bucket == "keep_memory" and verdict == "delete_strong":
            errs.append(f"{name}: cell {c} inconsistent: bucket='keep_memory' cannot have verdict='delete_strong'")
        if verdict == "delete_strong" and isinstance(mv, int) and not isinstance(mv, bool) and mv > 2:
            errs.append(f"{name}: cell {c} inconsistent: verdict='delete_strong' requires memory_value <= 2 (got {mv})")

    missing = set(cells) - seen
    if missing:
        errs.append(f"{name}: missing cells {sorted(missing, key=lambda x: int(x) if x.isdigit() else x)}")
    return errs


def main():
    ap = argparse.ArgumentParser(description="Validate declutter vision annotation worker outputs.")
    ap.add_argument("sheets", nargs="*", help="Sheet names (e.g. dc_0001) or pass --all")
    ap.add_argument("--all", action="store_true", help="Validate all non-pilot sheets")
    a = ap.parse_args()

    sheets_dir = DC / "sheets"
    if a.all:
        names = (
            sorted(p.stem for p in sheets_dir.glob("*.json") if not p.stem.startswith("pilot"))
            if sheets_dir.exists()
            else []
        )
    else:
        names = a.sheets

    if not names:
        print("No sheets to validate")
        return

    errs = [e for n in names for e in check(n)]
    if errs:
        print("\n".join(errs[:80]))
        print(f"FAIL: {len(errs)} problem(s)")
        sys.exit(1)
    print(f"OK: {len(names)} sheet(s) valid")


if __name__ == "__main__":
    main()
