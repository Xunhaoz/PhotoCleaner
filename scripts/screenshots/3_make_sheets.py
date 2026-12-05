"""Build numbered contact sheets from data/screenshots/thumbs.

uv run scripts/screenshots/3_make_sheets.py --pilot
uv run scripts/screenshots/3_make_sheets.py --per 12
uv run scripts/screenshots/3_make_sheets.py --per 4 --prefix low --uuids-file data/screenshots/recheck_uuids.json
"""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SS = ROOT / "data" / "screenshots"
SHEETS = SS / "sheets"
FONT_CANDIDATES = [
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
]

LAYOUT = {
    "portrait": {"cell": (360, 780), "cols": {4: 2, 8: 4, 12: 6}},
    "landscape": {"cell": (780, 400), "cols": {4: 2, 8: 2, 12: 3}},
}
GAP = 8


def get_font(size):
    for fp in FONT_CANDIDATES:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def orientation(it):
    return "landscape" if (it["width"] or 0) > (it["height"] or 0) else "portrait"


def render(items, group, per, name):
    cw, ch = LAYOUT[group]["cell"]
    cols = LAYOUT[group]["cols"][per]
    rows = -(-per // cols)
    W, H = cols * cw + (cols + 1) * GAP, rows * ch + (rows + 1) * GAP
    sheet = Image.new("RGB", (W, H), (40, 40, 40))
    draw = ImageDraw.Draw(sheet)
    font = get_font(64)
    small = get_font(30)
    cells = {}
    for i, it in enumerate(items):
        r, c = divmod(i, cols)
        x0, y0 = GAP + c * (cw + GAP), GAP + r * (ch + GAP)
        tp = SS / "thumbs" / f"{it['uuid']}.jpg"
        if tp.exists():
            with Image.open(tp) as im:
                im = im.convert("RGB")
                im.thumbnail((cw, ch), Image.LANCZOS)
                sheet.paste(im, (x0 + (cw - im.width) // 2, y0 + (ch - im.height) // 2))
        n = str(i + 1)
        draw.rectangle([x0, y0, x0 + 30 + 40 * len(n), y0 + 80], fill="white", outline="black", width=4)
        draw.text((x0 + 12, y0 + 6), n, fill="red", font=font)
        if it["is_video"]:
            draw.rectangle([x0, y0 + ch - 44, x0 + 200, y0 + ch], fill="black")
            draw.text((x0 + 8, y0 + ch - 40), "VIDEO", fill="yellow", font=small)
        cells[n] = it["uuid"]
    sheet.save(SHEETS / f"{name}.jpg", "JPEG", quality=88)
    (SHEETS / f"{name}.json").write_text(json.dumps(
        {"sheet": name, "group": group, "per": per, "cells": cells}, indent=1
    ))


def build(items, per, prefix, start=1):
    k = start
    names = []
    for group in ("portrait", "landscape"):
        g = [it for it in items if orientation(it) == group]
        for i in range(0, len(g), per):
            name = f"{prefix}_{k:04d}"
            render(g[i:i + per], group, per, name)
            names.append(name)
            k += 1
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=12, choices=(4, 8, 12))
    ap.add_argument("--prefix", default="sheet")
    ap.add_argument("--uuids-file")
    ap.add_argument("--pilot", action="store_true")
    a = ap.parse_args()
    SHEETS.mkdir(parents=True, exist_ok=True)
    items = json.loads((SS / "photos.json").read_text())
    if not items:
        print("0 items in photos.json; nothing to build")
        return

    if a.pilot:
        p = [it for it in items if orientation(it) == "portrait"] or items
        grp = orientation(p[0])
        mid = max(0, len(p) // 2 - 12)
        built = []
        for per, off in ((4, 0), (8, 4), (12, 12)):
            chunk = p[mid + off: mid + off + per]
            if chunk:
                name = f"pilot_{per:02d}"
                render(chunk, grp, per, name)
                built.append(name)
        print("pilot sheets written:", ", ".join(built))
        return

    if a.uuids_file:
        want = set(json.loads(Path(a.uuids_file).read_text()))
        items = [it for it in items if it["uuid"] in want]
    names = build(items, a.per, a.prefix)
    if not names:
        print("0 sheets built")
        return
    print(f"{len(names)} sheets: {names[0]} .. {names[-1]}")


if __name__ == "__main__":
    main()
