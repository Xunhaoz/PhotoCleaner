"""Generate local preview thumbnails and chronological contact sheets for event analysis.

uv run scripts/events/2_thumbs_sheets.py --thumbs
uv run scripts/events/2_thumbs_sheets.py --pilot
uv run scripts/events/2_thumbs_sheets.py --per 16
uv run scripts/events/2_thumbs_sheets.py --per 4 --prefix recheck --uuids-file data/events/recheck_uuids.json
"""
import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "data" / "events"
THUMBS = EV / "thumbs"
THUMBS_S = THUMBS / "s"
SHEETS = EV / "sheets"

FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def get_font(size):
    for fp in FONT_CANDIDATES:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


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


def make_thumb(item):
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
        for path, side, q in ((big, 1200, 84), (small, 400, 80)):
            c = im.copy()
            c.thumbnail((side, side), Image.LANCZOS)
            c.save(path, "JPEG", quality=q)
        return None
    except Exception as e:
        return f"{item['uuid']}:{e}"


def infer_home_country(items):
    c = Counter(it["country"] for it in items if it.get("country"))
    return c.most_common(1)[0][0] if c else None


def short_place(it, home_country):
    if it.get("city") and it.get("country") and it["country"] != home_country:
        return f"{it['country'][:10]}/{it['city'][:12]}"
    if it.get("city"):
        return it["city"][:16]
    if it.get("country"):
        return it["country"][:16]
    return "NoGPS"


def render_sheet(items, per, name, home_country):
    if per == 4:
        cols, cw, ch, bar = 2, 620, 620, 44
    elif per == 12:
        cols, cw, ch, bar = 4, 420, 420, 36
    else:  # 16
        cols, cw, ch, bar = 4, 400, 400, 36
    rows = -(-per // cols)
    gap = 8
    cell_h = ch + bar
    W = cols * cw + (cols + 1) * gap
    H = rows * cell_h + (rows + 1) * gap

    sheet = Image.new("RGB", (W, H), (28, 28, 30))
    draw = ImageDraw.Draw(sheet)
    f_num = get_font(24 if per >= 12 else 30)
    f_meta = get_font(16 if per >= 12 else 22)
    f_vid = get_font(18 if per >= 12 else 24)

    cells_meta = {}
    for i, it in enumerate(items):
        r, c = divmod(i, cols)
        x0 = gap + c * (cw + gap)
        y0 = gap + r * (cell_h + gap)
        n = str(i + 1)

        draw.rectangle([x0, y0, x0 + cw, y0 + bar], fill=(18, 18, 20))
        nw = 44 if len(n) == 1 else 56
        draw.rectangle([x0, y0, x0 + nw, y0 + bar], fill=(235, 64, 52))
        draw.text((x0 + 10, y0 + 3), n, fill="white", font=f_num)

        dt = (it.get("taken_at") or "????-??-??")[:10]
        pl = short_place(it, home_country)
        draw.text((x0 + nw + 8, y0 + 7), f"{dt} · {pl}", fill=(235, 235, 240), font=f_meta)

        ix0, iy0 = x0, y0 + bar
        draw.rectangle([ix0, iy0, ix0 + cw, iy0 + ch], fill=(44, 44, 48))
        tp = THUMBS / f"{it['uuid']}.jpg"
        if tp.exists():
            with Image.open(tp) as im:
                im = im.convert("RGB")
                im.thumbnail((cw, ch), Image.LANCZOS)
                sheet.paste(im, (ix0 + (cw - im.width) // 2, iy0 + (ch - im.height) // 2))

        if it["is_video"]:
            dur = f" {int(it['duration'])}s" if it.get("duration") else ""
            vw = 105 if dur else 75
            draw.rectangle([ix0 + cw - vw, iy0 + ch - 30, ix0 + cw, iy0 + ch], fill=(0, 0, 0))
            draw.text((ix0 + cw - vw + 6, iy0 + ch - 27), f"VID{dur}", fill=(255, 214, 10), font=f_vid)

        cells_meta[n] = {
            "uuid": it["uuid"],
            "taken_at": it.get("taken_at"),
            "country": it.get("country"),
            "city": it.get("city"),
            "place_name": it.get("place_name"),
            "is_video": it["is_video"],
            "persons": it.get("persons") or [],
            "apple_labels": (it.get("apple_labels") or [])[:5],
        }

    sheet.save(SHEETS / f"{name}.jpg", "JPEG", quality=85)
    (SHEETS / f"{name}.json").write_text(json.dumps(
        {"sheet": name, "per": per, "cells": cells_meta}, ensure_ascii=False, indent=1
    ))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thumbs", action="store_true")
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--per", type=int, default=16, choices=(4, 12, 16))
    ap.add_argument("--prefix", default="ev")
    ap.add_argument("--uuids-file")
    a = ap.parse_args()

    THUMBS_S.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)
    items = json.loads((EV / "media.json").read_text())
    if not items:
        print("0 items in media.json")
        return
    home_country = infer_home_country(items)

    if a.thumbs:
        with ThreadPoolExecutor(8) as ex:
            failed = [x for x in ex.map(make_thumb, items) if x]
        print(f"thumbs done {len(items) - len(failed)}/{len(items)}; failed={failed[:10]}")
        if not a.pilot and not a.uuids_file:
            return

    if a.pilot:
        i1 = int(len(items) * 0.45)
        i2 = int(len(items) * 0.80)
        built = []
        for name, sl, per in (
            ("pilot_12", items[i1:i1 + 12], 12),
            ("pilot_16a", items[i1:i1 + 16], 16),
            ("pilot_16b", items[i2:i2 + 16], 16),
        ):
            if sl:
                render_sheet(sl, per, name, home_country)
                built.append(name)
        print("pilot sheets written:", ", ".join(built))
        return

    if a.uuids_file:
        want = set(json.loads(Path(a.uuids_file).read_text()))
        items = [it for it in items if it["uuid"] in want]

    names = []
    for k, i in enumerate(range(0, len(items), a.per), 1):
        name = f"{a.prefix}_{k:04d}"
        render_sheet(items[i:i + a.per], a.per, name, home_country)
        names.append(name)
    if not names:
        print("0 sheets built")
        return
    print(f"{len(names)} sheets built: {names[0]} .. {names[-1]} (home_country={home_country})")


if __name__ == "__main__":
    main()
