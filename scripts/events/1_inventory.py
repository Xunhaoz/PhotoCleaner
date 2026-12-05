"""Inventory all non-screenshot photos & videos (ignoring existing albums) -> data/events/media.json."""
import argparse
import json
import os
from collections import Counter
from pathlib import Path

import osxphotos

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "data" / "events"
OUT = EV / "media.json"


def main():
    ap = argparse.ArgumentParser(description="Inventory non-screenshot photos & videos (ignoring existing albums).")
    ap.parse_args()
    EV.mkdir(parents=True, exist_ok=True)
    db = osxphotos.PhotosDB()
    items = []
    skipped_hidden = 0
    for p in db.photos(movies=True):
        if getattr(p, "screenshot", False) or getattr(p, "screen_recording", False):
            continue
        if p.hidden:
            skipped_hidden += 1
            continue
        derivs = [d for d in (p.path_derivatives or []) if os.path.exists(d)]
        orig = p.path if (p.path and os.path.exists(p.path)) else None
        country = city = place_name = None
        if p.place:
            place_name = p.place.name
            if p.place.names:
                if p.place.names.country:
                    country = p.place.names.country[0]
                if p.place.names.city:
                    city = p.place.names.city[0]
                elif p.place.names.area_of_interest:
                    city = p.place.names.area_of_interest[0]
        persons = [x for x in (p.persons or []) if x and x != "_UNKNOWN_"]
        labels = list(p.labels or [])[:8]
        cam = None
        if p.exif_info and (p.exif_info.camera_make or p.exif_info.camera_model):
            cam = f"{p.exif_info.camera_make or ''} {p.exif_info.camera_model or ''}".strip()

        items.append({
            "uuid": p.uuid,
            "filename": p.original_filename or p.filename,
            "taken_at": p.date.isoformat() if p.date else None,
            "size_bytes": p.original_filesize or 0,
            "width": p.width,
            "height": p.height,
            "is_video": bool(p.ismovie),
            "duration": round(p.exif_info.duration, 1) if (p.ismovie and p.exif_info and p.exif_info.duration) else None,
            "has_gps": p.latitude is not None and p.longitude is not None,
            "country": country,
            "city": city,
            "place_name": place_name,
            "persons": persons,
            "apple_labels": labels,
            "camera": cam,
            "original_local": orig,
            "derivatives": derivs,
        })

    items.sort(key=lambda x: (x["taken_at"] or "", x["uuid"]))
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1))

    n = len(items)
    vids = sum(i["is_video"] for i in items)
    no_prev = sum(1 for i in items if not i["derivatives"] and not i["original_local"])
    gps = sum(i["has_gps"] for i in items)
    years = Counter((i["taken_at"] or "????")[:4] for i in items)
    countries = Counter(i["country"] or "NoGPS" for i in items)
    print(f"total={n} photos={n - vids} videos={vids} skipped_hidden={skipped_hidden} no_preview={no_prev} gps={gps}")
    print("by year:", dict(sorted(years.items())))
    print("top countries:", countries.most_common(10))


if __name__ == "__main__":
    main()
