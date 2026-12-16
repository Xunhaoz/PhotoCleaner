"""PhotoCleaner local web app:
  /          -> Screenshot cleanup by app
  /events    -> Event album curation & PhotoKit writeback
  /declutter -> Smart photo library declutter & deduplication

Run: uv run app.py   ->  http://localhost:8765
"""
import json
import os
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
DATA = Path(os.environ.get("PHOTOCLEANER_DATA_DIR", str(ROOT / "data")))
SS = DATA / "screenshots"
EV = DATA / "events"
DC = DATA / "declutter"
LOCK = threading.Lock()
app = FastAPI()

_CACHE: dict[str, tuple[tuple[int, int], Any]] = {}


def load(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def load_cached(path: Path, default):
    key = str(path)
    if not path.exists():
        _CACHE.pop(key, None)
        return default
    st = path.stat()
    sig = (st.st_mtime_ns, st.st_size)
    hit = _CACHE.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    val = json.loads(path.read_text())
    _CACHE[key] = (sig, val)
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


# ======================== PHOTO DECLUTTER (Stage 3) ========================
DEFAULT_SHIELDS = {
    "protect_favorites": True,
    "protect_in_albums": True,
    "protect_edited": False,
    "protect_event_albums": True,
    "allow_dedupe_on_shielded": True,
    "protected_person_uuids": [],
    "protected_topics": [],
    "protected_albums": [],
    "protected_countries": [],
    "protected_date_ranges": [],
    "protected_keywords": [],
}

DEFAULT_BUCKETS_META = [
    {"id": "failed_blurry", "label": "失焦與誤拍廢片", "icon": "🌫️", "desc": "全黑、嚴重模糊、過曝或口袋誤觸畫面", "default_mode": "rescue"},
    {"id": "ephemeral_utility", "label": "一次性實用資訊", "icon": "🧾", "desc": "收據、單據、簡報、QR Code、停車位等臨時紀錄", "default_mode": "rescue"},
    {"id": "downloaded_irrelevant", "label": "下載與轉傳雜圖", "icon": "📥", "desc": "來自 LINE / 社群 / 網頁且非重要回憶的存圖", "default_mode": "rescue"},
    {"id": "mundane_filler", "label": "平淡日常雜拍", "icon": "📦", "desc": "缺乏明確回憶價值的隨手拍與空景", "default_mode": "pick"},
    {"id": "irrelevant_others", "label": "其他低價值項目", "icon": "🗂️", "desc": "主題不明確或可精簡的非核心項目", "default_mode": "pick"},
    {"id": "space_hogs_videos", "label": "佔容量影片大戶", "icon": "🎬", "desc": "所有影片項目（依容量或建議度排序）", "default_mode": "pick"},
    {"id": "borderline_review", "label": "邊緣待人工複核", "icon": "🤔", "desc": "系統信心較低或介於保留與刪除之間", "default_mode": "pick"},
    {"id": "keep_memory", "label": "珍貴回憶建議保留", "icon": "✨", "desc": "人物、旅行、重要活動與高價值回憶", "default_mode": "pick"},
]


def _normalize_shields(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = base if base is not None else DEFAULT_SHIELDS
    out: dict[str, Any] = {
        "protect_favorites": bool(src.get("protect_favorites", True)),
        "protect_in_albums": bool(src.get("protect_in_albums", True)),
        "protect_edited": bool(src.get("protect_edited", False)),
        "protect_event_albums": bool(src.get("protect_event_albums", True)),
        "allow_dedupe_on_shielded": bool(src.get("allow_dedupe_on_shielded", True)),
        "protected_person_uuids": list(src.get("protected_person_uuids") or []),
        "protected_topics": list(src.get("protected_topics") or []),
        "protected_albums": list(src.get("protected_albums") or []),
        "protected_countries": list(src.get("protected_countries") or []),
        "protected_date_ranges": [dict(r) for r in (src.get("protected_date_ranges") or []) if isinstance(r, dict)],
        "protected_keywords": list(src.get("protected_keywords") or []),
    }
    if not raw:
        return out
    for k in (
        "protect_favorites",
        "protect_in_albums",
        "protect_edited",
        "protect_event_albums",
        "allow_dedupe_on_shielded",
    ):
        if k in raw and raw[k] is not None:
            out[k] = bool(raw[k])
    for k in (
        "protected_person_uuids",
        "protected_topics",
        "protected_albums",
        "protected_countries",
        "protected_keywords",
    ):
        if k in raw and raw[k] is not None:
            seen: set[str] = set()
            cleaned: list[str] = []
            for v in raw[k]:
                s = str(v).strip()
                if s and s not in seen:
                    seen.add(s)
                    cleaned.append(s)
            out[k] = cleaned
    if "protected_date_ranges" in raw and raw["protected_date_ranges"] is not None:
        cleaned_ranges: list[dict[str, str]] = []
        for r in raw["protected_date_ranges"]:
            if not isinstance(r, dict):
                continue
            s = str(r.get("start") or "").strip()[:10]
            e = str(r.get("end") or "").strip()[:10]
            if not s or not e:
                continue
            if s > e:
                s, e = e, s
            cleaned_ranges.append({
                "start": s,
                "end": e,
                "label": str(r.get("label") or "").strip(),
            })
        out["protected_date_ranges"] = cleaned_ranges
    return out


def load_shields() -> dict[str, Any]:
    raw = load(DC / "shields.json", {})
    return _normalize_shields(raw if isinstance(raw, dict) else {})


def load_decisions() -> dict[str, dict[str, Any]]:
    raw = load(DC / "decisions.json", {})
    return raw if isinstance(raw, dict) else {}


def dc_deleted_log_dict() -> dict[str, dict[str, Any]]:
    raw = load(DC / "deleted_log.json", {})
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        out: dict[str, dict[str, Any]] = {}
        for entry in raw:
            if isinstance(entry, str):
                out[entry] = {"uuid": entry}
            elif isinstance(entry, dict) and entry.get("uuid"):
                out[entry["uuid"]] = entry
        return out
    return {}


def dc_deleted_set() -> set[str]:
    return set(dc_deleted_log_dict().keys())


def get_dc_state():
    media_list = load_cached(DC / "media.json", [])
    media_map = {m["uuid"]: m for m in media_list}
    people_list = load_cached(DC / "people.json", [])
    people_map = {p["person_uuid"]: p for p in people_list}
    triage_path = DC / "triage.json"
    triage = load_cached(triage_path, None) if triage_path.exists() else None
    return media_list, media_map, people_list, people_map, triage


def dc_format_place(m: dict[str, Any], home_country: str | None) -> str:
    country = m.get("country") or ""
    city = m.get("city") or ""
    if country and country != home_country:
        return f"{country}/{city}" if city else country
    if city:
        return city
    if country:
        return country
    return m.get("place_name") or ""


def dc_item_source(m: dict[str, Any], it: dict[str, Any]) -> str | None:
    app_name = (m.get("imported_by_app") or it.get("imported_by_app") or "").strip()
    if app_name:
        return app_name
    if not m.get("has_exif_camera", True):
        return "無相機資訊"
    return None


def evaluate_shield(
    item: dict[str, Any],
    media: dict[str, Any],
    shields: dict[str, Any],
    people_map: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, bool, list[str]]:
    item = item or {}
    media = media or {}
    is_shielded = False
    hard_shielded = False
    reasons: list[str] = []

    if shields.get("protect_favorites", True) and (media.get("favorite") or item.get("favorite")):
        is_shielded = True
        hard_shielded = True
        reasons.append("❤️ 喜好項目")

    if shields.get("protect_edited", False) and (media.get("has_adjustments") or item.get("has_adjustments")):
        is_shielded = True
        hard_shielded = True
        reasons.append("✏️ 已編輯")

    albums = media.get("albums") if media.get("albums") is not None else (item.get("albums") or [])
    if albums:
        prot_albums = set(shields.get("protected_albums") or [])
        matched_albums: list[str] = []
        if shields.get("protect_in_albums", True):
            matched_albums = [str(a) for a in albums if a]
        elif prot_albums:
            matched_albums = [str(a) for a in albums if a in prot_albums]
        if matched_albums:
            is_shielded = True
            lbl = ", ".join(matched_albums[:2]) + (f" +{len(matched_albums) - 2}" if len(matched_albums) > 2 else "")
            reasons.append(f"🗂️ 相簿: {lbl}")

    ev_alb = (item.get("event_album") or media.get("event_album") or "").strip()
    if shields.get("protect_event_albums", True) and ev_alb:
        is_shielded = True
        reasons.append(f"✨ 活動: {ev_alb}")

    prot_persons = set(shields.get("protected_person_uuids") or [])
    if prot_persons:
        uuid_to_name: dict[str, str] = {}
        p_uuids = list(media.get("person_uuids") if media.get("person_uuids") is not None else (item.get("person_uuids") or []))
        p_names = list(media.get("person_names") if media.get("person_names") is not None else (item.get("person_names") or []))
        if len(p_uuids) == len(p_names):
            for pu, pn in zip(p_uuids, p_names):
                if pu and pn:
                    uuid_to_name[pu] = str(pn)
        for fm in (media.get("faces_meta") or []):
            if isinstance(fm, dict) and fm.get("person_uuid"):
                pu = fm["person_uuid"]
                if pu not in p_uuids:
                    p_uuids.append(pu)
                if fm.get("name"):
                    uuid_to_name[pu] = str(fm["name"])
        seen_pu: set[str] = set()
        for pu in p_uuids:
            if pu in prot_persons and pu not in seen_pu:
                seen_pu.add(pu)
                is_shielded = True
                name = uuid_to_name.get(pu)
                if not name and people_map and pu in people_map:
                    name = people_map[pu].get("name")
                reasons.append(f"👤 {name or pu}")

    topic = (item.get("topic") or media.get("topic") or "").strip()
    if topic and topic in set(shields.get("protected_topics") or []):
        is_shielded = True
        reasons.append(f"🎉 {topic}")

    country = (media.get("country") or item.get("country") or "").strip()
    if country and country in set(shields.get("protected_countries") or []):
        is_shielded = True
        reasons.append(f"✈️ {country}")

    taken_date = str(media.get("taken_at") or item.get("taken_at") or "")[:10]
    if len(taken_date) == 10:
        for dr in (shields.get("protected_date_ranges") or []):
            if not isinstance(dr, dict):
                continue
            s = str(dr.get("start") or "")[:10]
            e = str(dr.get("end") or "")[:10]
            if s and e and s <= taken_date <= e:
                is_shielded = True
                lbl = str(dr.get("label") or "").strip() or f"{s}~{e}"
                reasons.append(f"📅 {lbl}")

    kws = [str(k).strip() for k in (shields.get("protected_keywords") or []) if str(k).strip()]
    if kws:
        hay_parts = [
            item.get("topic") or "",
            item.get("sub_tag") or "",
            item.get("why") or "",
            media.get("place_name") or "",
            media.get("city") or "",
            media.get("country") or "",
            media.get("filename") or "",
            " ".join(str(a) for a in albums),
            " ".join(str(pn) for pn in (media.get("person_names") or item.get("person_names") or [])),
            " ".join(str(lbl) for lbl in (media.get("apple_labels") or [])),
        ]
        hay = " ".join(hay_parts).lower()
        for kw in kws:
            if kw.lower() in hay:
                is_shielded = True
                reasons.append(f"🔑 {kw}")

    if not shields.get("allow_dedupe_on_shielded", True) and is_shielded:
        hard_shielded = True

    return is_shielded, hard_shielded, reasons


def _get_raw_stacks(triage: dict[str, Any] | None) -> list[dict[str, Any]]:
    if triage and triage.get("stacks") is not None:
        return triage["stacks"]
    return load_cached(DC / "stacks.json", [])


def _build_active_stacks(
    media_map: dict[str, dict[str, Any]],
    people_map: dict[str, dict[str, Any]],
    triage: dict[str, Any] | None,
    shields: dict[str, Any],
    decisions: dict[str, dict[str, Any]],
    gone: set[str],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    triage_items = (triage or {}).get("items") or {}
    home_country = (triage or {}).get("home_country")
    raw_stacks = _get_raw_stacks(triage)
    active_stacks: list[dict[str, Any]] = []
    stack_by_uuid: dict[str, dict[str, Any]] = {}

    for st in raw_stacks:
        active_raw = [
            mem for mem in (st.get("members") or [])
            if mem.get("uuid") in media_map and mem.get("uuid") not in gone
        ]
        if len(active_raw) < 2:
            continue
        active_uuids = {mem["uuid"] for mem in active_raw}
        rec_uuid = st.get("recommended_keep_uuid")
        if rec_uuid not in active_uuids:
            rec_uuid = max(active_raw, key=lambda x: (x.get("quality_score", 0), media_map[x["uuid"]].get("size_bytes", 0)))["uuid"]

        total_bytes = sum(media_map[mem["uuid"]].get("size_bytes", 0) for mem in active_raw)
        rec_bytes = media_map[rec_uuid].get("size_bytes", 0)
        reclaimable_bytes = max(0, total_bytes - rec_bytes)

        enriched_members: list[dict[str, Any]] = []
        for mem in active_raw:
            u = mem["uuid"]
            m = media_map[u]
            it = triage_items.get(u, {})
            is_sh, hard_sh, sh_reasons = evaluate_shield(it, m, shields, people_map)
            dec = decisions.get(u, {}).get("status")
            enriched_members.append({
                "uuid": u,
                "is_best": u == rec_uuid,
                "quality_score": mem.get("quality_score", 0),
                "dhash_dist": mem.get("dhash_dist", 0),
                "hist_sim": mem.get("hist_sim", 1.0),
                "sharpness": mem.get("sharpness", 0),
                "diff_reasons": list(mem.get("diff_reasons") or []),
                "taken_at": m.get("taken_at"),
                "size": m.get("size_bytes", 0),
                "video": bool(m.get("is_video", False)),
                "duration": m.get("duration"),
                "w": m.get("width"),
                "h": m.get("height"),
                "filename": m.get("filename"),
                "place": dc_format_place(m, home_country),
                "camera": m.get("camera"),
                "has_exif_camera": bool(m.get("has_exif_camera", False)),
                "imported_by_app": m.get("imported_by_app"),
                "favorite": bool(m.get("favorite", False)),
                "has_adjustments": bool(m.get("has_adjustments", False)),
                "burst_selected": bool(m.get("burst_selected", False)),
                "albums": list(m.get("albums") or []),
                "event_album": it.get("event_album"),
                "person_uuids": list(m.get("person_uuids") or []),
                "person_names": list(m.get("person_names") or []),
                "bucket": it.get("bucket", "borderline_review"),
                "verdict": it.get("verdict", "borderline"),
                "sub_tag": it.get("sub_tag", ""),
                "topic": it.get("topic", ""),
                "why": it.get("why", ""),
                "delete_score": it.get("delete_score", 0),
                "is_shielded": is_sh,
                "hard_shielded": hard_sh,
                "shield_reasons": sh_reasons,
                "decision": dec,
            })

        enriched_members.sort(key=lambda x: (not x["is_best"], -x["quality_score"], x["taken_at"] or ""))
        has_shielded = any(x["is_shielded"] for x in enriched_members)
        is_pending = any(x["decision"] is None and not x["hard_shielded"] for x in enriched_members)
        stack_obj = {
            "stack_id": st["stack_id"],
            "kind": st.get("kind", "retake"),
            "taken_at": st.get("taken_at") or min((x["taken_at"] or "" for x in enriched_members), default=""),
            "count": len(enriched_members),
            "recommended_keep_uuid": rec_uuid,
            "total_bytes": total_bytes,
            "reclaimable_bytes": reclaimable_bytes,
            "has_shielded": has_shielded,
            "is_pending": is_pending,
            "trash_count": sum(1 for x in enriched_members if x["decision"] == "trash"),
            "kept_count": sum(1 for x in enriched_members if x["decision"] == "keep"),
            "members": enriched_members,
        }
        active_stacks.append(stack_obj)
        for mem in enriched_members:
            stack_by_uuid[mem["uuid"]] = stack_obj

    return active_stacks, stack_by_uuid


def _compute_dc_stats(
    media_map: dict[str, dict[str, Any]],
    people_map: dict[str, dict[str, Any]],
    triage: dict[str, Any] | None,
    shields: dict[str, Any],
    decisions: dict[str, dict[str, Any]],
    gone: set[str],
    active_stacks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    triage_items = (triage or {}).get("items") or {}
    if active_stacks is None:
        active_stacks, _ = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

    total_active = 0
    total_bytes = 0
    shielded_count = 0
    trash_count = 0
    trash_bytes = 0
    kept_count = 0

    for u, m in media_map.items():
        if u in gone:
            continue
        it = triage_items.get(u, {})
        sz = m.get("size_bytes", 0)
        total_active += 1
        total_bytes += sz
        is_sh, _, _ = evaluate_shield(it, m, shields, people_map)
        if is_sh:
            shielded_count += 1
        dec = decisions.get(u, {}).get("status")
        if dec == "trash":
            trash_count += 1
            trash_bytes += sz
        elif dec == "keep":
            kept_count += 1

    dlog = dc_deleted_log_dict()
    deleted_bytes = sum(
        (v.get("size_bytes", 0) if isinstance(v, dict) else media_map.get(k, {}).get("size_bytes", 0))
        for k, v in dlog.items()
    )
    return {
        "total_active": total_active,
        "total_bytes": total_bytes,
        "shielded_count": shielded_count,
        "trash_count": trash_count,
        "trash_bytes": trash_bytes,
        "kept_count": kept_count,
        "stacks_count": len(active_stacks),
        "stacks_reclaimable_bytes": sum(s["reclaimable_bytes"] for s in active_stacks),
        "deleted_count": len(dlog),
        "deleted_bytes": deleted_bytes,
    }


def _enrich_dc_item(
    u: str,
    m: dict[str, Any],
    it: dict[str, Any],
    home_country: str | None,
    is_sh: bool,
    hard_sh: bool,
    sh_reasons: list[str],
    decision: str | None,
    stack_by_uuid: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    st = stack_by_uuid.get(u)
    return {
        "uuid": u,
        "taken_at": m.get("taken_at"),
        "size": m.get("size_bytes", 0),
        "video": bool(m.get("is_video", False)),
        "duration": m.get("duration"),
        "w": m.get("width"),
        "h": m.get("height"),
        "filename": m.get("filename"),
        "place": dc_format_place(m, home_country),
        "camera": m.get("camera"),
        "has_exif_camera": bool(m.get("has_exif_camera", False)),
        "imported_by_app": m.get("imported_by_app"),
        "favorite": bool(m.get("favorite", False)),
        "has_adjustments": bool(m.get("has_adjustments", False)),
        "albums": list(m.get("albums") or []),
        "event_album": it.get("event_album"),
        "person_uuids": list(m.get("person_uuids") or []),
        "person_names": list(m.get("person_names") or []),
        "bucket": it.get("bucket", "borderline_review"),
        "verdict": it.get("verdict", "borderline"),
        "sub_tag": it.get("sub_tag", ""),
        "topic": it.get("topic", ""),
        "why": it.get("why", ""),
        "memory_value": it.get("memory_value", 3),
        "confidence": it.get("confidence", "low"),
        "delete_score": it.get("delete_score", 0),
        "signals": list(it.get("signals") or []),
        "stack_id": st["stack_id"] if st else None,
        "stack_role": ("best" if st["recommended_keep_uuid"] == u else "redundant") if st else None,
        "stack_kind": st["kind"] if st else None,
        "is_shielded": is_sh,
        "hard_shielded": hard_sh,
        "shield_reasons": sh_reasons,
        "decision": decision,
    }


def _safe_child_file(base_dir: Path, filename: str) -> Path | None:
    if "/" in filename or "\\" in filename or ".." in filename:
        return None
    p = (base_dir / filename).resolve()
    try:
        if not p.is_relative_to(base_dir.resolve()):
            return None
    except ValueError:
        return None
    return p if p.exists() and p.is_file() else None


@app.get("/declutter")
def declutter_page():
    return FileResponse(ROOT / "static" / "declutter.html")


@app.get("/dthumb/{size}/{uuid}")
def dthumb(size: str, uuid: str):
    _, media_map, _, _, _ = get_dc_state()
    if uuid not in media_map:
        raise HTTPException(404)
    sub = "s" if size == "s" else ""
    dc_base = (DC / "thumbs" / sub) if sub else (DC / "thumbs")
    p = _safe_child_file(dc_base, f"{uuid}.jpg")
    if p is None:
        ev_base = (EV / "thumbs" / sub) if sub else (EV / "thumbs")
        p = _safe_child_file(ev_base, f"{uuid}.jpg")
    if p is None:
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


@app.get("/davatar/{person_uuid}")
def davatar(person_uuid: str):
    _, _, _, people_map, _ = get_dc_state()
    if person_uuid not in people_map:
        raise HTTPException(404)
    p = _safe_child_file(DC / "avatars", f"{person_uuid}.jpg")
    if p is None:
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


@app.get("/api/declutter/overview")
def api_declutter_overview():
    _, media_map, people_list, people_map, triage = get_dc_state()
    shields = load_shields()
    if not triage:
        return {
            "ready": False,
            "mode": None,
            "stats": {},
            "buckets": [],
            "sources": [],
            "shields": shields,
            "shield_options": {},
        }

    decisions = load_decisions()
    gone = dc_deleted_set()
    triage_items = triage.get("items") or {}
    active_stacks, _ = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)
    stats = _compute_dc_stats(media_map, people_map, triage, shields, decisions, gone, active_stacks)

    buckets_meta = triage.get("buckets_meta") or DEFAULT_BUCKETS_META
    bucket_agg: dict[str, dict[str, Any]] = {}
    for bm in buckets_meta:
        bucket_agg[bm["id"]] = {
            **bm,
            "count": 0,
            "unshielded_count": 0,
            "bytes": 0,
            "unshielded_bytes": 0,
            "trash_count": 0,
            "kept_count": 0,
            "_sub_tags": Counter(),
        }

    source_agg: dict[str, dict[str, Any]] = {}
    person_counts: Counter = Counter()
    topic_counts: Counter = Counter()
    album_counts: Counter = Counter()
    country_counts: Counter = Counter()

    for u, m in media_map.items():
        if u in gone:
            continue
        it = triage_items.get(u, {})
        sz = m.get("size_bytes", 0)
        is_sh, _, _ = evaluate_shield(it, m, shields, people_map)
        dec = decisions.get(u, {}).get("status")
        sub_tag = (it.get("sub_tag") or "").strip()

        target_buckets: list[str] = []
        b_id = it.get("bucket") or "borderline_review"
        if b_id in bucket_agg:
            target_buckets.append(b_id)
        if m.get("is_video") and "space_hogs_videos" in bucket_agg and "space_hogs_videos" not in target_buckets:
            target_buckets.append("space_hogs_videos")

        for tb in target_buckets:
            ba = bucket_agg[tb]
            ba["count"] += 1
            ba["bytes"] += sz
            if not is_sh:
                ba["unshielded_count"] += 1
                ba["unshielded_bytes"] += sz
            if dec == "trash":
                ba["trash_count"] += 1
            elif dec == "keep":
                ba["kept_count"] += 1
            if sub_tag:
                ba["_sub_tags"][sub_tag] += 1

        src = dc_item_source(m, it)
        if src:
            sa = source_agg.setdefault(src, {"source": src, "count": 0, "unshielded_count": 0, "bytes": 0})
            sa["count"] += 1
            sa["bytes"] += sz
            if not is_sh:
                sa["unshielded_count"] += 1

        for pu in set(m.get("person_uuids") or []):
            person_counts[pu] += 1
        tp = (it.get("topic") or "").strip()
        if tp:
            topic_counts[tp] += 1
        for alb in set(m.get("albums") or []):
            if alb:
                album_counts[alb] += 1
        ctry = (m.get("country") or "").strip()
        if ctry:
            country_counts[ctry] += 1

    buckets_out = []
    for bm in buckets_meta:
        ba = bucket_agg[bm["id"]]
        st_counter = ba.pop("_sub_tags")
        ba["sub_tags"] = [{"tag": t, "count": c} for t, c in st_counter.most_common()]
        buckets_out.append(ba)

    sources_out = sorted(source_agg.values(), key=lambda x: (-x["count"], x["source"]))

    persons_out = [
        {
            "person_uuid": p["person_uuid"],
            "name": p.get("name") or p["person_uuid"],
            "is_named": bool(p.get("is_named", True)),
            "is_pet": bool(p.get("is_pet", False)),
            "photo_count": person_counts.get(p["person_uuid"], 0),
        }
        for p in people_list
    ]
    persons_out.sort(key=lambda x: (not x["is_named"], -x["photo_count"], x["name"]))

    shield_options = {
        "persons": persons_out,
        "topics": [{"topic": t, "count": c} for t, c in topic_counts.most_common()],
        "albums": [{"album": a, "count": c} for a, c in album_counts.most_common()],
        "countries": [{"country": c, "count": cnt} for c, cnt in country_counts.most_common()],
    }

    return {
        "ready": True,
        "mode": triage.get("mode", "heuristic"),
        "generated_at": triage.get("generated_at"),
        "stats": stats,
        "buckets": buckets_out,
        "sources": sources_out,
        "shields": shields,
        "shield_options": shield_options,
    }


@app.get("/api/declutter/items")
def api_declutter_items(
    bucket: str = "",
    sub_tag: str = "",
    source: str = "",
    person: str = "",
    topic: str = "",
    view: str = "bucket",
    show_shielded: bool = False,
    sort: str = "score",
    q: str = "",
    min_score: int = 0,
    video_only: bool = False,
    limit: int = 300,
    offset: int = 0,
):
    _, media_map, _, people_map, triage = get_dc_state()
    if not triage:
        return {
            "total_matched": 0,
            "total_bytes": 0,
            "shielded_hidden_count": 0,
            "sub_tags": [],
            "items": [],
        }

    shields = load_shields()
    decisions = load_decisions()
    gone = dc_deleted_set()
    triage_items = triage.get("items") or {}
    home_country = triage.get("home_country")
    _, stack_by_uuid = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

    ql = q.strip().lower()
    shielded_hidden_count = 0
    sub_tag_counter: Counter = Counter()
    rows: list[dict[str, Any]] = []

    for u, m in media_map.items():
        if u in gone:
            continue
        it = triage_items.get(u, {})
        is_sh, hard_sh, sh_reasons = evaluate_shield(it, m, shields, people_map)
        dec = decisions.get(u, {}).get("status")

        if view == "trash" and dec != "trash":
            continue
        elif view == "kept" and dec != "keep":
            continue
        elif view == "shielded" and not is_sh:
            continue

        if bucket:
            if bucket == "space_hogs_videos":
                if not (m.get("is_video") or it.get("bucket") == "space_hogs_videos"):
                    continue
            else:
                if it.get("bucket") != bucket:
                    continue

        if source:
            if source == "__no_exif__":
                if m.get("has_exif_camera", True) or m.get("imported_by_app"):
                    continue
            else:
                if dc_item_source(m, it) != source:
                    continue

        if person:
            if person not in (m.get("person_uuids") or []) and person not in (m.get("person_names") or []):
                continue

        if topic and (it.get("topic") or "") != topic:
            continue

        if video_only and not m.get("is_video"):
            continue

        if min_score and (it.get("delete_score") or 0) < min_score:
            continue

        if ql:
            place = dc_format_place(m, home_country)
            hay = " ".join([
                str(m.get("filename") or ""),
                place,
                str(m.get("place_name") or ""),
                str(m.get("city") or ""),
                str(m.get("country") or ""),
                str(it.get("topic") or ""),
                str(it.get("sub_tag") or ""),
                str(it.get("why") or ""),
                str(it.get("event_album") or ""),
                str(m.get("camera") or ""),
                str(m.get("imported_by_app") or ""),
                " ".join(str(a) for a in (m.get("albums") or [])),
                " ".join(str(pn) for pn in (m.get("person_names") or [])),
                " ".join(str(s) for s in (it.get("signals") or [])),
            ]).lower()
            if ql not in hay:
                continue

        if view in ("bucket", "all") and not show_shielded and is_sh:
            shielded_hidden_count += 1
            continue

        st_val = (it.get("sub_tag") or "").strip()
        if st_val:
            sub_tag_counter[st_val] += 1

        if sub_tag and st_val != sub_tag:
            continue

        rows.append(_enrich_dc_item(u, m, it, home_country, is_sh, hard_sh, sh_reasons, dec, stack_by_uuid))

    if sort == "size":
        rows.sort(key=lambda r: (-r["size"], -r["delete_score"], r["taken_at"] or ""))
    elif sort == "new":
        rows.sort(key=lambda r: (r["taken_at"] or "", r["uuid"]), reverse=True)
    elif sort == "old":
        rows.sort(key=lambda r: (r["taken_at"] or "", r["uuid"]))
    else:
        rows.sort(key=lambda r: (-r["delete_score"], -r["size"], r["taken_at"] or ""))

    total_bytes = sum(r["size"] for r in rows)
    return {
        "total_matched": len(rows),
        "total_bytes": total_bytes,
        "shielded_hidden_count": shielded_hidden_count,
        "sub_tags": [{"tag": t, "count": c} for t, c in sub_tag_counter.most_common()],
        "items": rows[offset : offset + limit],
    }


@app.get("/api/declutter/stacks")
def api_declutter_stacks(
    kind: str = "all",
    only_pending: bool = False,
    hide_shielded: bool = False,
    sort: str = "savings",
    limit: int = 80,
    offset: int = 0,
):
    _, media_map, _, people_map, triage = get_dc_state()
    if not triage and not (DC / "stacks.json").exists():
        return {"total_stacks": 0, "total_reclaimable_bytes": 0, "stacks": []}

    shields = load_shields()
    decisions = load_decisions()
    gone = dc_deleted_set()
    active_stacks, _ = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

    filtered = []
    for st in active_stacks:
        if kind and kind != "all" and st["kind"] != kind:
            continue
        if only_pending and not st["is_pending"]:
            continue
        if hide_shielded and st["has_shielded"]:
            continue
        filtered.append(st)

    if sort == "count":
        filtered.sort(key=lambda s: (-s["count"], -s["reclaimable_bytes"]))
    elif sort == "new":
        filtered.sort(key=lambda s: s["taken_at"] or "", reverse=True)
    elif sort == "old":
        filtered.sort(key=lambda s: s["taken_at"] or "")
    else:
        filtered.sort(key=lambda s: (-s["reclaimable_bytes"], -s["count"]))

    return {
        "total_stacks": len(filtered),
        "total_reclaimable_bytes": sum(s["reclaimable_bytes"] for s in filtered),
        "stacks": filtered[offset : offset + limit],
    }


class ShieldsUpdate(BaseModel):
    protect_favorites: bool | None = None
    protect_in_albums: bool | None = None
    protect_edited: bool | None = None
    protect_event_albums: bool | None = None
    allow_dedupe_on_shielded: bool | None = None
    protected_person_uuids: list[str] | None = None
    protected_topics: list[str] | None = None
    protected_albums: list[str] | None = None
    protected_countries: list[str] | None = None
    protected_date_ranges: list[dict[str, Any]] | None = None
    protected_keywords: list[str] | None = None


@app.post("/api/declutter/shields")
def api_declutter_shields(req: ShieldsUpdate):
    _, media_map, _, people_map, triage = get_dc_state()
    triage_items = (triage or {}).get("items") or {}
    gone = dc_deleted_set()
    patch = req.model_dump(exclude_none=True)

    with LOCK:
        current = load_shields()
        updated_shields = _normalize_shields(patch, base=current)
        save(DC / "shields.json", updated_shields)

        decisions = load_decisions()
        active_stacks, stack_by_uuid = _build_active_stacks(
            media_map, people_map, triage, updated_shields, decisions, gone
        )

        # Rescue newly shielded items from trash (check best/non-redundant first so
        # all-trashed shielded stacks don't leave zero survivors)
        trashed_uuids = [
            u for u, d in list(decisions.items())
            if isinstance(d, dict) and d.get("status") == "trash" and u in media_map and u not in gone
        ]
        trashed_uuids.sort(
            key=lambda u: (0 if (stack_by_uuid.get(u) and stack_by_uuid[u]["recommended_keep_uuid"] == u) else 1, u)
        )

        auto_rescued = 0
        allow_dedupe = updated_shields.get("allow_dedupe_on_shielded", True)
        for u in trashed_uuids:
            m = media_map[u]
            it = triage_items.get(u, {})
            is_sh, hard_sh, _ = evaluate_shield(it, m, updated_shields, people_map)
            if not is_sh:
                continue
            can_stay = False
            if allow_dedupe and not hard_sh:
                st = stack_by_uuid.get(u)
                if st is not None:
                    d_entry = decisions.get(u, {})
                    is_loser = (u != st["recommended_keep_uuid"]) or bool(d_entry.get("from_stack"))
                    has_survivor = any(
                        mem["uuid"] != u and decisions.get(mem["uuid"], {}).get("status") != "trash"
                        for mem in st["members"]
                    )
                    if is_loser and has_survivor:
                        can_stay = True
            if not can_stay:
                decisions.pop(u, None)
                auto_rescued += 1

        if auto_rescued:
            save(DC / "decisions.json", decisions)

        stats = _compute_dc_stats(media_map, people_map, triage, updated_shields, decisions, gone)

    return {
        "ok": True,
        "shields": updated_shields,
        "auto_rescued_from_trash": auto_rescued,
        "stats": stats,
    }


class DecisionReq(BaseModel):
    uuids: list[str]
    status: str
    reason: str = ""
    force_shielded: bool = False
    from_stack: bool = False


@app.post("/api/declutter/decision")
def api_declutter_decision(req: DecisionReq):
    if req.status not in ("trash", "keep", "clear"):
        raise HTTPException(400, "status must be trash, keep, or clear")
    _, media_map, _, people_map, triage = get_dc_state()
    triage_items = (triage or {}).get("items") or {}
    gone = dc_deleted_set()

    with LOCK:
        shields = load_shields()
        decisions = load_decisions()
        _, stack_by_uuid = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

        now = datetime.now().isoformat(timespec="seconds")
        updated = 0
        skipped_shielded: list[str] = []
        previous: dict[str, Any] = {}
        allow_dedupe = shields.get("allow_dedupe_on_shielded", True)

        for u in dict.fromkeys(req.uuids):
            if u not in media_map or u in gone:
                continue
            m = media_map[u]
            it = triage_items.get(u, {})

            if req.status == "trash":
                is_sh, hard_sh, _ = evaluate_shield(it, m, shields, people_map)
                if hard_sh and not req.force_shielded:
                    skipped_shielded.append(u)
                    continue
                if is_sh and not req.force_shielded:
                    st = stack_by_uuid.get(u)
                    has_survivor = bool(
                        st is not None
                        and any(
                            mem["uuid"] != u and decisions.get(mem["uuid"], {}).get("status") != "trash"
                            for mem in st["members"]
                        )
                    )
                    if not (req.from_stack and allow_dedupe and has_survivor):
                        skipped_shielded.append(u)
                        continue
                prev = decisions.get(u)
                previous[u] = dict(prev) if isinstance(prev, dict) else None
                decisions[u] = {
                    "status": "trash",
                    "reason": req.reason,
                    "updated_at": now,
                    "from_stack": bool(req.from_stack),
                }
                updated += 1
            elif req.status == "keep":
                prev = decisions.get(u)
                previous[u] = dict(prev) if isinstance(prev, dict) else None
                decisions[u] = {
                    "status": "keep",
                    "reason": req.reason,
                    "updated_at": now,
                    "from_stack": bool(req.from_stack),
                }
                updated += 1
            else:
                prev = decisions.get(u)
                previous[u] = dict(prev) if isinstance(prev, dict) else None
                decisions.pop(u, None)
                updated += 1

        save(DC / "decisions.json", decisions)
        stats = _compute_dc_stats(media_map, people_map, triage, shields, decisions, gone)

    return {
        "ok": True,
        "updated": updated,
        "skipped_shielded": skipped_shielded,
        "previous": previous,
        "stats": stats,
    }


class StacksApplyAutoReq(BaseModel):
    stack_ids: list[str] | None = None
    kind: str = "all"


@app.post("/api/declutter/stacks/apply_auto")
def api_declutter_stacks_apply_auto(req: StacksApplyAutoReq):
    _, media_map, _, people_map, triage = get_dc_state()
    triage_items = (triage or {}).get("items") or {}
    gone = dc_deleted_set()

    with LOCK:
        shields = load_shields()
        decisions = load_decisions()
        active_stacks, _ = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

        wanted_ids = set(req.stack_ids) if req.stack_ids is not None else None
        now = datetime.now().isoformat(timespec="seconds")
        allow_dedupe = shields.get("allow_dedupe_on_shielded", True)

        stacks_processed = 0
        trashed_added = 0
        skipped_shielded: list[str] = []
        previous: dict[str, Any] = {}

        for st in active_stacks:
            if wanted_ids is not None:
                if st["stack_id"] not in wanted_ids:
                    continue
            elif req.kind and req.kind != "all" and st["kind"] != req.kind:
                continue

            stacks_processed += 1
            member_uuids = [mem["uuid"] for mem in st["members"]]
            existing_kept = [u for u in member_uuids if decisions.get(u, {}).get("status") == "keep"]
            if existing_kept:
                keepers = set(existing_kept)
            else:
                rec = st["recommended_keep_uuid"]
                keepers = {rec}
                if decisions.get(rec, {}).get("status") != "keep":
                    prev = decisions.get(rec)
                    previous.setdefault(rec, dict(prev) if isinstance(prev, dict) else None)
                    decisions[rec] = {
                        "status": "keep",
                        "reason": "stack_auto_best",
                        "updated_at": now,
                        "from_stack": True,
                    }

            for u in member_uuids:
                if u in keepers:
                    continue
                if decisions.get(u, {}).get("status") == "trash":
                    continue
                m = media_map[u]
                it = triage_items.get(u, {})
                is_sh, hard_sh, _ = evaluate_shield(it, m, shields, people_map)
                if hard_sh or (is_sh and not allow_dedupe):
                    skipped_shielded.append(u)
                    continue
                prev = decisions.get(u)
                previous.setdefault(u, dict(prev) if isinstance(prev, dict) else None)
                decisions[u] = {
                    "status": "trash",
                    "reason": f"stack_auto:{st['kind']}",
                    "updated_at": now,
                    "from_stack": True,
                }
                trashed_added += 1

        save(DC / "decisions.json", decisions)
        stats = _compute_dc_stats(media_map, people_map, triage, shields, decisions, gone)

    return {
        "ok": True,
        "stacks_processed": stacks_processed,
        "trashed_added": trashed_added,
        "skipped_shielded": skipped_shielded,
        "previous": previous,
        "stats": stats,
    }


class CommitDeleteReq(BaseModel):
    uuids: list[str] | None = None
    from_trash: bool = True
    dry_run: bool = False
    allow_shielded: bool = False


@app.post("/api/declutter/commit_delete")
def api_declutter_commit_delete(req: CommitDeleteReq):
    _, media_map, _, people_map, triage = get_dc_state()
    triage_items = (triage or {}).get("items") or {}
    shields = load_shields()
    decisions = load_decisions()
    gone = dc_deleted_set()
    _, stack_by_uuid = _build_active_stacks(media_map, people_map, triage, shields, decisions, gone)

    if req.uuids is not None:
        candidates = [u for u in dict.fromkeys(req.uuids) if u in media_map and u not in gone]
    elif req.from_trash:
        candidates = [
            u for u, d in decisions.items()
            if isinstance(d, dict) and d.get("status") == "trash" and u in media_map and u not in gone
        ]
    else:
        candidates = []

    candidate_set = set(candidates)
    allow_dedupe = shields.get("allow_dedupe_on_shielded", True)
    target_uuids: list[str] = []
    shielded_blocked = 0
    shielded_included = 0

    for u in candidates:
        m = media_map[u]
        it = triage_items.get(u, {})
        is_sh, hard_sh, _ = evaluate_shield(it, m, shields, people_map)
        if not is_sh:
            target_uuids.append(u)
            continue
        if req.allow_shielded:
            target_uuids.append(u)
            shielded_included += 1
            continue
        if not hard_sh and allow_dedupe:
            st = stack_by_uuid.get(u)
            if st is not None:
                d_entry = decisions.get(u, {})
                is_loser = (u != st["recommended_keep_uuid"]) or bool(d_entry.get("from_stack"))
                has_survivor = any(mem["uuid"] not in candidate_set for mem in st["members"])
                if is_loser and has_survivor:
                    target_uuids.append(u)
                    shielded_included += 1
                    continue
        shielded_blocked += 1

    buckets_meta = (triage or {}).get("buckets_meta") or DEFAULT_BUCKETS_META
    bucket_labels = {b["id"]: b.get("label", b["id"]) for b in buckets_meta}

    by_bucket: dict[str, dict[str, Any]] = {}
    freed_bytes = 0
    for u in target_uuids:
        m = media_map[u]
        it = triage_items.get(u, {})
        sz = m.get("size_bytes", 0)
        freed_bytes += sz
        b = it.get("bucket") or "borderline_review"
        entry = by_bucket.setdefault(b, {"count": 0, "bytes": 0, "label": bucket_labels.get(b, b)})
        entry["count"] += 1
        entry["bytes"] += sz

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "count": len(target_uuids),
            "freed_bytes": freed_bytes,
            "by_bucket": by_bucket,
            "shielded_blocked": shielded_blocked,
            "shielded_included": shielded_included,
        }

    if not target_uuids:
        return {
            "ok": False,
            "error": "沒有可刪除的項目",
            "deleted_count": 0,
            "deleted": [],
            "freed_bytes": 0,
            "shielded_blocked": shielded_blocked,
        }

    res = run_helper({"action": "delete", "uuids": target_uuids})
    if not res.get("ok"):
        return res

    raw_del = res.get("deleted")
    if isinstance(raw_del, list):
        done_list = [u for u in raw_del if u in media_map]
    else:
        done_list = list(target_uuids)

    now = datetime.now().isoformat(timespec="seconds")
    with LOCK:
        dlog = dc_deleted_log_dict()
        for u in done_list:
            m = media_map[u]
            it = triage_items.get(u, {})
            dlog[u] = {
                "uuid": u,
                "filename": m.get("filename"),
                "size_bytes": m.get("size_bytes", 0),
                "bucket": it.get("bucket"),
                "deleted_at": now,
            }
        save(DC / "deleted_log.json", dlog)

        decs = load_decisions()
        for u in done_list:
            decs.pop(u, None)
        save(DC / "decisions.json", decs)

    actual_freed = sum(media_map[u].get("size_bytes", 0) for u in done_list)
    return {
        "ok": True,
        "deleted_count": len(done_list),
        "deleted": done_list,
        "freed_bytes": actual_freed,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PHOTOCLEANER_PORT", "8765")))
