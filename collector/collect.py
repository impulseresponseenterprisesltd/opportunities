"""Collect opportunities and write site/data/opportunities.json.

    python collector/collect.py                  collect everything
    python collector/collect.py --only UKRI      refresh one source, keep the rest
"""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core import CATEGORIES, Fetcher, deduplicate, is_live
from sources import SOURCES, Context, run_all

DATA_FILE = Path(__file__).resolve().parent.parent / "site" / "data" / "opportunities.json"
DETAILS_FILE = Path(__file__).resolve().parent / "details.json"  # deadlines already looked up


def load(path, empty):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty


def build(previous, results, sources, now):
    """Combine new results with the last run and return the new data file."""
    today = now.date()
    old_by_source, old_status = {}, {s["name"]: s for s in previous["sources"]}
    for item in previous["items"]:
        old_by_source.setdefault(item["source"], []).append(item)
    first_seen = {item["id"]: item["first_seen"] for item in previous["items"] if item.get("first_seen")}

    items, status = [], []
    for source in sources:
        old = old_by_source.get(source.name, [])
        fresh, error = results.get(source.name, ([], None))
        ran = source.name in results
        if ran and not error and not fresh:
            error = "The source answered but had no listings"
        if ran and not error:
            fresh_ids = {item["id"] for item in fresh}
            limit = (today - timedelta(days=source.keep_days)).isoformat()
            found = fresh + [i for i in old if not source.complete and i["id"] not in fresh_ids
                             and i.get("first_seen", limit) >= limit]
            updated = now.isoformat(timespec="seconds")
        else:
            found = old  # keep the last good copy
            updated = old_status.get(source.name, {}).get("updated")
        items += found
        status.append({"name": source.name, "home": source.home, "credit": source.credit,
                       "ok": not error if ran else old_status.get(source.name, {}).get("ok", False),
                       "updated": updated, "fetched": len(fresh),
                       **({"error": error} if error else {})})

    for item in items:
        item["first_seen"] = first_seen.get(item["id"], today.isoformat())
    live = [item for item in items if is_live(item, today)]
    live = deduplicate(live, {s.name for s in sources if s.news})
    live.sort(key=lambda i: (i["deadline"] or "9999", i["title"].lower()))
    shown = Counter(item["source"] for item in live)
    for entry in status:
        entry["count"] = shown[entry["name"]]
    return {"updated": now.isoformat(timespec="seconds"), "categories": CATEGORIES,
            "sources": status, "items": live}


def report(data):
    print(f"\n{'Source':<28}{'fetched':>8}{'shown':>7}  status")
    for s in data["sources"]:
        print(f"{s['name']:<28}{s['fetched']:>8}{s['count']:>7}  {'ok' if s['ok'] else 'FAILED: ' + s.get('error', 'not run')}")
    counts = Counter(c for item in data["items"] for c in item["categories"])
    dated = Counter(c for item in data["items"] if item["deadline"] for c in item["categories"])
    print(f"\n{'Category':<28}{'shown':>8}{'dated':>7}")
    for key, label in CATEGORIES.items():
        print(f"{label:<28}{counts[key]:>8}{dated[key]:>7}")
    print(f"\n{len(data['items'])} listings in total")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", action="append", metavar="SOURCE", help="refresh just this source (repeatable)")
    parser.add_argument("--details", type=int, default=20, help="most detail pages to open per source")
    parser.add_argument("--output", type=Path, default=DATA_FILE)
    args = parser.parse_args()

    unknown = set(args.only or []) - {s.name for s in SOURCES}
    if unknown:
        parser.error(f"unknown source: {', '.join(unknown)}")
    chosen = [s for s in SOURCES if not args.only or s.name in args.only]
    now = datetime.now(timezone.utc)
    previous = load(args.output, {"items": [], "sources": []})
    ctx = Context(Fetcher(), now.date(), load(DETAILS_FILE, {}), args.details)
    results = run_all(ctx, chosen)
    if all(error for _, error in results.values()) and not args.only:
        print("Every source failed, so the old data was kept.", file=sys.stderr)
        for name, (_, error) in results.items():
            print(f"  {name}: {error}", file=sys.stderr)
        return 1
    data = build(previous, results, SOURCES, now)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    # One listing per line keeps the daily changes in Git small.
    head = json.dumps({k: v for k, v in data.items() if k != "items"}, ensure_ascii=False)
    rows = ",\n".join(json.dumps(i, ensure_ascii=False, separators=(",", ":")) for i in data["items"])
    temporary.write_text(f'{head[:-1]}, "items": [\n{rows}\n]}}\n', encoding="utf-8")
    temporary.replace(args.output)
    oldest = (now.date() - timedelta(days=90)).isoformat()
    known = sorted((k, v) for k, v in ctx.details.items() if v["seen"] >= oldest)
    DETAILS_FILE.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in known) + "\n}\n",
                            encoding="utf-8")
    report(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
