"""Create local preview copies from Apple Photos derivatives (no iCloud originals downloaded).
data/screenshots/thumbs/<uuid>.jpg   long side <= 1280  (sheets & lightbox)
data/screenshots/thumbs/s/<uuid>.jpg long side <= 400   (web grid)
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
SS = ROOT / "data" / "screenshots"
THUMBS = SS / "thumbs"
THUMBS_S = THUMBS / "s"


def best_src(item):
    cands = list(item.get("derivatives") or [])
    if item.get("original_local") and not item["is_video"]:
        cands.append(item["original_local"])
    best, area = None, -1
    for p in cands:
        try:
            with Image.open(p) as im:
                a = im.size[0] * im.size[1]
            if a > area:
                best, area = p, a
        except Exception:
            pass
    return best


def work(item):
    big = THUMBS / f"{item['uuid']}.jpg"
    small = THUMBS_S / f"{item['uuid']}.jpg"
    if big.exists() and small.exists():
        return None
    src = best_src(item)
    if not src:
        return item["uuid"]
    try:
        with Image.open(src) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
        for path, side in ((big, 1280), (small, 400)):
            c = im.copy()
            c.thumbnail((side, side), Image.LANCZOS)
            c.save(path, "JPEG", quality=85)
        return None
    except Exception as e:
        return f"{item['uuid']}:{e}"


def main():
    ap = argparse.ArgumentParser(description="Create local preview thumbnails for screenshots.")
    ap.parse_args()
    THUMBS_S.mkdir(parents=True, exist_ok=True)
    items = json.loads((SS / "photos.json").read_text())
    with ThreadPoolExecutor(8) as ex:
        failed = [u for u in ex.map(work, items) if u]
    print(f"done {len(items) - len(failed)}/{len(items)}; failed={failed[:10]}")


if __name__ == "__main__":
    main()
