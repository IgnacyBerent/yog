# yog

PostgreSQL loader and data client for a market/macro dataset used for machine
learning experiments. The package ingests the raw snapshot under `dataset/raw/`
into a normalised PostgreSQL schema and exposes a synchronous, pandas-first
client for reading it back.

The raw dataset itself is **not committed**; see [`dataset.md`](dataset.md) for
its full description and source attribution.

## What gets loaded

| Source | Table | Rows (expected) |
| --- | --- | ---: |
| Alpha Vantage + FRED + Cboe VIX scalar series | `observations` | 235,766 |
| Alpha Vantage daily OHLCV (SPY) | `daily_bars` | 6,786 |
| Alpha Vantage 5-minute OHLCV (9 ETFs) | `bars` | 5,835,411 |
| Put/call ratio summaries | `put_call_summaries` | 42,587 |
| Put/call ratios by expiration | `put_call_expirations` | 535,325 |
| News sentiment articles | `news_articles` | 1,447,580 (after URL dedup) |
| File manifest | `ingest_files` | 58,097 |

Design choices:

- **PostgreSQL only.** No TimescaleDB or other extensions; the schema uses plain
  tables, composite primary keys and a BRIN index on `bars.ts`.
- **1-minute and 5-minute intraday.** Both the 2,898 one-minute files and the
  5-minute files are loaded into `bars`.
- **`NULL` is meaningful.** FRED missing values and missing put/call ratios are
  preserved as `NULL` rather than dropped or forward-filled.
- **Deduplication by canonical URL.** News URLs are lower-cased, stripped of
  tracking parameters and fragment identifiers, then hashed. The hash is the
  uniqueness key, so articles repeated across topic folders are loaded once
  (2,598,671 feed entries collapse to 1,447,580 distinct articles).
- **Resumable ingestion.** Every discovered file has an `ingest_files` row with a
  status (`pending`, `loading`, `done`, `failed`, `skipped`). Re-running an
  ingest skips completed files and retries failures.

## Requirements

- Python 3.14+
- [uv](https://docs.astral.sh/uv/)
- Docker and Docker Compose

## Setup

```bash
# 1. Install dependencies
uv sync

# 2. Provide configuration (defaults match compose.yaml)
cp .env.example .env

# 3. Start PostgreSQL 18
docker compose up -d

# 4. Create the schema
uv run yog db upgrade

# 5. Seed the instrument and series catalogue
uv run yog catalog seed

# 6. Discover raw files and build the manifest
uv run yog scan
```

`DATA_ROOT` defaults to `dataset/raw`. Place the raw snapshot there, or point
`DATA_ROOT` at its location before running `scan`/`ingest`.

## Ingestion

Load everything that is still pending:

```bash
uv run yog ingest
```

Load specific stages (useful for a first run or to retry one kind):

```bash
uv run yog ingest --kind observation --kind daily_bar
uv run yog ingest --kind put_call
uv run yog ingest --kind bar       # 1-minute and 5-minute OHLCV (the large table)
uv run yog ingest --kind news      # parsed in a process pool
```

Other options:

```bash
uv run yog ingest --kind bar --workers 8   # override worker count
uv run yog ingest --kind bar --limit 10    # smoke test
uv run yog ingest --kind bar --dry-run     # show the selection only
uv run yog ingest --force                  # re-process completed files
uv run yog ingest --fail-fast              # stop at the first failure
```

Inspect progress and table sizes:

```bash
uv run yog status
```

Validate row counts and data quality:

```bash
uv run yog validate
```

## Client

`yog.Client` is synchronous and returns a `pandas.DataFrame`.

```python
from datetime import time

import yog

with yog.Client() as client:  # reads DATABASE_URL from the environment
    catalog = client.catalog()
    instruments = client.instruments()

    # Scalar series (long format)
    macro = client.series(["CPI", "UNEMPLOYMENT"], start="2015-01-01")

    # Wide format: one column per series code, indexed by observation date
    macro_wide = client.series(["CPI", "UNEMPLOYMENT"], wide=True)

    # Long format for the feature selection: code, timestamp (UTC), value.
    # timestamp is the observation date at 00:00 US/Eastern, not the release time.
    macros = client.macros(["CPI", "INFLATION"], start="2015-01-01")

    # Daily bars. Symbols without stored daily rows are derived from 1m bars.
    spy = client.daily_bars("SPY", start="2024-01-01", end="2024-12-31")
    etfs = client.daily_bars(
        ["SPY", "XLE", "XLF"], start="2024-01-01", end="2024-12-31"
    )

    # 1m bars, or 5m/15m/30m/1h/4h/8h/1d bars derived from 1m (regular US session)
    hourly = client.aggregated_bars(
        ["SPY", "XLE"],
        interval="1h",
        start="2024-01-01",
        end="2024-12-31",
    )

    # Stored intraday bars (default 1m): start and end are required
    intraday = client.symbols(
        ["SPY", "XLE"],
        timeframe="5m",
        start="2024-01-02",
        end="2024-01-03",
    )

    # Stream a large range in batches
    for chunk in client.iter_bars("SPY", start="2024-01-01", end="2024-12-31", batch_size=100_000):
        ...

    # Put/call data, either daily summary or per-expiration detail
    pc = client.put_call(["SPY"], level="summary")
    pc_exp = client.put_call(["SPY"], level="expiration")

    # News filtered by topic and/or ticker
    news = client.news(topics=["technology"], start="2024-01-01")

    # Daily sentiment aggregation per ticker (US/Eastern days)
    sentiment = client.news_sentiment("SPY", start="2024-01-01")
    # Days that end at 16:00 US/Eastern: later articles go to the next day
    after_close = client.news_sentiment("SPY", start="2024-01-01", day_end=time(16, 0))

    # Daily feature panel: prices + macro + news sentiment
    panel = client.panel(
        ["SPY", "XLE"],
        start="2020-01-01",
        end="2024-12-31",
        macro=["CPI", "UNEMPLOYMENT", "FEDERAL_FUNDS_RATE"],
        news_tickers=["SPY"],
    )
```

Pass an explicit connection string when needed:

```python
client = yog.Client("postgresql+psycopg://yog:yog@localhost:5432/yog")
```

## Schema overview

- `instruments` — the 9 ETFs (`SPY` plus 8 SPDR sector funds).
- `series` — catalogue of the 29 scalar series (provider, code, units,
  frequency, release lag).
- `observations` — `(series_id, obs_date) → value`, with `value` nullable.
- `daily_bars` — `(instrument_id, trade_date) → OHLCV`.
- `bars` — `(instrument_id, timeframe, ts) → OHLCV`; `ts` is UTC and
  `timeframe` is constrained to `1m`/`5m`. Both are populated.
- `aggregated_bars` returns stored `1m` bars as they are. It computes `5m`,
  `15m`, `30m`, `1h`, `4h` and `8h` bars from the stored `1m` bars, and `1d`
  bars from `daily_bars`. An `8h` bucket is longer than the session, so it
  gives one bar for each session. Derived bars are not persisted in the
  database. Intraday derivations use the regular US session, include early-close handling, and aggregate OHLCV as
  first/max/min/last/sum.
- `put_call_summaries` — daily full-chain put/call ratio per instrument.
- `put_call_expirations` — ratio per `(trade_date, expiration_date)`.
- `news_articles` — one row per canonical URL (unique `url_hash`), with UTC
  `published_at`.
- `news_article_topics`, `news_article_tickers` — article topics and per-ticker
  sentiment.
- `ingest_files`, `ingest_runs` — ingestion manifest and run bookkeeping.

Timestamps are stored as `timestamptz` in UTC. Alpha Vantage intraday bars are
interpreted as `America/New_York` and converted; news timestamps use the same
US Eastern assumption.

The client returns timestamps as UTC-aware values. A query boundary without a
time zone (a date or a naive datetime) is read as `America/New_York`: a
date-only `start` is 00:00 Eastern, and a date-only `end` is the last
microsecond of that Eastern day. A `1d` bar from `aggregated_bars` has `ts` at
the 09:30 Eastern session open, as the intraday buckets have `ts` at their
start.

The stored intraday series may be split/dividend adjusted depending on the
source file. Derived bars inherit that adjustment. Compare derived SPY daily
bars with the official `daily_bars` rows before mixing them in level-based
features.

## Development

Lint and type-check configuration lives in `ruff.toml` and `pyproject.toml`
(`[tool.mypy]`, strict mode for `src/yog`).

```bash
uv run ruff check src tests migrations
uv run ruff format --check src tests migrations
uv run mypy
uv run pytest
```

`mypy` uses `pandas-stubs`, so dataframe-returning client methods are typed.
Domain values such as file kinds, ingest statuses, providers, symbols and series
codes are `StrEnum` members in `src/yog/enums.py`; database columns stay as plain
strings, with explicit `.value` conversion at persistence boundaries.

Create a new migration after changing `src/yog/db/models.py`:

```bash
uv run alembic revision --autogenerate -m "describe change"
uv run yog db upgrade
```

## Configuration

Environment variables (or `.env`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://yog:yog@localhost:5432/yog` | SQLAlchemy URL used by the client, Alembic and the loader |
| `DATA_ROOT` | `dataset/raw` | Root of the raw snapshot |
| `INGEST_WORKERS` | `8` | Worker threads (or processes for news) |
| `COPY_BATCH_SIZE` | `100000` | Reserved for batched COPY operations |
| `NEWS_BATCH_SIZE` | `50` | Files parsed and inserted per news batch |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_PORT` | `yog` | Docker PostgreSQL credentials and port |

The Compose service uses the `postgres:18-alpine` image and mounts the volume at
`/var/lib/postgresql` (the layout required by PostgreSQL 18 images).

## Notes and limitations

- The snapshot stores observation dates, not real-time release vintages.
  `panel()` joins macro data with a backward `merge_asof`, but it cannot correct
  for later revisions.
- `SERIES` may contain codes that are not present in the snapshot; validation
  asserts the measured counts, not catalogue size.
- News ingestion deduplicates on canonical URL, so `news_articles` can be lower
  than the number of raw feed entries.
- `client.symbols()` requires `start` and `end` and refuses to return more than
  `max_rows` (default 2,000,000) to avoid accidental full-table loads.

## Attribution

The data is provided by Alpha Vantage and FRED. See
[`dataset.md`](dataset.md#attribution-and-terms) for source links, terms and
citation requirements.
