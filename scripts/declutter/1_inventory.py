"""Inventory Apple Photos / iCloud Photo Library metadata & people for declutter triage.

Outputs:
  <DATA_DIR>/declutter/media.json
  <DATA_DIR>/declutter/people.json

Usage:
  uv run scripts/declutter/1_inventory.py
  uv run scripts/declutter/1_inventory.py --include-screenshots --min-unnamed-faces 3
"""
import argparse
import json
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("PHOTOCLEANER_DATA_DIR", str(ROOT / "data")))
DC = DATA_DIR / "declutter"
EV = DATA_DIR / "events"


def _safe(fn, default=None):
    try:
        val = fn()
        return default if val is None else val
    except Exception:
        return default


def _round_num(val, ndigits=4):
    if val is None:
        return None
    try:
        return round(float(val), ndigits)
    except Exception:
        return None


def _clean_person_name(raw):
    if not raw:
        return None
    s = str(raw).strip()
    if not s or s == "_UNKNOWN_":
        return None
    return s


def _extract_scores(photo):
    sc = _safe(lambda: photo.score)
    if sc is None:
        return {}
    mapping = {
        "overall": "overall",
        "curation": "curation",
        "failure": "failure",
        "noise": "noise",
        "low_light": "low_light",
        "sharply_focused": "sharply_focused_subject",
        "well_framed": "well_framed_subject",
        "pleasant_composition": "pleasant_composition",
        "intrusive_object": "intrusive_object_presence",
    }
    out = {}
    for dst_key, src_attr in mapping.items():
        val = _safe(lambda attr=src_attr: getattr(sc, attr, None))
        r = _round_num(val, 4)
        if r is not None:
            out[dst_key] = r
    return out


def _extract_burst_group(photo, is_burst):
    if not is_burst:
        return None
    uuids = {photo.uuid}
    for bp in _safe(lambda: photo.burst_photos, []) or []:
        bu = _safe(lambda b=bp: b.uuid)
        if bu:
            uuids.add(bu)
    if not uuids:
        return None
    return f"burst_{sorted(uuids)[0]}"


def main():
    ap = argparse.ArgumentParser(description="Inventory Apple Photos items and face clusters for declutter.")
    ap.add_argument(
        "--include-screenshots",
        action="store_true",
        help="Include screenshots and screen recordings (excluded by default).",
    )
    ap.add_argument(
        "--min-unnamed-faces",
        type=int,
        default=3,
        help="Minimum photo count for unnamed recurring face clusters in people.json (default: 3).",
    )
    args = ap.parse_args()

    import osxphotos

    DC.mkdir(parents=True, exist_ok=True)
    db = osxphotos.PhotosDB()

    items = []
    skipped_hidden = 0
    skipped_trash = 0
    skipped_screenshots = 0

    # Track person stats across all included items to build people.json
    # person_uuid -> dict(name, is_named, is_pet, photo_uuids, key_candidates, db_key_photo_uuid)
    people_acc = {}

    def _ensure_person(puuid, name, is_pet, db_key_uuid=None):
        rec = people_acc.get(puuid)
        if rec is None:
            rec = {
                "person_uuid": puuid,
                "name": name,
                "is_named": bool(name),
                "is_pet": bool(is_pet),
                "photo_uuids": set(),
                "best_face": None,  # (quality, photo_uuid, box)
                "face_boxes": {},  # photo_uuid -> box
                "db_key_photo_uuid": db_key_uuid,
            }
            people_acc[puuid] = rec
        else:
            if name and not rec["name"]:
                rec["name"] = name
                rec["is_named"] = True
            if is_pet:
                rec["is_pet"] = True
            if db_key_uuid and not rec["db_key_photo_uuid"]:
                rec["db_key_photo_uuid"] = db_key_uuid
        return rec

    for p in db.photos(movies=True):
        if bool(_safe(lambda: p.hidden, False)):
            skipped_hidden += 1
            continue
        if bool(_safe(lambda: p.intrash, False)):
            skipped_trash += 1
            continue

        is_screenshot = bool(
            _safe(lambda: p.screenshot, False) or _safe(lambda: p.screen_recording, False)
        )
        if is_screenshot and not args.include_screenshots:
            skipped_screenshots += 1
            continue

        derivs = [d for d in (_safe(lambda: p.path_derivatives, []) or []) if d and os.path.exists(d)]
        raw_path = _safe(lambda: p.path)
        orig = raw_path if (raw_path and os.path.exists(raw_path)) else None

        country = city = place_name = None
        place = _safe(lambda: p.place)
        if place is not None:
            place_name = _safe(lambda: place.name)
            pnames = _safe(lambda: place.names)
            if pnames is not None:
                c_list = _safe(lambda: pnames.country)
                if c_list:
                    country = c_list[0]
                city_list = _safe(lambda: pnames.city)
                aoi_list = _safe(lambda: pnames.area_of_interest)
                if city_list:
                    city = city_list[0]
                elif aoi_list:
                    city = aoi_list[0]

        exif = _safe(lambda: p.exif_info)
        cam = None
        if exif is not None:
            mk = _safe(lambda: exif.camera_make, "") or ""
            md = _safe(lambda: exif.camera_model, "") or ""
            joined = f"{mk} {md}".strip()
            if joined:
                cam = joined
        has_exif_camera = bool(cam)

        imp = _safe(lambda: p.imported_by, (None, None))
        if isinstance(imp, (tuple, list)) and len(imp) >= 2:
            imported_by_app, imported_by_bundle = imp[0], imp[1]
        else:
            imported_by_app, imported_by_bundle = None, None

        is_video = bool(_safe(lambda: p.ismovie, False))
        dur = None
        if is_video and exif is not None:
            dur = _round_num(_safe(lambda: exif.duration), 1)

        is_burst = bool(_safe(lambda: p.burst, False))
        burst_key = bool(_safe(lambda: p.burst_key, False))
        burst_selected = bool(_safe(lambda: p.burst_selected, False))
        burst_uuid_group = _extract_burst_group(p, is_burst)

        faces_meta = []
        person_uuids = []
        person_names = []
        seen_puuids = set()
        seen_pnames = set()

        for f in _safe(lambda: p.face_info, []) or []:
            pi = _safe(lambda fi=f: fi.person_info)
            puuid = _safe(lambda person=pi: person.uuid) if pi is not None else None
            name = _clean_person_name(
                (_safe(lambda person=pi: person.name) if pi is not None else None)
                or _safe(lambda fi=f: fi.name)
            )
            is_pet = bool(_safe(lambda fi=f: fi.is_pet, False))
            quality = _round_num(_safe(lambda fi=f: fi.quality), 4)
            has_smile = bool(_safe(lambda fi=f: fi.has_smile, False))
            eye_state = _safe(lambda fi=f: fi.eye_state)
            cx = _round_num(_safe(lambda fi=f: fi.center_x), 5)
            cy = _round_num(_safe(lambda fi=f: fi.center_y), 5)
            fsize = _round_num(_safe(lambda fi=f: fi.size), 5)

            faces_meta.append({
                "person_uuid": puuid,
                "name": name,
                "quality": quality,
                "has_smile": has_smile,
                "eye_state": eye_state,
                "is_pet": is_pet,
                "cx": cx,
                "cy": cy,
                "size": fsize,
            })

            if puuid:
                if puuid not in seen_puuids:
                    seen_puuids.add(puuid)
                    person_uuids.append(puuid)
                kp = _safe(lambda person=pi: person.keyphoto) if pi is not None else None
                kp_uuid = _safe(lambda k=kp: k.uuid) if kp is not None else None
                rec = _ensure_person(puuid, name, is_pet, db_key_uuid=kp_uuid)
                rec["photo_uuids"].add(p.uuid)
                box = {"cx": cx, "cy": cy, "size": fsize} if (cx is not None and cy is not None and fsize) else None
                if box is not None and p.uuid not in rec["face_boxes"]:
                    rec["face_boxes"][p.uuid] = box
                q_val = quality if quality is not None else -1.0
                if rec["best_face"] is None or q_val > rec["best_face"][0]:
                    rec["best_face"] = (q_val, p.uuid, box)

            if name and name not in seen_pnames:
                seen_pnames.add(name)
                person_names.append(name)

        for pi in _safe(lambda: p.person_info, []) or []:
            puuid = _safe(lambda person=pi: person.uuid)
            name = _clean_person_name(_safe(lambda person=pi: person.name))
            if puuid and puuid not in seen_puuids:
                seen_puuids.add(puuid)
                person_uuids.append(puuid)
                kp = _safe(lambda person=pi: person.keyphoto)
                kp_uuid = _safe(lambda k=kp: k.uuid) if kp is not None else None
                rec = _ensure_person(puuid, name, False, db_key_uuid=kp_uuid)
                rec["photo_uuids"].add(p.uuid)
            if name and name not in seen_pnames:
                seen_pnames.add(name)
                person_names.append(name)

        face_count = sum(1 for fm in faces_meta if not fm["is_pet"])
        pet_count = sum(1 for fm in faces_meta if fm["is_pet"])

        albums = [a for a in (_safe(lambda: p.albums, []) or []) if a]
        labels = list(_safe(lambda: p.labels, []) or [])[:12]
        apple_duplicates = sorted({
            d.uuid
            for d in (_safe(lambda: p.duplicates, []) or [])
            if d is not None and _safe(lambda x=d: x.uuid) and d.uuid != p.uuid
        })

        lat = _safe(lambda: p.latitude)
        lon = _safe(lambda: p.longitude)
        pdate = _safe(lambda: p.date)

        items.append({
            "uuid": p.uuid,
            "filename": _safe(lambda: p.original_filename) or _safe(lambda: p.filename) or "",
            "taken_at": pdate.isoformat() if pdate else None,
            "size_bytes": int(_safe(lambda: p.original_filesize, 0) or 0),
            "width": int(_safe(lambda: p.width, 0) or 0),
            "height": int(_safe(lambda: p.height, 0) or 0),
            "is_video": is_video,
            "duration": dur,
            "is_screenshot": is_screenshot,
            "has_gps": lat is not None and lon is not None,
            "country": country,
            "city": city,
            "place_name": place_name,
            "camera": cam,
            "has_exif_camera": has_exif_camera,
            "imported_by_app": imported_by_app,
            "imported_by_bundle": imported_by_bundle,
            "favorite": bool(_safe(lambda: p.favorite, False)),
            "has_adjustments": bool(_safe(lambda: p.hasadjustments, False)),
            "albums": albums,
            "shared": bool(_safe(lambda: p.shared, False)),
            "syndicated": bool(_safe(lambda: p.syndicated, False)),
            "selfie": bool(_safe(lambda: p.selfie, False)),
            "portrait": bool(_safe(lambda: p.portrait, False)),
            "live_photo": bool(_safe(lambda: p.live_photo, False)),
            "burst": is_burst,
            "burst_key": burst_key,
            "burst_selected": burst_selected,
            "burst_uuid_group": burst_uuid_group,
            "person_uuids": person_uuids,
            "person_names": person_names,
            "face_count": face_count,
            "pet_count": pet_count,
            "faces_meta": faces_meta,
            "apple_scores": _extract_scores(p),
            "apple_labels": labels,
            "apple_duplicates": apple_duplicates,
            "original_local": orig,
            "derivatives": derivs,
        })

    items.sort(key=lambda x: (x["taken_at"] or "", x["uuid"]))
    included_uuids = {it["uuid"] for it in items}

    named_people = []
    unnamed_people = []
    for rec in people_acc.values():
        cnt = len(rec["photo_uuids"])
        if cnt == 0:
            continue
        if rec["is_named"]:
            named_people.append((cnt, rec))
        elif cnt >= args.min_unnamed_faces:
            unnamed_people.append((cnt, rec))

    named_people.sort(key=lambda kv: (-kv[0], kv[1]["name"] or "", kv[1]["person_uuid"]))
    unnamed_people.sort(key=lambda kv: (-kv[0], kv[1]["person_uuid"]))

    def _pick_key(rec):
        db_k = rec["db_key_photo_uuid"]
        if db_k and db_k in included_uuids and db_k in rec["face_boxes"]:
            return db_k, rec["face_boxes"][db_k]
        if rec["best_face"] is not None:
            _, best_u, best_box = rec["best_face"]
            return best_u, best_box
        if db_k and db_k in included_uuids:
            return db_k, None
        first_u = sorted(rec["photo_uuids"])[0]
        return first_u, rec["face_boxes"].get(first_u)

    people_out = []
    for cnt, rec in named_people:
        k_uuid, k_box = _pick_key(rec)
        people_out.append({
            "person_uuid": rec["person_uuid"],
            "name": rec["name"],
            "is_named": True,
            "is_pet": rec["is_pet"],
            "photo_count": cnt,
            "key_photo_uuid": k_uuid,
            "key_face_box": k_box,
        })

    for idx, (cnt, rec) in enumerate(unnamed_people, 1):
        k_uuid, k_box = _pick_key(rec)
        people_out.append({
            "person_uuid": rec["person_uuid"],
            "name": f"未命名人物 #{idx}",
            "is_named": False,
            "is_pet": rec["is_pet"],
            "photo_count": cnt,
            "key_photo_uuid": k_uuid,
            "key_face_box": k_box,
        })

    (DC / "media.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
    (DC / "people.json").write_text(json.dumps(people_out, ensure_ascii=False, indent=1))

    n = len(items)
    vids = sum(1 for i in items if i["is_video"])
    total_gb = sum(i["size_bytes"] for i in items) / (1024 ** 3)
    no_exif = sum(1 for i in items if not i["has_exif_camera"])
    favs = sum(1 for i in items if i["favorite"])
    bursts = sum(1 for i in items if i["burst"])
    no_prev = sum(1 for i in items if not i["derivatives"] and not i["original_local"])
    years = Counter((i["taken_at"] or "????")[:4] for i in items)
    print(
        f"total={n} photos={n - vids} videos={vids} size={total_gb:.2f}GB "
        f"fav={favs} burst={bursts} no_exif={no_exif} no_preview={no_prev}"
    )
    print(
        f"skipped: hidden={skipped_hidden} intrash={skipped_trash} screenshots={skipped_screenshots}; "
        f"people={len(people_out)} (named={len(named_people)}, unnamed>={args.min_unnamed_faces}={len(unnamed_people)})"
    )
    print("by year:", dict(sorted(years.items())))


if __name__ == "__main__":
    main()
