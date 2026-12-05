#!/usr/bin/env python3
"""Normalize paged X results into one JSON list and refuse incomplete data.

Does not call X; you fetch the pages yourself.

  python3 x_normalize.py users pages.json -o following.json [--prev old.json] [--min 1]
  python3 x_normalize.py posts pages.json -o posts.json

Input: a JSON list of page objects ({"data":[...],"meta":{"next_token":..}})
or {"pages":[...], "complete":true}. Last page must have no next_token
(or top-level complete:true), otherwise the run is incomplete.
Checks: missing id, missing username (users), unparseable created_at (posts),
duplicate ids (deduped, counted), empty result, count < --min, count dropping
more than --max-drop (default 0.2) vs --prev.
Exit 0: output written atomically (temp + rename). Exit 3: checks failed,
output NOT touched. Report (JSON; times in $DIGEST_TZ, default UTC) always goes to stderr
or --report.
"""
import argparse, json, os, sys, tempfile
from datetime import datetime
from zoneinfo import ZoneInfo
TZ = ZoneInfo(os.environ.get("DIGEST_TZ", "UTC"))

def parse_time(v):
    if not v: return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        try: d = datetime.strptime(str(v), "%a %b %d %H:%M:%S %z %Y")
        except ValueError: return None
    if d.tzinfo is None: return None  # ambiguous zone: do not guess
    return d.astimezone(TZ)

def load_pages(path):
    raw = json.load(sys.stdin if path == "-" else open(path, encoding="utf-8"))
    flag = None
    if isinstance(raw, dict):
        flag = raw.get("complete")
        raw = raw.get("pages", [raw])
    return raw, flag

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("kind", choices=["users", "posts"])
    p.add_argument("input")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--prev", help="previous normalized file for anomaly check")
    p.add_argument("--min", type=int, default=1)
    p.add_argument("--max-drop", type=float, default=0.2)
    p.add_argument("--report")
    a = p.parse_args()
    pages, flag = load_pages(a.input)
    errs, warn, seen, out = [], [], set(), []
    dup = no_id = no_user = bad_time = 0
    if not isinstance(pages, list) or not all(isinstance(x, dict) for x in pages):
        errs.append("pages must be a list of objects")
        pages = [x for x in pages if isinstance(x, dict)] if isinstance(pages, list) else []
    last = pages[-1] if pages else {}
    last_token = (last.get("meta") or {}).get("next_token")
    has_meta = isinstance(last.get("meta"), dict)
    def expansion_only(pg):
        # X returns 200 + errors[] when an expanded reference (e.g. a deleted
        # referenced tweet) is gone; the page's own data is still complete.
        e = pg.get("errors")
        return (not pg.get("error") and isinstance(e, list) and e and "data" in pg
                and all(isinstance(x, dict) and str(x.get("type", "")).endswith("/resource-not-found")
                        and "." in str(x.get("parameter", "")) for x in e))
    exp_pages = [x for x in pages if x.get("errors") and expansion_only(x)]
    if exp_pages:
        ids = [str(e.get("resource_id") or e.get("value")) for x in exp_pages for e in x["errors"]]
        warn.append(f"{len(exp_pages)} pages had expansion-only not-found errors (kept data): {', '.join(ids)}")
    err_pages = sum(1 for x in pages if (x.get("error") or x.get("errors")) and not expansion_only(x))
    if err_pages: errs.append(f"{err_pages} pages contain error/errors")
    if last_token: errs.append("last page still has next_token (complete:true does not override)")
    if flag is False: errs.append("complete=false")
    if not last_token and not has_meta and flag is not True:
        errs.append("last page has no meta and no complete:true; cannot prove pagination finished")
    complete = not last_token and flag is not False and (has_meta or flag is True) and not err_pages
    for pg in pages:
        items = pg.get("data", [])
        for it in items or []:
            i = str(it.get("id") or it.get("id_str") or "")
            if not i: no_id += 1; continue
            if i in seen: dup += 1; continue
            seen.add(i)
            if a.kind == "users":
                u = it.get("username") or it.get("screen_name") or it.get("handle")
                if not isinstance(u, str) or not u.strip().lstrip("@"): no_user += 1
                else: it = {**it, "username": u.strip().lstrip("@")}
            if a.kind == "posts":
                t = parse_time(it.get("created_at"))
                if t is None: bad_time += 1
                else: it = {**it, "created_at_local": t.isoformat()}
            out.append(it)
    if no_id: errs.append(f"{no_id} items without id")
    if no_user: errs.append(f"{no_user} users without username")
    if bad_time: errs.append(f"{bad_time} posts with missing/unparseable/zoneless created_at")
    if dup: warn.append(f"{dup} duplicate ids dropped")
    if len(out) < a.min: errs.append(f"count {len(out)} < min {a.min}")
    if a.prev and os.path.exists(a.prev):
        n0 = len(json.load(open(a.prev, encoding="utf-8")))
        if n0 and len(out) < n0 * (1 - a.max_drop):
            errs.append(f"count dropped {n0} -> {len(out)} (> {a.max_drop:.0%})")
    rep = {"checked_at": datetime.now(TZ).isoformat(), "kind": a.kind, "pages": len(pages),
           "complete": complete, "count": len(out), "errors": errs, "warnings": warn,
           "written": not errs, "output": a.output}
    s = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.report: open(a.report, "w", encoding="utf-8").write(s + "\n")
    print(s, file=sys.stderr)
    if errs: sys.exit(3)
    d = os.path.dirname(os.path.abspath(a.output))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".norm-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, a.output)

if __name__ == "__main__": main()
