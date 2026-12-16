"""Build declutter triage plan (triage.json) from media, visual metrics, stacks, vision results,
and optional event-albums proposal/annotations.

Usage:
  uv run scripts/declutter/4_build_plan.py --stats --dump-recheck
  uv run scripts/declutter/4_build_plan.py --heuristic-only --stats
"""
import argparse
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("PHOTOCLEANER_DATA_DIR", str(ROOT / "data")))
DC = DATA_DIR / "declutter"
EV = DATA_DIR / "events"

BUCKETS_META = [
    {
        "id": "failed_blurry",
        "label": "失焦與誤拍",
        "icon": "📷",
        "desc": "模糊、過暗、過曝或意外按到的廢片",
        "default_mode": "rescue",
    },
    {
        "id": "ephemeral_utility",
        "label": "過期功能照",
        "icon": "🧾",
        "desc": "收據、簡報投影片、QR Code、文件與臨時筆記",
        "default_mode": "rescue",
    },
    {
        "id": "downloaded_irrelevant",
        "label": "下載與轉傳圖",
        "icon": "📥",
        "desc": "通訊軟體下載、迷因梗圖或非本人拍攝的轉傳圖",
        "default_mode": "rescue",
    },
    {
        "id": "mundane_filler",
        "label": "平淡日常雜拍",
        "icon": "🥱",
        "desc": "無明顯回憶價值的隨手拍、重複餐點或路邊雜景",
        "default_mode": "pick",
    },
    {
        "id": "irrelevant_others",
        "label": "無關他人照片",
        "icon": "👥",
        "desc": "路人、不熟對象或純他人活動照片",
        "default_mode": "pick",
    },
    {
        "id": "space_hogs_videos",
        "label": "大檔案與影片",
        "icon": "🎬",
        "desc": "佔用大量空間的影片與極短誤錄片段",
        "default_mode": "pick",
    },
    {
        "id": "borderline_review",
        "label": "邊緣待確認",
        "icon": "🤔",
        "desc": "信心度較低或值得再看一眼的模糊地帶",
        "default_mode": "pick",
    },
    {
        "id": "keep_memory",
        "label": "珍貴回憶",
        "icon": "💎",
        "desc": "值得長久保留的人物、旅行、活動與生活記錄",
        "default_mode": "pick",
    },
]

UTILITY_LABELS = {
    "document",
    "receipt",
    "text",
    "screenshot",
    "qrcode",
    "qr code",
    "barcode",
    "whiteboard",
    "slide",
    "presentation",
    "menu",
    "paper",
    "invoice",
    "ticket",
    "sign",
    "book",
    "page",
    "screen",
    "monitor",
    "computer",
    "chart",
    "diagram",
    "label",
    "price",
    "letter",
    "newspaper",
}

NATIVE_CAMERA_APPS = {"camera", "photos", "相機", "照片", ""}

VERDICT_BASE_SCORE = {
    "delete_strong": 85,
    "delete_likely": 65,
    "borderline": 40,
    "keep": 10,
}


def _load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return default
    return default


def load_event_albums():
    """Return uuid -> album_name from optional EV/proposal.json."""
    prop = _load_json(EV / "proposal.json", None)
    mapping = {}
    if not isinstance(prop, dict):
        return mapping
    for folder in prop.get("folders") or []:
        for alb in folder.get("albums") or []:
            if not alb.get("approved", True):
                continue
            name = (alb.get("name") or "").strip()
            if not name:
                continue
            for it in alb.get("items") or []:
                u = it.get("uuid") if isinstance(it, dict) else it
                if u and u not in mapping:
                    mapping[u] = name
    return mapping


def load_vision_annotations(stacks):
    """Load DC/results/dc_*.json then recheck_*.json and propagate across exact_duplicate stacks."""
    results_dir = DC / "results"
    sheets_dir = DC / "sheets"
    ann = {}
    if results_dir.exists() and sheets_dir.exists():
        for prefix in ("dc", "recheck"):
            for rp in sorted(results_dir.glob(f"{prefix}_*.json")):
                sp = sheets_dir / rp.name
                if not sp.exists():
                    continue
                try:
                    cells = json.loads(sp.read_text()).get("cells") or {}
                    data = json.loads(rp.read_text())
                except Exception:
                    continue
                for it in data.get("items") or []:
                    c = cells.get(str(it.get("cell")))
                    if not c:
                        continue
                    u = c["uuid"]
                    ann[u] = {
                        "uuid": u,
                        "verdict": it["verdict"],
                        "bucket": it["bucket"],
                        "sub_tag": str(it["sub_tag"]).strip(),
                        "topic": str(it["topic"]).strip(),
                        "why": str(it["why"]).strip(),
                        "memory_value": int(it["memory_value"]),
                        "confidence": it["confidence"],
                        "source": f"{rp.stem}#{it['cell']}",
                    }

    # Propagate representative vision annotation to skipped exact_duplicate stack members
    if ann:
        for st in stacks:
            if st.get("kind") != "exact_duplicate":
                continue
            members = [mem["uuid"] for mem in st.get("members") or []]
            rep = st.get("recommended_keep_uuid")
            if rep not in ann:
                rep = next((u for u in members if u in ann), None)
            if not rep:
                continue
            base = ann[rep]
            for u in members:
                if u not in ann:
                    ann[u] = {
                        "uuid": u,
                        "verdict": base["verdict"],
                        "bucket": base["bucket"],
                        "sub_tag": base["sub_tag"],
                        "topic": base["topic"],
                        "why": base["why"],
                        "memory_value": base["memory_value"],
                        "confidence": base["confidence"],
                        "source": f"propagated:{rep}",
                    }
    return ann


def infer_home_country(media):
    c = Counter(m["country"] for m in media if m.get("country"))
    return c.most_common(1)[0][0] if c else None


def item_source_label(m):
    app = (m.get("imported_by_app") or "").strip()
    if app:
        return app
    if not m.get("has_exif_camera", True):
        return "無相機資訊"
    cam = (m.get("camera") or "").strip()
    return cam if cam else "相機拍攝"


def classify_heuristic(m, vm, st_info, ev_album, ev_ann, home_country):
    sc = m.get("apple_scores") or {}
    labels = {str(x).lower() for x in (m.get("apple_labels") or [])}
    is_fav = bool(m.get("favorite"))
    has_albums = bool(m.get("albums"))
    has_faces = (m.get("face_count") or 0) > 0 or bool(m.get("person_uuids"))
    has_pet = (m.get("pet_count") or 0) > 0
    no_exif = not m.get("has_exif_camera", True)
    imp_app = (m.get("imported_by_app") or "").strip()
    is_external_app = bool(imp_app and imp_app.lower() not in NATIVE_CAMERA_APPS)
    is_video = bool(m.get("is_video"))
    size_bytes = int(m.get("size_bytes") or 0)
    dur = m.get("duration")

    is_dark = bool(vm.get("is_dark"))
    is_washed = bool(vm.get("is_washed"))
    is_blurry = bool(vm.get("is_blurry"))
    apple_fail = abs(float(sc.get("failure", 0.0)))
    apple_overall = sc.get("overall")
    apple_sharp = sc.get("sharply_focused")

    # 1. Failed / dark / washed / blurry (unless protected by favorite or event album)
    severe_defect = (
        is_dark
        or is_washed
        or is_blurry
        or apple_fail >= 0.35
        or (apple_overall is not None and apple_overall < 0.08)
    )
    if severe_defect and not is_fav and not ev_album:
        if is_dark:
            sub_tag, why = "過暗誤拍", "畫面過暗且對比極低，疑似誤拍或口袋照"
        elif is_washed:
            sub_tag, why = "過曝白畫面", "畫面過曝缺少細節，疑似誤拍"
        else:
            sub_tag, why = "失焦模糊", "畫面失焦模糊或 Apple 品質分偏低"
        strong = is_dark or is_washed or apple_fail >= 0.50 or (is_blurry and not has_faces)
        return {
            "bucket": "failed_blurry",
            "verdict": "delete_strong" if strong else "delete_likely",
            "sub_tag": sub_tag,
            "topic": "廢片與誤拍",
            "why": why,
            "memory_value": 1 if strong else 2,
            "confidence": "high" if (is_dark or is_washed or apple_fail >= 0.50) else "medium",
            "source": "heuristic",
        }

    # 2. Ephemeral utility (from event-albums utility tag or Apple labels)
    ev_is_util = bool(ev_ann and ev_ann.get("kind") == "utility")
    label_is_util = bool(labels & UTILITY_LABELS)
    if (ev_is_util or label_is_util) and not is_fav and not ev_album:
        sub_tag = (ev_ann.get("event_hint") if ev_is_util and ev_ann.get("event_hint") else "文件收據")
        why = (
            ev_ann.get("scene")
            if ev_is_util and ev_ann.get("scene")
            else "含文件／收據／投影片／條碼標籤，疑似臨時用途照片"
        )
        return {
            "bucket": "ephemeral_utility",
            "verdict": "delete_likely",
            "sub_tag": sub_tag,
            "topic": "臨時功能照",
            "why": why,
            "memory_value": 1,
            "confidence": "medium",
            "source": "heuristic",
        }

    # 3. Downloaded / forwarded without camera EXIF
    if (no_exif and is_external_app) or (
        no_exif and not m.get("has_gps") and not has_faces and not has_pet and not is_fav and not has_albums and not ev_album
    ):
        if not is_fav and not ev_album and not has_faces:
            sub_tag = f"{imp_app} 下載圖" if is_external_app else "無相機資訊圖"
            why = f"無相機 EXIF（來源：{imp_app or '未知匯入'}），疑似轉傳或下載圖片"
            return {
                "bucket": "downloaded_irrelevant",
                "verdict": "delete_likely",
                "sub_tag": sub_tag,
                "topic": imp_app or "外部下載",
                "why": why,
                "memory_value": 2,
                "confidence": "medium",
                "source": "heuristic",
            }

    # 4. Large / very short accidental videos (if not fav/event)
    if is_video and not is_fav and not ev_album and (size_bytes >= 30_000_000 or (dur is not None and dur <= 3.0)):
        short_vid = dur is not None and dur <= 3.0
        return {
            "bucket": "space_hogs_videos",
            "verdict": "delete_likely" if (short_vid and not has_faces) else "borderline",
            "sub_tag": "極短誤錄影片" if short_vid else "大檔案影片",
            "topic": m.get("city") or "大檔案影片",
            "why": (
                f"僅 {dur:.1f} 秒但佔用 {size_bytes / (1024 ** 2):.1f}MB，疑似誤錄短片"
                if short_vid
                else f"佔用 {size_bytes / (1024 ** 2):.1f}MB 的大型影片，建議檢視是否保留"
            ),
            "memory_value": 2 if short_vid else 3,
            "confidence": "medium" if short_vid else "low",
            "source": "heuristic",
        }

    # 5. Strong memory signals
    is_travel = bool(m.get("country") and home_country and m["country"] != home_country)
    ev_is_mem = bool(ev_ann and ev_ann.get("kind") in ("event", "theme"))
    if is_fav or ev_album or has_albums or has_faces or has_pet or ev_is_mem or is_travel:
        if ev_album:
            sub_tag, topic = "活動回憶", ev_album
        elif is_travel:
            sub_tag, topic = "海外旅行", m.get("city") or m.get("country") or "海外旅行"
        elif has_faces:
            sub_tag, topic = "人物回憶", (m.get("person_names") or [None])[0] or m.get("city") or "人物回憶"
        elif has_pet:
            sub_tag, topic = "寵物回憶", "寵物"
        elif ev_is_mem:
            sub_tag, topic = "生活事件", ev_ann.get("event_hint") or "生活回憶"
        else:
            sub_tag, topic = "精選回憶", (m.get("albums") or [None])[0] or "精選回憶"

        why_parts = []
        if is_fav:
            why_parts.append("已標記喜好")
        if ev_album:
            why_parts.append(f"屬於活動「{ev_album}」")
        if has_faces:
            why_parts.append("包含人物臉孔")
        if is_travel:
            why_parts.append(f"海外地點({m['country']})")
        if not why_parts:
            why_parts.append("具相簿或活動記錄")
        return {
            "bucket": "keep_memory",
            "verdict": "keep",
            "sub_tag": sub_tag,
            "topic": topic,
            "why": "、".join(why_parts),
            "memory_value": 5 if (is_fav or ev_album) else 4,
            "confidence": "high" if (is_fav or ev_album or has_faces) else "medium",
            "source": "heuristic",
        }

    # 6. Redundant stack member
    if st_info and st_info["stack_role"] == "redundant":
        return {
            "bucket": "mundane_filler",
            "verdict": "delete_likely",
            "sub_tag": "重複連拍候選",
            "topic": "重複與連拍",
            "why": "與相近照片重複或連拍非最佳張",
            "memory_value": 2,
            "confidence": "medium",
            "source": "heuristic",
        }

    # 7. Casual / Borderline fallback
    if ev_ann and ev_ann.get("kind") == "casual":
        return {
            "bucket": "mundane_filler",
            "verdict": "borderline",
            "sub_tag": ev_ann.get("event_hint") or "日常隨手拍",
            "topic": "日常隨拍",
            "why": ev_ann.get("scene") or "一般日常隨手拍",
            "memory_value": 2,
            "confidence": "low",
            "source": "heuristic",
        }

    return {
        "bucket": "borderline_review",
        "verdict": "borderline",
        "sub_tag": "待人工確認",
        "topic": m.get("city") or m.get("country") or "日常",
        "why": "啟發式規則無法明確歸類，建議人工檢視",
        "memory_value": 3,
        "confidence": "low",
        "source": "heuristic",
    }


def compute_signals_and_score(m, vm, st_info, ev_album, rec):
    sc = m.get("apple_scores") or {}
    signals = []
    score = float(VERDICT_BASE_SCORE.get(rec["verdict"], 40))
    mv = int(rec["memory_value"])
    score += (3 - mv) * 6.0

    if st_info:
        role = st_info["stack_role"]
        kind = st_info["stack_kind"]
        if role == "redundant":
            if kind == "exact_duplicate":
                score += 25.0
                signals.append("重複存檔")
            elif kind == "burst":
                score += 18.0
                signals.append("連拍非最佳")
            else:
                score += 18.0
                signals.append("重拍非最佳")
        elif role == "best":
            score -= 15.0
            signals.append("堆疊最佳張")

    if vm.get("is_dark"):
        score += 10.0
        signals.append("過暗")
    if vm.get("is_washed"):
        score += 10.0
        signals.append("過曝")
    if vm.get("is_blurry"):
        score += 8.0
        signals.append("失焦模糊")
    if abs(float(sc.get("failure", 0.0))) >= 0.35 or (sc.get("overall") is not None and sc["overall"] < 0.12):
        score += 8.0
        signals.append("Apple低分")

    if not m.get("has_exif_camera", True):
        signals.append("無相機EXIF")
    imp_app = (m.get("imported_by_app") or "").strip()
    if imp_app and imp_app.lower() not in NATIVE_CAMERA_APPS:
        signals.append(f"來源:{imp_app}")

    if m.get("is_video"):
        if (m.get("size_bytes") or 0) >= 50_000_000:
            signals.append("大檔案影片")
        if m.get("duration") is not None and m["duration"] <= 3.0:
            signals.append("極短影片")

    if mv <= 2:
        signals.append("低回憶分")

    if m.get("favorite"):
        score -= 30.0
        signals.append("❤️喜好")
    if ev_album:
        score -= 15.0
        signals.append("✨活動")
    if m.get("albums"):
        score -= 10.0
        signals.append("🗂️相簿")
    if m.get("has_adjustments"):
        score -= 10.0
        signals.append("✏️已編輯")
    if (m.get("face_count") or 0) > 0:
        score -= 8.0
        signals.append("👤人物")

    final_score = int(round(max(0.0, min(100.0, score))))
    return signals, final_score


def build_plan(heuristic_only=False):
    media = _load_json(DC / "media.json", [])
    if not media:
        raise SystemExit(f"Missing or empty {DC / 'media.json'}")
    media_map = {m["uuid"]: m for m in media}
    metrics = _load_json(DC / "visual_metrics.json", {})
    stacks = _load_json(DC / "stacks.json", [])
    ev_album_map = load_event_albums()
    ev_annotations = _load_json(EV / "annotations.json", {})
    home_country = infer_home_country(media)

    # Index stacks by uuid
    stack_lookup = {}
    for st in stacks:
        for mem in st.get("members") or []:
            stack_lookup[mem["uuid"]] = {
                "stack_id": st["stack_id"],
                "stack_role": "best" if mem.get("is_best") else "redundant",
                "stack_kind": st["kind"],
            }

    ann = {} if heuristic_only else load_vision_annotations(stacks)
    mode = "vision" if (not heuristic_only and len(ann) > 0) else "heuristic"
    if mode == "vision":
        (DC / "annotations.json").write_text(json.dumps(ann, ensure_ascii=False, indent=1))

    items_out = {}
    topic_counts = defaultdict(lambda: [0, 0])
    source_counts = defaultdict(lambda: [0, 0])

    for m in media:
        u = m["uuid"]
        vm = metrics.get(u) or {}
        st_info = stack_lookup.get(u)
        ev_album = ev_album_map.get(u)
        ev_ann = ev_annotations.get(u) if isinstance(ev_annotations, dict) else None

        if u in ann:
            a = ann[u]
            rec = {
                "bucket": a["bucket"],
                "verdict": a["verdict"],
                "sub_tag": a["sub_tag"],
                "topic": a["topic"],
                "why": a["why"],
                "memory_value": a["memory_value"],
                "confidence": a["confidence"],
                "source": a["source"],
            }
            # Reconcile borderline / large video items into dedicated triage queues
            if rec["verdict"] == "borderline" and rec["confidence"] == "low" and rec["bucket"] != "keep_memory":
                rec["bucket"] = "borderline_review"
            elif (
                m.get("is_video")
                and rec["bucket"] in ("mundane_filler", "borderline_review")
                and ((m.get("size_bytes") or 0) >= 30_000_000 or (m.get("duration") is not None and m["duration"] <= 3.0))
            ):
                rec["bucket"] = "space_hogs_videos"
        else:
            rec = classify_heuristic(m, vm, st_info, ev_album, ev_ann, home_country)

        signals, delete_score = compute_signals_and_score(m, vm, st_info, ev_album, rec)

        items_out[u] = {
            "uuid": u,
            "bucket": rec["bucket"],
            "verdict": rec["verdict"],
            "sub_tag": rec["sub_tag"],
            "topic": rec["topic"],
            "why": rec["why"],
            "memory_value": rec["memory_value"],
            "confidence": rec["confidence"],
            "delete_score": delete_score,
            "signals": signals,
            "stack_id": st_info["stack_id"] if st_info else None,
            "stack_role": st_info["stack_role"] if st_info else None,
            "stack_kind": st_info["stack_kind"] if st_info else None,
            "event_album": ev_album,
            "source": rec["source"],
        }

        sz = int(m.get("size_bytes") or 0)
        if rec["topic"]:
            topic_counts[rec["topic"]][0] += 1
            topic_counts[rec["topic"]][1] += sz
        src_lbl = item_source_label(m)
        source_counts[src_lbl][0] += 1
        source_counts[src_lbl][1] += sz

    # Enrich stacks with media & triage summary per member
    enriched_stacks = []
    for st in stacks:
        e_members = []
        for mem in st.get("members") or []:
            u = mem["uuid"]
            m = media_map.get(u, {})
            t = items_out.get(u, {})
            e_members.append({
                **mem,
                "size_bytes": int(m.get("size_bytes") or 0),
                "width": int(m.get("width") or 0),
                "height": int(m.get("height") or 0),
                "taken_at": m.get("taken_at"),
                "bucket": t.get("bucket"),
                "verdict": t.get("verdict"),
                "delete_score": t.get("delete_score", 0),
                "sub_tag": t.get("sub_tag", ""),
                "why": t.get("why", ""),
            })
        enriched_stacks.append({**st, "members": e_members})

    topics = [
        {"topic": t, "count": cnt, "bytes": b}
        for t, (cnt, b) in sorted(topic_counts.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
    ]
    sources = [
        {"source": s, "count": cnt, "bytes": b}
        for s, (cnt, b) in sorted(source_counts.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
    ]

    triage = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "home_country": home_country,
        "buckets_meta": BUCKETS_META,
        "items": items_out,
        "stacks": enriched_stacks,
        "topics": topics,
        "sources": sources,
    }
    (DC / "triage.json").write_text(json.dumps(triage, ensure_ascii=False, indent=1))
    return triage, media_map, ann


def dump_recheck(triage, ann):
    recheck = []
    mode = triage["mode"]
    for u, it in triage["items"].items():
        if mode == "vision":
            if u not in ann or it["confidence"] == "low" or it["bucket"] == "borderline_review":
                recheck.append(u)
        else:
            if it["confidence"] == "low" or it["bucket"] == "borderline_review":
                recheck.append(u)
    out = DC / "recheck_uuids.json"
    out.write_text(json.dumps(recheck, ensure_ascii=False, indent=1))
    print(f"recheck candidates: {len(recheck)} -> {out}")
    return recheck


def print_stats(triage, media_map, ann):
    items = triage["items"]
    total = len(items)
    total_gb = sum(int(media_map[u].get("size_bytes") or 0) for u in items) / (1024 ** 3)
    print(
        f"mode={triage['mode']} total={total} ({total_gb:.2f}GB) "
        f"vision_annotated={len(ann)} stacks={len(triage['stacks'])} home_country={triage['home_country']}"
    )
    b_cnt = Counter(it["bucket"] for it in items.values())
    b_bytes = defaultdict(int)
    for u, it in items.items():
        b_bytes[it["bucket"]] += int(media_map[u].get("size_bytes") or 0)
    v_cnt = Counter(it["verdict"] for it in items.values())
    print("verdicts:", dict(v_cnt))
    print("buckets:")
    for bm in triage["buckets_meta"]:
        bid = bm["id"]
        if bid == "space_hogs_videos":
            vid_uuids = [u for u in items if media_map[u].get("is_video")]
            cnt = len(vid_uuids)
            mb = sum(int(media_map[u].get("size_bytes") or 0) for u in vid_uuids) / (1024 ** 2)
            print(f"  {bm['icon']} {bid:22s} ({bm['default_mode']:6s}) | {cnt:5d} videos | {mb:8.1f} MB")
        else:
            cnt = b_cnt.get(bid, 0)
            mb = b_bytes.get(bid, 0) / (1024 ** 2)
            print(f"  {bm['icon']} {bid:22s} ({bm['default_mode']:6s}) | {cnt:5d} items  | {mb:8.1f} MB")
    ev_linked = sum(1 for it in items.values() if it.get("event_album"))
    if ev_linked:
        print(f"event_albums linked: {ev_linked} item(s)")


def main():
    ap = argparse.ArgumentParser(description="Build declutter triage plan (triage.json).")
    ap.add_argument("--heuristic-only", action="store_true", help="Ignore vision results and classify heuristically.")
    ap.add_argument("--stats", action="store_true", help="Print bucket/verdict summary stats.")
    ap.add_argument("--dump-recheck", action="store_true", help="Write recheck_uuids.json for low-conf/borderline items.")
    a = ap.parse_args()

    triage, media_map, ann = build_plan(heuristic_only=a.heuristic_only)
    if a.stats or not a.dump_recheck:
        print_stats(triage, media_map, ann)
    if a.dump_recheck:
        dump_recheck(triage, ann)


if __name__ == "__main__":
    main()
