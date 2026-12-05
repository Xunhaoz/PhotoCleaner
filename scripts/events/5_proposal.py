"""Generic declarative proposal compiler & verifier for event albums.

Usage:
  uv run scripts/events/5_proposal.py --apply-spec data/events/proposal_spec.json --stats
  uv run scripts/events/5_proposal.py --stats
  uv run scripts/events/5_proposal.py --dry-run

The coordinator agent generates a library-specific `proposal_spec.json` after reading
`timeline_digest.json`, then runs `--apply-spec` to deterministically build `proposal.json`
with zero duplicate assignments and automatic rescued-NoGPS tagging.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "data" / "events"
PROPOSAL = EV / "proposal.json"


def in_range(dt, lo, hi):
    if not dt:
        return False
    d = dt[:10]
    if lo and d < lo:
        return False
    if hi and d > hi:
        return False
    return True


def match_clause(m, a, clause):
    if clause.get("include_uuids") and m["uuid"] in clause["include_uuids"]:
        return True
    if clause.get("exclude_uuids") and m["uuid"] in clause["exclude_uuids"]:
        return False

    kinds = clause.get("kinds") or ["event", "theme"]
    if a["kind"] not in kinds:
        return False

    dr = clause.get("date_range")
    if dr and not in_range(m.get("taken_at"), dr[0], dr[1]):
        return False

    ex_hints = clause.get("exclude_hints") or []
    if any(k in a["event_hint"] for k in ex_hints):
        return False

    signals = []
    if clause.get("hints_any"):
        signals.append(any(k in a["event_hint"] for k in clause["hints_any"]))
    if clause.get("hints_exact"):
        signals.append(a["event_hint"] in clause["hints_exact"])
    if clause.get("scene_any"):
        signals.append(any(k in a["scene"] for k in clause["scene_any"]))
    if clause.get("countries"):
        signals.append(m.get("country") in clause["countries"])
    if clause.get("cities"):
        signals.append(m.get("city") in clause["cities"])
    if clause.get("persons"):
        signals.append(bool(set(m.get("persons") or []) & set(clause["persons"])))

    if not signals:
        return bool(dr)
    return all(signals) if clause.get("require_all") else any(signals)


def match_album(m, a, alb_spec):
    if alb_spec.get("match_any"):
        return any(match_clause(m, a, c) for c in alb_spec["match_any"])
    if alb_spec.get("match"):
        return match_clause(m, a, alb_spec["match"])
    return False


def compile_spec(spec_path: Path):
    spec = json.loads(spec_path.read_text())
    media = json.loads((EV / "media.json").read_text())
    ann = json.loads((EV / "annotations.json").read_text())
    media_map = {m["uuid"]: m for m in media}

    out_folders = []
    ordered_albums = []
    for f in spec.get("folders", []):
        out_albs = []
        for a in f.get("albums", []):
            alb_out = {
                "id": a["id"],
                "name": a["name"],
                "approved": bool(a.get("approved", True)),
                "reason": a.get("reason", ""),
                "items": [],
            }
            out_albs.append(alb_out)
            ordered_albums.append((a, alb_out))
        out_folders.append({"id": f["id"], "name": f["name"], "albums": out_albs})

    for m in media:
        u = m["uuid"]
        a = ann.get(u)
        if not a or a["kind"] in ("utility", "unclear"):
            continue
        for alb_spec, alb_out in ordered_albums:
            if match_album(m, a, alb_spec):
                cr = alb_spec.get("core_range")
                dt = (m.get("taken_at") or "")[:10]
                if cr and not m["has_gps"] and dt and not in_range(dt, cr[0], cr[1]):
                    tag = "rescued_nogps"
                elif a["confidence"] != "high":
                    tag = "low_conf"
                elif not m["has_gps"]:
                    tag = "nogps"
                else:
                    tag = "core"
                alb_out["items"].append({"uuid": u, "tag": tag})
                break

    for _, alb_out in ordered_albums:
        dates = sorted(
            media_map[it["uuid"]]["taken_at"][:10]
            for it in alb_out["items"]
            if media_map[it["uuid"]].get("taken_at")
        )
        alb_out["date_range"] = [dates[0], dates[-1]] if dates else [None, None]
        alb_out["video_count"] = sum(1 for it in alb_out["items"] if media_map[it["uuid"]]["is_video"])

    prop = {
        "root_folder": spec.get("root_folder", "✨ 活動整理"),
        "folders": out_folders,
    }
    PROPOSAL.write_text(json.dumps(prop, ensure_ascii=False, indent=1))
    return prop


def print_stats(dry_run=False):
    media = {m["uuid"]: m for m in json.loads((EV / "media.json").read_text())}
    ann = json.loads((EV / "annotations.json").read_text()) if (EV / "annotations.json").exists() else {}
    prop = json.loads(PROPOSAL.read_text())

    seen = set()
    dups = 0
    invalid = 0
    total_albums = 0
    approved_albums = 0

    if dry_run:
        print(f"DRY RUN -> Root folder: {prop.get('root_folder') or '(top-level)'}")

    for f in prop["folders"]:
        albs = [a for a in f["albums"] if (not dry_run or (a.get("approved", True) and a["items"]))]
        if dry_run and not albs:
            continue
        f_cnt = sum(len(a["items"]) for a in albs)
        print(f"\n📁 {f['name']} ({len(albs)} albums, {f_cnt} items)")
        for a in albs:
            total_albums += 1
            if a.get("approved", True) and a["items"]:
                approved_albums += 1
            tags = Counter(it.get("tag", "core") for it in a["items"])
            for it in a["items"]:
                u = it["uuid"]
                if u not in media:
                    invalid += 1
                if u in seen:
                    dups += 1
                seen.add(u)
            dates = sorted(media[it["uuid"]]["taken_at"][:10] for it in a["items"] if it["uuid"] in media and media[it["uuid"]].get("taken_at"))
            dr = f"{dates[0]}..{dates[-1]}" if dates else ""
            vids = sum(1 for it in a["items"] if it["uuid"] in media and media[it["uuid"]]["is_video"])
            resc = f" [跨日撈回:{tags['rescued_nogps']}]" if tags["rescued_nogps"] else ""
            mark = "☑" if a.get("approved", True) else "☐"
            print(f"   {mark} {a['name']:30s} | {len(a['items']):4d} 筆 (🎬{vids:2d}) | {dr}{resc}")

    unassigned = [u for u in media if u not in seen]
    un_kinds = Counter(ann[u]["kind"] for u in unassigned if u in ann)
    un_events = Counter(ann[u]["event_hint"] for u in unassigned if u in ann and ann[u]["kind"] == "event")
    print(f"\nSummary: {len(prop['folders'])} folders, {total_albums} albums ({approved_albums} approved), {len(seen)}/{len(media)} assigned (dups={dups}, invalid={invalid})")
    if not dry_run:
        print(f"Unassigned: {len(unassigned)} -> {dict(un_kinds)}")
        print("Top unassigned event_hints:", un_events.most_common(20))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply-spec", type=Path, help="Compile declarative proposal_spec.json -> proposal.json")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.apply_spec:
        compile_spec(a.apply_spec)
    if a.dry_run:
        print_stats(dry_run=True)
    elif a.stats or not a.apply_spec:
        print_stats(dry_run=False)


if __name__ == "__main__":
    main()
