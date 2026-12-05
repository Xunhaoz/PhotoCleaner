"""PhotoCleaner local web app:
  /        -> Screenshot cleanup by app
  /events  -> Event album curation & PhotoKit writeback

Run: uv run app.py   ->  http://localhost:8765
"""
import json
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SS = DATA / "screenshots"
EV = DATA / "events"
LOCK = threading.Lock()
app = FastAPI()

_CACHE: dict[str, tuple[float, Any]] = {}


def load(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def load_cached(path: Path, default):
    key = str(path)
    if not path.exists():
        _CACHE.pop(key, None)
        return default
    mt = path.stat().st_mtime
    hit = _CACHE.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    val = json.loads(path.read_text())
    _CACHE[key] = (mt, val)
    return val


def save(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1))


def run_helper(payload: Any, timeout: int = 900) -> dict:
    helper = ROOT / "bin" / "PhotoCleanerHelper.app"
    if not helper.exists():
        return {"ok": False, "error": "bin/PhotoCleanerHelper.app not found — run ./build_helper.sh first."}
    tmp = Path(tempfile.mkdtemp(prefix="photocleaner_"))
    req, out = tmp / "request.json", tmp / "result.json"
    req.write_text(json.dumps(payload, ensure_ascii=False))
    r = subprocess.run(
        ["open", "-W", "-n", str(helper), "--args", str(req), str(out)],
        capture_output=True, text=True, timeout=timeout,
    )
    try:
        return json.loads(out.read_text())
    except Exception:
        return {"ok": False, "error": (r.stderr or r.stdout or "helper produced no result").strip()[:500]}


# ======================== SCREENSHOTS (Stage 1) ========================
def get_ss_photos() -> dict[str, dict]:
    return {p["uuid"]: p for p in load_cached(SS / "photos.json", [])}


def ss_deleted_set():
    return {d["uuid"] for d in load(SS / "deleted_log.json", [])}


def ss_items():
    photos_map = get_ss_photos()
    labels, gone = load(SS / "labels.json", {}), ss_deleted_set()
    for u, p in photos_map.items():
        if u in gone:
            continue
        lab = labels.get(u, {"app": "未分類", "confidence": "low", "what": ""})
        yield {
            "uuid": u, "app": lab["app"], "confidence": lab["confidence"], "what": lab.get("what", ""),
            "taken_at": p["taken_at"], "size": p["size_bytes"], "video": p["is_video"],
            "w": p["width"], "h": p["height"], "filename": p["filename"],
        }


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/apps")
def apps():
    agg = defaultdict(lambda: {"count": 0, "bytes": 0})
    total = {"count": 0, "bytes": 0}
    for it in ss_items():
        a = agg[it["app"]]
        a["count"] += 1
        a["bytes"] += it["size"]
        total["count"] += 1
        total["bytes"] += it["size"]
    rows = [{"app": k, **v} for k, v in agg.items()]
    rows.sort(key=lambda r: (r["app"] == "UNKNOWN", -r["count"]))
    return {"total": total, "apps": rows, "deleted": len(ss_deleted_set())}


@app.get("/api/photos")
def photos(app: str):
    rows = [it for it in ss_items() if it["app"] == app] if app != "__ALL__" else list(ss_items())
    rows.sort(key=lambda r: r["taken_at"] or "", reverse=True)
    return rows


@app.get("/thumb/{size}/{uuid}")
def thumb(size: str, uuid: str):
    if uuid not in get_ss_photos():
        raise HTTPException(404)
    p = SS / "thumbs" / ("s" if size == "s" else "") / f"{uuid}.jpg"
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


class Uuids(BaseModel):
    uuids: list[str]


class Move(Uuids):
    app: str


@app.post("/api/delete")
def delete(req: Uuids):
    photos_map = get_ss_photos()
    uuids = [u for u in req.uuids if u in photos_map]
    if not uuids:
        raise HTTPException(400, "no valid uuids")
    res = run_helper(uuids)
    if res.get("ok"):
        done = set(res.get("deleted", uuids))
        labels = load(SS / "labels.json", {})
        now = datetime.now().isoformat(timespec="seconds")
        with LOCK:
            log = load(SS / "deleted_log.json", [])
            for u in done:
                log.append({
                    "uuid": u, "filename": photos_map[u]["filename"],
                    "app": labels.get(u, {}).get("app"),
                    "size_bytes": photos_map[u]["size_bytes"], "deleted_at": now,
                })
            save(SS / "deleted_log.json", log)
        res["deleted_count"] = len(done)
    return res


@app.post("/api/move")
def move(req: Move):
    photos_map = get_ss_photos()
    with LOCK:
        labels = load(SS / "labels.json", {})
        for u in req.uuids:
            if u in photos_map:
                labels.setdefault(u, {"confidence": "high", "what": ""})
                labels[u].update(app=req.app.strip() or "UNKNOWN", manual=True)
        save(SS / "labels.json", labels)
    return {"ok": True}


# ======================== EVENT ALBUMS (Stage 2) ========================
def get_ev_state():
    media_list = load_cached(EV / "media.json", [])
    media_map = {m["uuid"]: m for m in media_list}
    ann = load_cached(EV / "annotations.json", {})
    c = Counter(m["country"] for m in media_list if m.get("country"))
    home = c.most_common(1)[0][0] if c else None
    return media_list, media_map, ann, home


def ev_deleted_set():
    return {d["uuid"] for d in load(EV / "deleted_log.json", [])}


def load_proposal():
    return load(EV / "proposal.json", {"root_folder": "✨ 活動整理", "folders": []})


def save_proposal(prop):
    save(EV / "proposal.json", prop)


def find_album(prop, album_id):
    for f in prop["folders"]:
        for a in f["albums"]:
            if a["id"] == album_id:
                return f, a
    return None, None


def enrich_item(u, media_map, ann, home_country, tag="core"):
    m = media_map[u]
    a = ann.get(u, {"kind": "unclear", "event_hint": "", "scene": "", "confidence": "low"})
    place = ""
    if m.get("country") and m["country"] != home_country:
        place = f"{m['country']}" + (f"/{m['city']}" if m.get("city") else "")
    elif m.get("city"):
        place = m["city"]
    elif m.get("country"):
        place = m["country"]
    return {
        "uuid": u,
        "tag": tag,
        "taken_at": m.get("taken_at"),
        "size": m.get("size_bytes", 0),
        "video": m.get("is_video", False),
        "duration": m.get("duration"),
        "w": m.get("width"),
        "h": m.get("height"),
        "has_gps": m.get("has_gps", False),
        "place": place,
        "filename": m.get("filename"),
        "kind": a.get("kind"),
        "event_hint": a.get("event_hint", ""),
        "scene": a.get("scene", ""),
        "confidence": a.get("confidence", "high"),
    }


@app.get("/events")
def events_page():
    return FileResponse(ROOT / "static" / "events.html")


@app.get("/evthumb/{size}/{uuid}")
def evthumb(size: str, uuid: str):
    _, media_map, _, _ = get_ev_state()
    if uuid not in media_map:
        raise HTTPException(404)
    p = EV / "thumbs" / ("s" if size == "s" else "") / f"{uuid}.jpg"
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


@app.get("/api/events/proposal")
def api_events_proposal():
    _, media_map, _, _ = get_ev_state()
    prop = load_proposal()
    gone = ev_deleted_set()
    applied_log = load(EV / "applied_log.json", [])
    applied_albums = {
        (entry.get("folder", ""), entry.get("album", ""))
        for run in applied_log if run.get("ok")
        for entry in run.get("albums", [])
    }

    assigned = set()
    approved_uuids = set()
    approved_folders = 0
    approved_albums = 0
    total_albums = 0

    out_folders = []
    for f in prop["folders"]:
        out_albums = []
        f_has_approved = False
        for a in f["albums"]:
            valid_items = [it for it in a["items"] if it["uuid"] in media_map and it["uuid"] not in gone]
            total_albums += 1
            for it in valid_items:
                assigned.add(it["uuid"])
            if a.get("approved", True) and valid_items:
                approved_albums += 1
                f_has_approved = True
                for it in valid_items:
                    approved_uuids.add(it["uuid"])
            dates = sorted(media_map[it["uuid"]]["taken_at"][:10] for it in valid_items if media_map[it["uuid"]].get("taken_at"))
            out_albums.append({
                "id": a["id"],
                "name": a["name"],
                "approved": bool(a.get("approved", True)),
                "reason": a.get("reason", ""),
                "count": len(valid_items),
                "video_count": sum(1 for it in valid_items if media_map[it["uuid"]]["is_video"]),
                "rescued_count": sum(1 for it in valid_items if it.get("tag") == "rescued_nogps"),
                "low_count": sum(1 for it in valid_items if it.get("tag") == "low_conf"),
                "date_range": [dates[0], dates[-1]] if dates else [None, None],
                "cover": valid_items[0]["uuid"] if valid_items else None,
                "applied": (f["name"], a["name"]) in applied_albums,
            })
        if f_has_approved:
            approved_folders += 1
        out_folders.append({"id": f["id"], "name": f["name"], "albums": out_albums})

    active_total = sum(1 for u in media_map if u not in gone)
    return {
        "root_folder": prop.get("root_folder", ""),
        "folders": out_folders,
        "stats": {
            "total_media": active_total,
            "assigned": len(assigned),
            "unassigned": active_total - len(assigned),
            "total_folders": len(out_folders),
            "total_albums": total_albums,
            "approved_folders": approved_folders,
            "approved_albums": approved_albums,
            "approved_items": len(approved_uuids),
            "deleted": len(gone),
        },
    }


@app.get("/api/events/album/{album_id}")
def api_events_album(album_id: str, include_utility: bool = False):
    media_list, media_map, ann, home = get_ev_state()
    prop = load_proposal()
    gone = ev_deleted_set()
    folder, alb = find_album(prop, album_id)
    if not alb:
        raise HTTPException(404, "album not found")

    all_assigned = {it["uuid"] for f in prop["folders"] for a in f["albums"] for it in a["items"]}
    album_items = [
        enrich_item(it["uuid"], media_map, ann, home, it.get("tag", "core"))
        for it in alb["items"]
        if it["uuid"] in media_map and it["uuid"] not in gone
    ]
    album_items.sort(key=lambda x: x["taken_at"] or "")

    nearby = []
    dates = [x["taken_at"][:10] for x in album_items if x.get("taken_at") and x["tag"] != "rescued_nogps"]
    if not dates:
        dates = [x["taken_at"][:10] for x in album_items if x.get("taken_at")]
    if dates:
        d_lo = (datetime.fromisoformat(min(dates)).date() - timedelta(days=2)).isoformat()
        d_hi = (datetime.fromisoformat(max(dates)).date() + timedelta(days=2)).isoformat()
        span_days = (datetime.fromisoformat(d_hi).date() - datetime.fromisoformat(d_lo).date()).days
        if span_days <= 75:
            for m in media_list:
                u = m["uuid"]
                if u in all_assigned or u in gone:
                    continue
                dt = (m.get("taken_at") or "")[:10]
                if d_lo <= dt <= d_hi:
                    a = ann.get(u, {})
                    if not include_utility and a.get("kind") == "utility":
                        continue
                    nearby.append(enrich_item(u, media_map, ann, home, "nearby"))
            nearby = nearby[:150]

    return {
        "folder": {"id": folder["id"], "name": folder["name"]},
        "album": {
            "id": alb["id"],
            "name": alb["name"],
            "approved": bool(alb.get("approved", True)),
            "reason": alb.get("reason", ""),
        },
        "items": album_items,
        "nearby": nearby,
    }


@app.get("/api/events/unassigned")
def api_events_unassigned(kind: str = "", year: str = "", q: str = "", limit: int = 400):
    media_list, media_map, ann, home = get_ev_state()
    prop = load_proposal()
    gone = ev_deleted_set()
    assigned = {it["uuid"] for f in prop["folders"] for a in f["albums"] for it in a["items"]}
    ql = q.strip().lower()

    by_kind = Counter()
    by_year = Counter()
    rows = []
    for m in reversed(media_list):
        u = m["uuid"]
        if u in assigned or u in gone:
            continue
        a = ann.get(u, {"kind": "unclear", "event_hint": "", "scene": "", "confidence": "low"})
        by_kind[a["kind"]] += 1
        yr = (m.get("taken_at") or "????")[:4]
        by_year[yr] += 1
        if kind and a["kind"] != kind:
            continue
        if year and yr != year:
            continue
        if ql:
            hay = f"{a.get('event_hint','')} {a.get('scene','')} {m.get('city') or ''} {m.get('country') or ''} {m.get('filename') or ''}".lower()
            if ql not in hay:
                continue
        rows.append(enrich_item(u, media_map, ann, home, "unassigned"))

    return {
        "total_matched": len(rows),
        "by_kind": dict(by_kind),
        "by_year": dict(sorted(by_year.items(), reverse=True)),
        "items": rows[:limit],
    }


class ProposalAction(BaseModel):
    action: str
    folder_id: str | None = None
    album_id: str | None = None
    target_album_id: str | None = None
    name: str | None = None
    approved: bool | None = None
    root_folder: str | None = None
    uuids: list[str] | None = None


@app.post("/api/events/proposal/action")
def api_events_action(req: ProposalAction):
    _, media_map, _, _ = get_ev_state()
    with LOCK:
        prop = load_proposal()
        act = req.action

        if act == "set_root_folder":
            prop["root_folder"] = (req.root_folder or "").strip()

        elif act == "toggle_album":
            _, alb = find_album(prop, req.album_id)
            if not alb:
                raise HTTPException(404, "album not found")
            alb["approved"] = bool(req.approved)

        elif act == "rename_album":
            _, alb = find_album(prop, req.album_id)
            if not alb or not (req.name or "").strip():
                raise HTTPException(400, "invalid album or name")
            alb["name"] = req.name.strip()

        elif act == "move_album_folder":
            src_f, alb = find_album(prop, req.album_id)
            dst_f = next((f for f in prop["folders"] if f["id"] == req.folder_id), None)
            if not alb or not dst_f:
                raise HTTPException(404, "album or target folder not found")
            if src_f["id"] != dst_f["id"]:
                src_f["albums"] = [a for a in src_f["albums"] if a["id"] != alb["id"]]
                dst_f["albums"].append(alb)

        elif act == "merge_albums":
            src_f, src_a = find_album(prop, req.album_id)
            _, dst_a = find_album(prop, req.target_album_id)
            if not src_a or not dst_a or src_a["id"] == dst_a["id"]:
                raise HTTPException(400, "invalid merge target")
            existing = {it["uuid"] for it in dst_a["items"]}
            for it in src_a["items"]:
                if it["uuid"] not in existing:
                    dst_a["items"].append(it)
                    existing.add(it["uuid"])
            src_f["albums"] = [a for a in src_f["albums"] if a["id"] != src_a["id"]]

        elif act == "delete_album":
            src_f, alb = find_album(prop, req.album_id)
            if not alb:
                raise HTTPException(404, "album not found")
            src_f["albums"] = [a for a in src_f["albums"] if a["id"] != alb["id"]]

        elif act == "create_folder":
            name = (req.name or "").strip()
            if not name:
                raise HTTPException(400, "folder name required")
            fid = f"f_{int(time.time() * 1000)}"
            prop["folders"].append({"id": fid, "name": name, "albums": []})
            save_proposal(prop)
            return {"ok": True, "folder_id": fid}

        elif act == "rename_folder":
            f = next((x for x in prop["folders"] if x["id"] == req.folder_id), None)
            if not f or not (req.name or "").strip():
                raise HTTPException(400, "invalid folder or name")
            f["name"] = req.name.strip()

        elif act == "delete_folder":
            f = next((x for x in prop["folders"] if x["id"] == req.folder_id), None)
            if not f:
                raise HTTPException(404, "folder not found")
            if f["albums"]:
                raise HTTPException(400, "請先移除或搬走此檔案夾內的相簿")
            prop["folders"] = [x for x in prop["folders"] if x["id"] != req.folder_id]

        elif act == "create_album":
            f = next((x for x in prop["folders"] if x["id"] == req.folder_id), None)
            name = (req.name or "").strip()
            if not f or not name:
                raise HTTPException(400, "folder and name required")
            aid = f"a_{int(time.time() * 1000)}"
            uuids = [u for u in (req.uuids or []) if u in media_map]
            f["albums"].append({
                "id": aid, "name": name, "approved": True, "reason": "使用者手動建立",
                "items": [{"uuid": u, "tag": "manual"} for u in uuids],
            })
            save_proposal(prop)
            return {"ok": True, "album_id": aid}

        elif act == "remove_items":
            _, alb = find_album(prop, req.album_id)
            if not alb:
                raise HTTPException(404, "album not found")
            drop = set(req.uuids or [])
            alb["items"] = [it for it in alb["items"] if it["uuid"] not in drop]

        elif act == "add_items":
            _, alb = find_album(prop, req.album_id)
            if not alb:
                raise HTTPException(404, "album not found")
            existing = {it["uuid"] for it in alb["items"]}
            added = 0
            for u in (req.uuids or []):
                if u in media_map and u not in existing:
                    alb["items"].append({"uuid": u, "tag": "manual"})
                    existing.add(u)
                    added += 1
            save_proposal(prop)
            return {"ok": True, "added": added}

        else:
            raise HTTPException(400, f"unknown action {act}")

        save_proposal(prop)
    return {"ok": True}


@app.post("/api/events/delete_photos")
def api_events_delete_photos(req: Uuids):
    _, media_map, _, _ = get_ev_state()
    uuids = [u for u in req.uuids if u in media_map]
    if not uuids:
        raise HTTPException(400, "no valid uuids")
    res = run_helper(uuids)
    if res.get("ok"):
        done = set(res.get("deleted", uuids))
        now = datetime.now().isoformat(timespec="seconds")
        with LOCK:
            log = load(EV / "deleted_log.json", [])
            for u in done:
                log.append({
                    "uuid": u, "filename": media_map[u]["filename"],
                    "size_bytes": media_map[u]["size_bytes"], "deleted_at": now,
                })
            save(EV / "deleted_log.json", log)
            prop = load_proposal()
            for f in prop["folders"]:
                for a in f["albums"]:
                    a["items"] = [it for it in a["items"] if it["uuid"] not in done]
            save_proposal(prop)
        res["deleted_count"] = len(done)
    return res


class ApplyReq(BaseModel):
    dry_run: bool = False
    album_ids: list[str] | None = None


@app.post("/api/events/apply")
def api_events_apply(req: ApplyReq):
    _, media_map, _, _ = get_ev_state()
    prop = load_proposal()
    gone = ev_deleted_set()
    only = set(req.album_ids) if req.album_ids else None

    payload_folders = []
    preview_albums = []
    for f in prop["folders"]:
        albs = []
        for a in f["albums"]:
            if only is not None:
                if a["id"] not in only:
                    continue
            elif not a.get("approved", True):
                continue
            uuids = [it["uuid"] for it in a["items"] if it["uuid"] in media_map and it["uuid"] not in gone]
            if not uuids:
                continue
            albs.append({"name": a["name"], "uuids": uuids})
            preview_albums.append({"folder": f["name"], "album": a["name"], "count": len(uuids)})
        if albs:
            payload_folders.append({"name": f["name"], "albums": albs})

    if not payload_folders:
        return {"ok": False, "error": "沒有已確認且非空的相簿可以套用"}

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "root_folder": prop.get("root_folder", ""),
            "folders_count": len(payload_folders),
            "albums_count": len(preview_albums),
            "total_items": sum(a["count"] for a in preview_albums),
            "albums": preview_albums,
        }

    res = run_helper({
        "action": "apply_albums",
        "root_folder": prop.get("root_folder", ""),
        "folders": payload_folders,
    })
    res["applied_at"] = datetime.now().isoformat(timespec="seconds")
    with LOCK:
        log = load(EV / "applied_log.json", [])
        log.append(res)
        save(EV / "applied_log.json", log)
    return res


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765)
