# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Assetsy is a Python bot that scrapes game-asset marketplaces (Unity Asset Store publisher sale, Unreal Fab Marketplace) for limited-time free assets once a day and notifies subscribed Telegram users when the freebies change. State lives in MongoDB; scraping runs through a remote Selenium Chrome. The stack deliberately mirrors the sibling ObyWatcher project (uv, `MONGO_URI`/`MONGO_DB` env vars, auth-less local Mongo, shared Mongo in prod).

## Commands

```powershell
uv sync                      # create/refresh .venv
docker compose up --build    # full stack: mongo + selenium chrome + bot
docker compose up -d mongo chrome   # infra only, then:
python assetsy.py            # run the bot locally against dockerized mongo/chrome (.env supplies config)
python -m scrapers.fab_scraper      # run one scraper standalone (needs chrome container up)
python -m scrapers.unity_scraper
python -m scrapers.itch_scraper     # not registered in the bot; no chrome needed; takes ~70 min (200 pages, 20s apart)
python -m scrapers.steam_scraper    # no chrome needed; one request
uv run pytest                # tests (pure parsing/formatting only)
uv run ruff check .          # lint (config in pyproject.toml)
uv run ruff format .
```

Secrets/config come from `.env` (see `.env.template`); docker compose reads it for `TELEGRAM_*`, and `load_dotenv()` reads it for local runs. Local mongo is exposed on **27018** (27017 is ObyWatcher's).

## Architecture

Entry point `assetsy.py` wires `DBManager` → `TelegramBot` → `ScraperManager`, then registers a daily scrape job on PTB's built-in `JobQueue` (`first=1` so every restart scrapes immediately; `misfire_grace_time` covers the queue starting after Telegram init — don't schedule with plain `first=0`, the first run gets silently skipped as a misfire).

- **`utils/db_manager.py`** — thin pymongo wrapper over three collections: `scraped_data` (one doc per scraper: `{scraper, assets}`), `telegram_users` (`{user_id, first_name, username, subscriptions: [scraper_name], created_at, updated_at}` — profile fields refreshed on every interaction by a `TypeHandler` at group -1), and `runtime_state` (single `_id:"global"` doc: `scraping_enabled`, `last_scrape_at`).
- **`bot/bot.py`** — `TelegramBot` (python-telegram-bot v22, polling with `allowed_updates=Update.ALL_TYPES` — Telegram persists the token's last subscription, and a stale one silently drops button callbacks). Inline keyboards edit the menu message in place; freebies/notifications are separate button-less messages. All outgoing text is MarkdownV2 — always escape via `telegram.helpers.escape_markdown(version=2, entity_type=...)` or Telegram rejects the message. Errors are forwarded to `TELEGRAM_ADMIN_USER_ID`.
- **Admin console** — `/admin` (restricted to `TELEGRAM_ADMIN_USER_ID`, callback prefix `adm/`): stats, subscriber list, force scrape (works while paused), pause/resume daily updates (persisted in `runtime_state`), broadcast (draft → preview → confirm, sent verbatim without parse_mode). Admin also gets alerts on subscribe/unsubscribe; users who blocked the bot are auto-removed when a send fails with `Forbidden`.
- **`scrapers/`** — one class per marketplace implementing `ScraperInterface` (`get_scraper_name` = stable DB/subscription key, `get_friendly_name`, `scrape_data() -> dict`, `create_message(data) -> str`). `scrapers/scrapers.py:get_scrapers()` is the single registry — add a scraper there and both `ScraperManager` and the bot pick it up. Each scraper has a `__main__` block for standalone testing.
- **`scrapers/scraper_manager.py`** — change detection: compares fresh `scrape_data()` output against the stored dict with `!=`; only on difference does it write to DB and call `create_update_message(old, new)` — default returns the full `create_message(new)`, returning `None` stores the change without notifying (itch uses this to only announce newly-appeared items). Scrapers must return deterministic dicts or every run looks like a change. Scrapes run via `asyncio.to_thread` (sync Selenium would freeze the bot); one scraper failing doesn't stop the others, failures are re-raised afterwards so the admin alert fires.
- **`utils/selenium_driver.py`** — remote headless Chrome (`SELENIUM_URL`) with anti-bot tweaks. Uses `eager` page-load strategy: heavy storefront pages never finish their `load` event in reasonable time, so scrapers must explicitly wait for the elements they need. Scrapers must `driver.quit()` in a `finally`.
- **`utils/logger.py`** — `setup_logger()` configures the root logger once (INFO, stdout). Library logs (PTB, APScheduler) are intentionally visible; that's how silent job misfires were caught.

## Scraper fetch strategies (hard-won)

- **Fab**: `https://www.fab.com/i/layouts/homepage` returns the same JSON the homepage embeds. Cloudflare 403s plain Python HTTP clients (TLS fingerprinting — httpx fails even with browser headers/http2), so it's fetched by navigating Selenium Chrome straight to the API URL and reading the `<pre>` body. Everything in the "Limited-Time Free" blade is free — do not filter by price fields, Fab removed `discountedPrice` once already.
- **Unity**: renders `https://assetstore.unity.com/publisher-sale` and reads `section[data-type="CalloutSlim"]` elements (name, url, coupon code). With no free gift, the page has only the `Hero` section; the scraper then returns no assets. Any other set of sections raises.
- **itch** (disabled - not in `get_scrapers()`, stored `"itch"` subscriptions are kept so re-enabling restores them): no Cloudflare — plain `urllib` works. `https://itch.io/game-assets/on-sale?page=N&format=json` returns `{page, num_items, content: "<html cells>"}`; all pages are walked (stop on empty page or 404; itch caps the listing at 200 pages, so items past ~7200 are not reachable) and filtered to `sale_tag == -100%`. There is no server-side discount filter (`/game-assets/free/on-sale` returns 0 items — "free" means base price). Rate limiter is touchy and escalates against sustained traffic: 5s between pages tripped it on nearly every page, 20s stays under it; 429s are retried with escalating 60s+ backoffs (a single retry proved not enough). Since individual sales start/stop at random times, subscribers are only notified about *new* items; removals just update the stored list.
- **Steam**: no Cloudflare either. `store.steampowered.com/search/results/?<filters>&start=N&count=100&infinite=1` returns `{results_html, total_count}` - the same rows the search page shows. The query string (`maxprice=free&specials=1&category1=998&ndl=1`) does the 100%-off filtering server side, so the parser reads only `data-ds-appid` and `href` from each row and falls back to the URL slug if the title element is renamed. Like itch, only *new* app ids trigger a notification.

## Gotchas

- The scraper name strings (`"unity"`, `"unreal_fab_marketplace"`) are persisted in user subscription docs — renaming one silently orphans existing subscriptions.
- `data/mongo/` is a leftover bind-mount from the pre-2025 setup (compose now uses the `mongo_data` named volume); it's gitignored and safe to delete.
- The production deployment target is Coolify with a shared MongoDB (`docker-compose.coolify.yml`; the MongoDB resource and env vars are configured in the Coolify UI).
