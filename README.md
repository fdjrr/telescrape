# TeleScrape

Scrape messages from Telegram chats, groups and channels into SQLite, then filter
and export them. Built on Telethon (MTProto user account, not a bot).

- **All history** — no artificial message cap; `--limit` only limits how many
  messages are scanned.
- **Filters while scraping** — keyword (literal or regex), sender (ID / @username
  / display name), date range, media type, text length, replies, service messages.
- **Re-filter later** — every scraped message is stored in SQLite, so `query`
  applies new filters without logging in again or re-downloading.
- **Exports** — JSON, JSONL, CSV, or a terminal table.
- **Media download** — optional attachments saved per chat.
- **Idempotent** — re-scraping updates existing messages instead of duplicating
  them (`chat_id + message_id` is unique).

## Install

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run telescrape --help
```

To install it as a standalone command:

```bash
uv tool install .
# now: telescrape --help
```

## 1. Get Telegram API credentials

1. Open <https://my.telegram.org/apps> and log in with your Telegram account.
2. Create an application. Copy the **api_id** and **api_hash**.
3. Log in once (Telegram will send a login code, and your 2FA password if set):

```bash
uv run telescrape login --api-id 1234567 --api-hash YOUR_API_HASH
```

The session and credentials are stored in:

- `~/.config/telescrape/config.toml` (chmod `600`)
- `~/.local/share/telescrape/telescrape.session`

You can also provide credentials through environment variables instead of the
config file:

```bash
export TELESCRAPE_API_ID=1234567
export TELESCRAPE_API_HASH=YOUR_API_HASH
```

## 2. Find a chat

```bash
# list groups/channels/private chats
uv run telescrape chats

# search by title or username, machine-readable
uv run telescrape chats --search "jual beli" --json
```

Copy the `ID`, `@username`, or title. A `t.me/...` link also works. Invite links
(`t.me/+...`) are not supported directly — join the group in Telegram first.

## 3. Scrape

```bash
# Everything, exported to JSONL after scraping
uv run telescrape scrape @mygroup --output messages.jsonl

# Keyword (repeat -k for multiple; default is "any")
uv run telescrape scrape @mygroup -k promo -k diskon --output promos.csv

# All keywords must match
uv run telescrape scrape @mygroup -k harga -k stok --keyword-mode all

# Regex keywords
uv run telescrape scrape @mygroup --regex -k '\b(?:Rp|IDR)\s?\d+'

# One or more senders (numeric ID, @username, or display name)
uv run telescrape scrape @mygroup --sender @someuser --sender 123456789

# Sender display name contains text
uv run telescrape scrape @mygroup --sender-name "Budi"

# Date range (ISO dates or relative: 30m, 12h, 7d, 2w)
uv run telescrape scrape @mygroup --since 2024-01-01 --until 2024-12-31
uv run telescrape scrape @mygroup --since 7d

# Media only / text only / a specific media type
uv run telescrape scrape @mygroup --media
uv run telescrape scrape @mygroup --no-media
uv run telescrape scrape @mygroup --media-type photo --media-type video

# Download attachments too (saved under media/<chat-title>/)
uv run telescrape scrape @mygroup --media --media-dir media --output media.jsonl

# Stop after 500 matching messages (instead of scanning the entire history)
uv run telescrape scrape @mygroup -k urgent --max-results 500

# Scan only the newest 1,000 messages, oldest-first
uv run telescrape scrape @mygroup --limit 1000 --reverse

# No export needed: messages are still saved to telescrape.db
uv run telescrape scrape @mygroup
```

Scraping writes to `telescrape.db` in the current directory by default. Use
`--db PATH` to choose another database.

### Export formats

`--format` can be `json`, `jsonl`, `csv`, or `table`. If omitted, it is inferred
from the output extension; stdout defaults to `jsonl` for scrapes and `table`
for queries. Use `--output -` for stdout.

```bash
uv run telescrape scrape @mygroup -k promo --output promos.csv
uv run telescrape scrape @mygroup -k promo --format json --output promos.json
uv run telescrape scrape @mygroup -k promo --output - --format csv
```

Choose columns with `--columns`:

```bash
uv run telescrape scrape @mygroup --columns message_id,date,sender_name,text
```

Available columns: `chat_id, chat_title, chat_username, message_id, date,
sender_id, sender_name, sender_username, text, reply_to_msg_id, media_type,
media_path, media_size, media_filename, views, forwards, is_service`.

## 4. Re-filter stored messages (no login needed)

`query` reads the SQLite database only. Scrape once, then ask many questions:

```bash
# Keyword filter
uv run telescrape query @mygroup -k "harga" --output harga.csv

# Filter by sender in a specific chat and date range
uv run telescrape query @mygroup --sender @someuser --since 2024-06-01

# Regex, excluding spam keywords
uv run telescrape query --regex -k 'promo|cashback' --exclude-keyword "spam"

# Messages in a private chat by title/username
uv run telescrape query "Budi" -k invoice --output invoices.jsonl

# See counts per chat
uv run telescrape stats
uv run telescrape stats --json
```

`query` uses the same filter flags as `scrape` (`-k`, `--sender`, `--since`,
`--until`, `--media`, `--media-type`, `--min-length`, `--replies-only`, etc.).

## Filter reference

| Flag | Meaning |
| --- | --- |
| `-k, --keyword TEXT` | Text must contain every/any keyword (repeatable) |
| `--keyword-mode any\|all` | Combine multiple keywords (default `any`) |
| `--regex` | Treat keywords as regular expressions |
| `--case-sensitive` | Case-sensitive keyword matching |
| `--exclude-keyword TEXT` | Reject messages containing text (repeatable) |
| `-u, --sender WHO` | Sender ID, `@username` or display name (repeatable) |
| `--sender-name TEXT` | Sender display name contains text (repeatable) |
| `--exclude-sender WHO` | Exclude a sender (repeatable) |
| `--since DATE` | Inclusive start; ISO date or relative `7d` |
| `--until DATE` | Inclusive end; ISO date or relative `12h` |
| `--media` / `--no-media` | Only media / only text messages |
| `--media-type TYPE` | `photo, video, document, audio, voice, sticker, gif, video_note, contact, location, poll, web_preview` |
| `--min-length N` / `--max-length N` | Text length bounds |
| `--include-service` | Include join/leave/pin service messages (off by default) |
| `--replies-only` | Only messages that reply to another message |

Scanning/output flags: `--limit` (messages scanned), `--max-results` (matches
saved), `--reverse` (oldest first), `--offset-id`, `--min-id`, `--max-id`,
`--wait` (delay between history requests), `--batch-size`.

## Database

SQLite schema (created automatically):

- `messages` — one row per message, unique on `(chat_id, message_id)`
- `chats` — chat metadata and message counts
- `scrape_runs` — history of scrape runs with scanned/matched/saved counts

```bash
sqlite3 telescrape.db \
  "SELECT chat_title, COUNT(*) FROM messages GROUP BY chat_id;"
```

## Notes and limitations

- You can only scrape chats your account can access. Telegram may restrict
  history access for channels/groups you recently joined.
- Respect Telegram's Terms of Service and the privacy of others. Use this for
  your own groups, moderation, research you are authorized to do, or exported
  chats you have a legitimate right to process.
- Telethon handles FloodWait automatically; use `--wait 1` for very large
  histories to be gentler.
- Service messages (joins, pins, title changes) are excluded unless
  `--include-service` is passed.
- Only messages visible to your account are retrievable; deleted messages cannot
  be recovered.

## Development

```bash
uv run pytest -ra          # 23 offline tests: filters, DB, scraper, export, CLI
uv run telescrape --help
```

The scraper is tested against a fake Telethon client, so no credentials or
network access are needed for the test suite.
