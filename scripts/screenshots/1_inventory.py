"""Inventory screenshots & screen recordings from Apple Photos -> data/screenshots/photos.json."""
import argparse
import json
import os
from collections import Counter
from pathlib import Path

import osxphotos

ROOT = Path(__file__).resolve().parents[2]
SS = ROOT / "data" / "screenshots"
OUT = SS / "photos.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-recordings", action="store_true", help="Exclude screen recordings")
    a = ap.parse_args()

    SS.mkdir(parents=True, exist_ok=True)
    db = osxphotos.PhotosDB()
    items = []
    skipped_hidden = 0
    for p in db.photos(movies=True):
        is_shot = bool(getattr(p, "screenshot", False))
        is_rec = bool(getattr(p, "screen_recording", False))
        if a.no_recordings:
            if not is_shot:
                continue
        elif not (is_shot or is_rec):
            continue
        if p.hidden:
            skipped_hidden += 1
            continue
        derivs = [d for d in (p.path_derivatives or []) if os.path.exists(d)]
        items.append({
            "uuid": p.uuid,
            "filename": p.original_filename or p.filename,
            "taken_at": p.date.isoformat() if p.date else None,
            "size_bytes": p.original_filesize or 0,
            "width": p.width,
            "height": p.height,
            "is_video": bool(p.ismovie),
            "kind": "screen_recording" if is_rec else "screenshot",
            "duration": round(p.exif_info.duration, 1) if (p.ismovie and p.exif_info and p.exif_info.duration) else None,
            "original_local": p.path if (p.path and os.path.exists(p.path)) else None,
            "derivatives": derivs,
        })

    items.sort(key=lambda x: (x["taken_at"] or "", x["uuid"]))
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1))

    n = len(items)
    vids = sum(i["is_video"] for i in items)
    size = sum(i["size_bytes"] for i in items)
    no_preview = sum(1 for i in items if not i["derivatives"] and not i["original_local"])
    years = Counter((i["taken_at"] or "????")[:4] for i in items)
    orient = Counter("landscape" if (i["width"] or 0) > (i["height"] or 0) else "portrait" for i in items)
    print(f"total={n} screenshots={n - vids} recordings={vids} skipped_hidden={skipped_hidden} size={size / 1e9:.2f}GB")
    print(f"no_local_preview={no_preview}  orientation={dict(orient)}")
    print("by year:", dict(sorted(years.items())))


if __name__ == "__main__":
    main()
