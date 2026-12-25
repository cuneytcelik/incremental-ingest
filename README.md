# incremental-ingest

Loads daily data from an HTTP API into a database. It is safe to run again at any time: there are no duplicates, and a failed run leaves no half-written data.

## How it works

1. Read the watermark, the last day that was loaded.
2. Go back a few days (`overlap`), because providers correct their data afterwards.
3. Fetch the days in parallel. Temporary errors (429, 5xx, timeouts) are retried after 1, 2 and 4 seconds.
4. Write everything in one transaction with an upsert, and move the watermark in the same transaction.

If one day cannot be fetched, nothing from that run is written. The next run starts from the same place.

## Run it

```bash
pip install -r requirements.txt
pytest
```

```python
from datetime import date
import httpx
from ingest import connect, run

with httpx.Client(base_url="https://your-api.example", timeout=30) as client:
    run(connect("prices.db"), client, first_day=date(2026, 1, 1), last_day=date(2026, 1, 31))
```

The API is expected to answer `GET /prices?day=2026-01-01` with `[{"hour": 0, "price": 52.1}, ...]`.

## What the tests cover

A fake API that fails on purpose is used to check the first load, the incremental load, late corrections, retries, a permanent failure and an older end date.

## Limits

- All days of a run are held in memory. A long backfill should be split into months.
- It uses SQLite to stay easy to run. The same upsert works in PostgreSQL if you write `greatest` instead of `max` for the watermark and use its placeholders.

## About this repository

A small demo project on synthetic data, written with the help of an AI assistant. It contains no code or data from an employer or client.

## License

MIT
