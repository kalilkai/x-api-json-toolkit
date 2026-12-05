#!/usr/bin/env python3
"""Digest helpers for X (Twitter) API v2 search / counts JSON: cache, dedup, rank, report.

This script never calls X. You fetch results yourself (curl, an SDK, an export) and save the
JSON; it normalizes posts, dedups by post id, ranks by engagement and writes a Markdown report
with the numbers filled in. Views, summaries and "gap" sections are left as blanks for the human
(or any tool) to complete from the same sources.

Usage:
  python3 topic_digest.py ingest --posts raw/a.json raw/b.json --cache cache/
  python3 topic_digest.py counts --counts raw/c1.json raw/c2.json --cache cache/
  python3 topic_digest.py report --cache cache/ --out report.md \\
      --topic "TOPIC" --window "YYYY-MM-DD to YYYY-MM-DD"
  python3 topic_digest.py build --posts ... --counts ... --cache cache/ --out report.md \\
      --topic "TOPIC" --window "..."
Add --tz Asia/Taipei (or $DIGEST_TZ) to show local times; default UTC.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import os
from zoneinfo import ZoneInfo

from x_normalize import parse_time  # noqa: E402

TZ = ZoneInfo(os.environ.get("DIGEST_TZ", "UTC"))


def _set_tz(name: str) -> None:
    global TZ
    TZ = ZoneInfo(name)
    import x_normalize
    x_normalize.TZ = TZ


def _now_local() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _atomic_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _as_pages(raw: Any) -> list[dict]:
    if isinstance(raw, list) and all(isinstance(x, dict) for x in raw):
        if raw and ("data" in raw[0] or "meta" in raw[0] or "includes" in raw[0]):
            return raw
        # already a list of posts
        return [{"data": raw, "meta": {}}]
    if isinstance(raw, dict):
        if "pages" in raw:
            pages = raw["pages"]
            if raw.get("complete") is True and pages and isinstance(pages[-1], dict):
                pages = list(pages)
                last = dict(pages[-1])
                last.setdefault("meta", {})
                pages[-1] = last
            return pages
        if "data" in raw or "meta" in raw:
            return [raw]
        if "id" in raw and ("text" in raw or "public_metrics" in raw):
            return [{"data": [raw], "meta": {}}]
    raise SystemExit(f"unrecognized JSON shape in input")


def _user_index(page: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    inc = page.get("includes") or {}
    for u in inc.get("users") or []:
        if u.get("id"):
            out[str(u["id"])] = u
    return out


def _metrics(p: dict) -> dict[str, int]:
    m = p.get("public_metrics") or {}
    likes = int(m.get("like_count") or 0)
    replies = int(m.get("reply_count") or 0)
    quotes = int(m.get("quote_count") or 0)
    reposts = int(m.get("retweet_count") or m.get("repost_count") or 0)
    bookmarks = int(m.get("bookmark_count") or 0)
    impressions = int(m.get("impression_count") or 0)
    return {
        "likes": likes,
        "reposts": reposts,
        "replies": replies,
        "quotes": quotes,
        "bookmarks": bookmarks,
        "impressions": impressions,
        "engagement": likes + reposts + replies + quotes,
    }


def _is_retweet(p: dict) -> bool:
    refs = p.get("referenced_tweets") or p.get("referenced_posts") or []
    if any((r or {}).get("type") in {"retweeted", "reposted"} for r in refs):
        return True
    text = (p.get("text") or "").lstrip()
    return text.startswith("RT @")


def normalize_post(p: dict, users: dict[str, dict], source: str) -> dict | None:
    pid = str(p.get("id") or p.get("id_str") or "")
    if not pid:
        return None
    author = users.get(str(p.get("author_id") or ""), {})
    username = (
        p.get("username")
        or author.get("username")
        or (p.get("author") or {}).get("username")
        or ""
    )
    name = p.get("name") or author.get("name") or ""
    tp = parse_time(p.get("created_at") or p.get("created_at_local"))
    if tp is None:
        return None
    mets = _metrics(p)
    article = p.get("article") or {}
    title = article.get("title") if isinstance(article, dict) else None
    return {
        "id": pid,
        "username": username.lstrip("@"),
        "name": name,
        "url": p.get("url") or (f"https://x.com/{username}/status/{pid}" if username else f"https://x.com/i/status/{pid}"),
        "created_at_utc": p.get("created_at"),
        "created_at_local": tp.strftime("%Y-%m-%d %H:%M"),
        "text": p.get("text") or "",
        "lang": p.get("lang"),
        "conversation_id": str(p.get("conversation_id") or pid),
        "is_retweet": _is_retweet(p),
        "is_reply": bool(p.get("in_reply_to_user_id"))
        or any((r or {}).get("type") == "replied_to" for r in (p.get("referenced_tweets") or p.get("referenced_posts") or [])),
        "is_quote": any((r or {}).get("type") == "quoted" for r in (p.get("referenced_tweets") or p.get("referenced_posts") or [])),
        "article_title": title,
        "source_file": source,
        **mets,
    }


def _cache_paths(cache: Path) -> dict[str, Path]:
    return {
        "posts": cache / "posts.json",
        "index": cache / "post_id_index.json",
        "counts": cache / "counts.json",
        "meta": cache / "meta.json",
    }


def _load_cache_list(path: Path) -> list:
    if not path.exists():
        return []
    data = _load_json(path)
    return data if isinstance(data, list) else []


def _load_cache_dict(path: Path) -> dict:
    if not path.exists():
        return {}
    data = _load_json(path)
    return data if isinstance(data, dict) else {}


def cmd_ingest(args: argparse.Namespace) -> None:
    cache = Path(args.cache)
    paths = _cache_paths(cache)
    posts = {str(p["id"]): p for p in _load_cache_list(paths["posts"]) if p.get("id")}
    index = _load_cache_dict(paths["index"])
    added = skipped = bad = 0
    page_notes = []
    for f in args.posts:
        path = Path(f)
        raw = _load_json(path)
        try:
            pages = _as_pages(raw)
        except SystemExit as e:
            raise SystemExit(f"{path}: {e}")
        last_meta = (pages[-1].get("meta") or {}) if pages else {}
        next_token = last_meta.get("next_token") or last_meta.get("next_token".upper())
        page_notes.append({
            "file": str(path),
            "pages": len(pages),
            "result_count": sum(len(pg.get("data") or []) for pg in pages),
            "has_next_token": bool(next_token),
        })
        for pg in pages:
            users = _user_index(pg)
            for it in pg.get("data") or []:
                n = normalize_post(it, users, path.name)
                if n is None:
                    bad += 1
                    continue
                pid = n["id"]
                if pid in posts and not args.force:
                    skipped += 1
                    continue
                posts[pid] = n
                index[pid] = {
                    "id": pid,
                    "first_seen": index.get(pid, {}).get("first_seen") or _now_local(),
                    "source_file": path.name,
                }
                added += 1
    out = sorted(posts.values(), key=lambda x: (-int(x.get("engagement") or 0), x.get("created_at_local") or ""))
    _atomic_write(paths["posts"], out)
    _atomic_write(paths["index"], index)
    meta = _load_cache_dict(paths["meta"])
    meta["ingest"] = {
        "checked_at": _now_local(),
        "added": added,
        "skipped_existing": skipped,
        "dropped_bad": bad,
        "total": len(out),
        "pages": page_notes,
        "incomplete_pages": [x["file"] for x in page_notes if x["has_next_token"]],
    }
    _atomic_write(paths["meta"], meta)
    print(json.dumps(meta["ingest"], ensure_ascii=False, indent=2))


def _normalize_counts(raw: Any, source: str) -> dict:
    if isinstance(raw, dict) and "queries" in raw:
        return raw
    data = raw.get("data") if isinstance(raw, dict) else raw
    meta = (raw.get("meta") or {}) if isinstance(raw, dict) else {}
    query = raw.get("query") if isinstance(raw, dict) else None
    buckets = []
    for b in data or []:
        if not isinstance(b, dict):
            continue
        buckets.append({
            "start": b.get("start"),
            "end": b.get("end"),
            "tweet_count": int(b.get("tweet_count") or b.get("count") or 0),
        })
    return {
        "query": query or source,
        "source_file": source,
        "total_tweet_count": int(meta.get("total_tweet_count") or sum(x["tweet_count"] for x in buckets)),
        "buckets": buckets,
        "note": "Recent-counts endpoints only cover the last 7 days; buckets are UTC.",
    }


def cmd_counts(args: argparse.Namespace) -> None:
    cache = Path(args.cache)
    paths = _cache_paths(cache)
    existing = _load_cache_list(paths["counts"])
    by_key = {(c.get("query"), c.get("source_file")): c for c in existing}
    for f in args.counts:
        path = Path(f)
        raw = _load_json(path)
        # allow a list of count payloads
        payloads = raw if isinstance(raw, list) and raw and isinstance(raw[0], dict) and ("data" in raw[0] or "query" in raw[0]) else [raw]
        for i, item in enumerate(payloads):
            rec = _normalize_counts(item, path.name if len(payloads) == 1 else f"{path.name}#{i}")
            if item.get("query") and not (isinstance(item, dict) and item.get("data") is None and "query" in item and "buckets" in item):
                rec["query"] = item.get("query") or rec["query"]
            # prefer explicit query from wrapper {query, result}
            if isinstance(item, dict) and "result" in item:
                rec = _normalize_counts(item["result"], path.name)
                rec["query"] = item.get("query") or rec["query"]
            by_key[(rec["query"], rec["source_file"])] = rec
    out = list(by_key.values())
    _atomic_write(paths["counts"], out)
    meta = _load_cache_dict(paths["meta"])
    meta["counts"] = {"checked_at": _now_local(), "series": len(out)}
    _atomic_write(paths["meta"], meta)
    print(json.dumps({"series": len(out), "queries": [c["query"] for c in out]}, ensure_ascii=False, indent=2))


def _fmt_int(n: int) -> str:
    return f"{n:,}"


def _bucket_local(iso: str | None) -> str:
    if not iso:
        return ""
    t = parse_time(iso)
    return t.strftime("%Y-%m-%d %H:%M") if t else iso


def _heat_markdown(counts: list[dict]) -> str:
    if not counts:
        return "(No post-count JSON. The recent-counts endpoint only covers 7 days; do not estimate older daily numbers.)\n"
    parts = [
        f"The recent-counts endpoint covers **only the last 7 days**, bucketed by **UTC day**. Local time ({TZ.key}) is shown alongside. Older days have no daily counts and must not be estimated.",
        "",
    ]
    for c in counts:
        parts.append(f"### Query: `{c.get('query')}`")
        parts.append("")
        parts.append(f"- 7-day total: {_fmt_int(int(c.get('total_tweet_count') or 0))} posts (source file: {c.get('source_file')})")
        parts.append("")
        parts.append(f"| UTC bucket | Local bucket ({TZ.key}) | Posts |")
        parts.append("|---|---|---:|")
        for b in c.get("buckets") or []:
            parts.append(
                f"| {b.get('start') or ''} -> {b.get('end') or ''} | "
                f"{_bucket_local(b.get('start'))} -> {_bucket_local(b.get('end'))} | "
                f"{_fmt_int(int(b.get('tweet_count') or 0))} |"
            )
        parts.append("")
    return "\n".join(parts)


def _top_posts(posts: list[dict], top: int, include_replies: bool, include_retweets: bool) -> list[dict]:
    rows = []
    for p in posts:
        if p.get("is_retweet") and not include_retweets:
            continue
        if p.get("is_reply") and not p.get("is_quote") and not include_replies:
            continue
        rows.append(p)
    rows.sort(key=lambda x: (-int(x.get("engagement") or 0), -int(x.get("impressions") or 0)))
    return rows[:top]


def _posts_markdown(rows: list[dict]) -> str:
    if not rows:
        return "(No rankable posts in the cache. Do not estimate.)\n"
    lines = [
        f"Engagement = likes + reposts + replies + quotes. Times are {TZ.key}. Ranking covers only the posts in your cache, not the whole platform.",
        "",
        f"| # | Account | Time ({TZ.key}) | Likes | Reposts | Replies | Quotes | Engagement | Impressions | Link | Excerpt |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for i, p in enumerate(rows, 1):
        text = (p.get("article_title") or p.get("text") or "").replace("|", "\\|").replace("\n", " ")
        if len(text) > 80:
            text = text[:77] + "..."
        user = p.get("username") or "?"
        lines.append(
            f"| {i} | @{user} | {p.get('created_at_local') or ''} | "
            f"{_fmt_int(p.get('likes') or 0)} | {_fmt_int(p.get('reposts') or 0)} | "
            f"{_fmt_int(p.get('replies') or 0)} | {_fmt_int(p.get('quotes') or 0)} | "
            f"{_fmt_int(p.get('engagement') or 0)} | {_fmt_int(p.get('impressions') or 0)} | "
            f"{p.get('url')} | {text} |"
        )
    lines.append("")
    return "\n".join(lines)


def _gap_starter(meta: dict, counts: list[dict], posts: list[dict]) -> str:
    lines = [
        "Auto-listed from cache state. 'Not fetched' is not the same as 'does not exist'.",
        "",
    ]
    ingest = meta.get("ingest") or {}
    incomplete = ingest.get("incomplete_pages") or []
    if incomplete:
        lines.append(f"- The last page of these input files still has a `next_token` (pagination not finished): {', '.join(incomplete)}")
    else:
        lines.append("- No unfinished `next_token` detected (pages you never saved cannot be detected).")
    if counts:
        lines.append("- Daily counts cover only the last 7 days; older days need another source.")
    else:
        lines.append("- No post-count JSON, so the daily trend is missing.")
    lines.append(f"- {len(posts)} posts in the cache after dedup; top posts are ranked within this sample only.")
    if ingest.get("dropped_bad"):
        lines.append(f"- {ingest['dropped_bad']} posts were dropped for a missing id or an unparseable/zoneless timestamp.")
    lines.append("")
    return "\n".join(lines)


def cmd_report(args: argparse.Namespace) -> None:
    cache = Path(args.cache)
    paths = _cache_paths(cache)
    posts = _load_cache_list(paths["posts"])
    counts = _load_cache_list(paths["counts"])
    meta = _load_cache_dict(paths["meta"])
    top = _top_posts(posts, args.top, args.include_replies, args.include_retweets)
    topic = args.topic or "(no topic)"
    window = args.window or "(no window)"
    md = f"""# {topic} - discussion digest

- Window: {window}
- Generated: {_now_local()} ({TZ.key})
- Numbers are filled in by topic_digest.py from the cache; the sections marked TODO are for you.

## Volume trend

{_heat_markdown(counts)}
## Mainstream views

<!-- TODO: summarize from the same sources, each with source and date. Do not add numbers that are not in the cache. -->

- 

## Counter-views

<!-- TODO: objections, caveats, sample bias, risks, each with source and date. -->

- 

## Top posts by engagement

{_posts_markdown(top)}
## Under-covered angles

<!-- TODO: 3-5 angles; say why current discussion barely covers each and point to a checkable source. -->

1. 

## Data gaps

{_gap_starter(meta, counts, posts)}
"""
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    summary = {
        "out": str(out),
        "topic": topic,
        "cached_posts": len(posts),
        "top": len(top),
        "count_series": len(counts),
        "written_at": _now_local(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_build(args: argparse.Namespace) -> None:
    cmd_ingest(args)
    if args.counts:
        cmd_counts(args)
    cmd_report(args)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tz", default=os.environ.get("DIGEST_TZ", "UTC"), help="IANA timezone for displayed times (default UTC)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_io(sp, counts=False, report=False):
        sp.add_argument("--cache", required=True)
        if not report:
            sp.add_argument("--posts", nargs="+", default=[])
            if counts or sp.prog.endswith("counts") or True:
                pass
        sp.add_argument("--force", action="store_true", help="overwrite cached posts with the same id")

    ing = sub.add_parser("ingest", help="merge post search JSON into cache")
    ing.add_argument("--posts", nargs="+", required=True)
    ing.add_argument("--cache", required=True)
    ing.add_argument("--force", action="store_true")
    ing.set_defaults(func=cmd_ingest)

    co = sub.add_parser("counts", help="merge count JSON into cache")
    co.add_argument("--counts", nargs="+", required=True)
    co.add_argument("--cache", required=True)
    co.set_defaults(func=cmd_counts)

    rep = sub.add_parser("report", help="write Markdown skeleton")
    rep.add_argument("--cache", required=True)
    rep.add_argument("--out", required=True)
    rep.add_argument("--topic", default="")
    rep.add_argument("--window", default="")
    rep.add_argument("--top", type=int, default=10)
    rep.add_argument("--include-replies", action="store_true")
    rep.add_argument("--include-retweets", action="store_true")
    rep.set_defaults(func=cmd_report)

    bu = sub.add_parser("build", help="ingest + counts + report")
    bu.add_argument("--posts", nargs="+", required=True)
    bu.add_argument("--counts", nargs="*")
    bu.add_argument("--cache", required=True)
    bu.add_argument("--out", required=True)
    bu.add_argument("--topic", default="")
    bu.add_argument("--window", default="")
    bu.add_argument("--top", type=int, default=10)
    bu.add_argument("--include-replies", action="store_true")
    bu.add_argument("--include-retweets", action="store_true")
    bu.add_argument("--force", action="store_true")
    bu.set_defaults(func=cmd_build)

    args = p.parse_args()
    _set_tz(args.tz)
    args.func(args)


if __name__ == "__main__":
    main()
