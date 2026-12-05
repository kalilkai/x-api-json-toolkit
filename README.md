# x-api-json-toolkit

Two small, dependency-free scripts for working with **saved X (Twitter) API v2 JSON**. They never call X themselves and need no API keys: fetch pages with whatever you like (curl, an SDK, an export), save the JSON, then:

- `x_normalize.py` – flatten paged `users` / `posts` results into one list and **refuse incomplete data**. It checks that pagination really finished (no trailing `next_token`), that every item has an id (and a username for users, a zoned `created_at` for posts), dedups ids, enforces `--min`, and flags a suspicious drop versus a previous run (`--prev`, `--max-drop`). Output is written atomically and is **not touched** on failure (exit code 3).
- `topic_digest.py` – merge post-search and post-count JSON into a cache (dedup by post id), rank posts by engagement, and write a Markdown digest with the numbers filled in and TODO sections for the human to complete. Retweets and plain replies are excluded from the ranking unless you ask for them.

## Install

```bash
git clone https://github.com/kalilkai/x-api-json-toolkit.git
cd x-api-json-toolkit      # Python 3.9+, standard library only
```

## Usage

```bash
# 1. Validate and flatten a paged followers/following export
python3 x_normalize.py users pages.json -o following.json --prev old_following.json --max-drop 0.2

# 2. Build a digest from saved search/count responses
python3 topic_digest.py --tz Asia/Taipei build \
    --posts search1.json search2.json --counts counts.json \
    --cache cache/ --out digest.md --topic "my topic" --window "2026-01-02 to 2026-01-09"
```

Separate steps are also available: `ingest`, `counts`, `report`. Times show in UTC unless you pass `--tz` (or set `$DIGEST_TZ`).

Accepted input shapes: a single page `{"data": [...], "meta": {...}}`, a list of pages, or `{"pages": [...], "complete": true}`.

## Test

```bash
sh tests/smoke.sh      # offline, uses tests/fixtures
```

## 繁體中文簡介

處理「已存成 JSON 的 X API v2 結果」的兩支小腳本，純標準函式庫，不呼叫 X、不需要金鑰。

- `x_normalize.py`：把分頁的 users／posts 合成一份清單，並且**資料不完整就拒絕輸出**（最後一頁還有 `next_token`、缺 id、缺帳號、時間沒有時區、數量比上次掉太多），檢查失敗時不會覆蓋舊檔（exit 3）。
- `topic_digest.py`：把搜尋與發文量 JSON 合進快取、依 post id 去重、按互動數排序，產出一份 Markdown 摘要，數字自動填好，觀點欄位留給你補。

```bash
python3 x_normalize.py users pages.json -o following.json
python3 topic_digest.py --tz Asia/Taipei build --posts search.json --counts counts.json \
  --cache cache/ --out digest.md --topic "主題"
```

## License

MIT
