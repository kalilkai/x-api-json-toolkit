#!/bin/sh
# Offline smoke test against bundled fixtures (no network, no API key).
set -e
cd "$(dirname "$0")/.."
T=$(mktemp -d)
python3 topic_digest.py --help >/dev/null
python3 x_normalize.py --help >/dev/null
python3 topic_digest.py --tz Asia/Taipei build \
  --posts tests/fixtures/search_page1.json --counts tests/fixtures/counts.json \
  --cache "$T/cache" --out "$T/report.md" --topic widgets --window "2026-01-02 to 2026-01-04" >/dev/null
grep -q "alice_example" "$T/report.md"
grep -q "7-day total: 200" "$T/report.md"
! grep -q "retweeted text" "$T/report.md"          # retweets are excluded by default
grep -q "2026-01-02 18:00" "$T/report.md"          # 10:00Z shown in Asia/Taipei
# incomplete pagination (last page still has next_token) must be refused with exit 3 ...
rc=0; python3 x_normalize.py users tests/fixtures/users_incomplete.json -o "$T/u.json" 2>/dev/null || rc=$?
[ "$rc" -eq 3 ] || { echo "expected exit 3, got $rc"; exit 1; }
[ ! -e "$T/u.json" ] || { echo "output must not be written"; exit 1; }
# ... and a complete one passes and dedups
python3 x_normalize.py users tests/fixtures/users_complete.json -o "$T/u.json" 2>/dev/null
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert [x['id'] for x in d]==['1','2','3'], d" "$T/u.json"
echo "smoke ok"
