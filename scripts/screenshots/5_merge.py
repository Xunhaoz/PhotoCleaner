"""Merge screenshot worker results into data/screenshots/labels.json.

uv run scripts/screenshots/5_merge.py                 # merge sheet_* then low_* (re-checks override)
uv run scripts/screenshots/5_merge.py --check --stats # verify coverage & print per-app counts
uv run scripts/screenshots/5_merge.py --dump-recheck  # dump low/UNKNOWN/generic apps -> recheck_uuids.json
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SS = ROOT / "data" / "screenshots"
LABELS = SS / "labels.json"
APPS_CFG = ROOT / "config" / "apps.json"

GENERIC_APPS = {
    "Bank App", "Securities App", "Airline App", "Credit Card App",
    "Invoice App", "Game", "Notification", "UNKNOWN",
}

ALIASES = {
    "line": "LINE", "連我": "LINE", "instagram dm": "Instagram", "ig": "Instagram",
    "twitter": "X", "x (twitter)": "X", "google map": "Google Maps", "google 地圖": "Google Maps",
    "maps": "Apple Maps", "apple map": "Apple Maps", "youtube music": "YouTube Music",
    "chatgpt app": "ChatGPT", "imessage": "Messages", "訊息": "Messages", "lockscreen": "Lock Screen",
    "notification center": "Lock Screen", "springboard": "Home Screen", "unknown": "UNKNOWN",
    "fb": "Facebook", "facebook messenger": "Messenger", "街口支付": "JKOPAY", "jko pay": "JKOPAY",
    "photo": "Cropped Image / Meme", "pdf/document": "Cropped Document",
    "uber eats": "Uber Eats", "ubereats": "Uber Eats", "google chrome": "Chrome", "safari browser": "Safari",
}


def load_canon():
    canon_map = {}
    if APPS_CFG.exists():
        for v in json.loads(APPS_CFG.read_text()).values():
            if isinstance(v, list):
                for a in v:
                    canon_map[a.lower()] = a
    return canon_map


CANON = load_canon()


def canon(app):
    a = (app or "").strip()
    key = re.sub(r"\s+", " ", a.lower())
    return ALIASES.get(key) or CANON.get(key) or a or "UNKNOWN"


def merge():
    SS.mkdir(parents=True, exist_ok=True)
    old = json.loads(LABELS.read_text()) if LABELS.exists() else {}
    labels = {}
    for prefix in ("sheet", "low"):
        for rp in sorted((SS / "results").glob(f"{prefix}_*.json")):
            sp = SS / "sheets" / rp.name
            if not sp.exists():
                continue
            cells = json.loads(sp.read_text())["cells"]
            for it in json.loads(rp.read_text()).get("items", []):
                u = cells.get(str(it.get("cell")))
                if not u:
                    continue
                labels[u] = {
                    "app": canon(it.get("app")),
                    "confidence": it.get("confidence", "low"),
                    "what": it.get("what", ""),
                    "source": f"{rp.stem}#{it.get('cell')}",
                }
    for u, v in old.items():
        if v.get("manual") and u in labels:
            labels[u].update(app=v["app"], manual=True)
    LABELS.write_text(json.dumps(labels, ensure_ascii=False, indent=1))
    return labels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--dump-recheck", action="store_true")
    a = ap.parse_args()
    labels = merge()
    photos = json.loads((SS / "photos.json").read_text()) if (SS / "photos.json").exists() else []
    print(f"labeled {len(labels)}/{len(photos)}")
    if a.check:
        missing = [p["uuid"] for p in photos if p["uuid"] not in labels]
        print(f"missing: {len(missing)}", missing[:5])
    if a.stats:
        c = Counter(v["app"] for v in labels.values())
        conf = Counter(v["confidence"] for v in labels.values())
        print("confidence:", dict(conf))
        for app, n in c.most_common():
            print(f"{n:5d}  {app}")
    if a.dump_recheck:
        recheck = [u for u, v in labels.items() if v["confidence"] == "low" or v["app"] in GENERIC_APPS]
        out = SS / "recheck_uuids.json"
        out.write_text(json.dumps(recheck))
        print(f"recheck candidates: {len(recheck)} -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
