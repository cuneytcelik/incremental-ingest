"""Load daily files from an HTTP API into a database, without gaps or duplicates."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx

SCHEMA = """
CREATE TABLE IF NOT EXISTS price (
    day   TEXT NOT NULL,
    hour  INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
    price REAL NOT NULL,
    PRIMARY KEY (day, hour)
);
CREATE TABLE IF NOT EXISTS watermark (
    name TEXT PRIMARY KEY,
    day  TEXT NOT NULL
);
"""
RETRY_STATUS = {429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    pass


def connect(path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def fetch_day(client: httpx.Client, day: date, attempts: int = 4, sleep=time.sleep) -> list[tuple]:
    """Fetch one day and retry temporary failures, waiting 1, 2, 4 ... seconds."""
    for attempt in range(1, attempts + 1):
        try:
            response = client.get("/prices", params={"day": day.isoformat()})
            if response.status_code not in RETRY_STATUS:
                response.raise_for_status()
                rows = [(day.isoformat(), r["hour"], r["price"]) for r in response.json()]
                if not rows:
                    raise FetchError(f"{day}: the API returned no data")
                return rows
            reason = f"status {response.status_code}"
        except httpx.TransportError as exc:
            reason = type(exc).__name__
        if attempt < attempts:
            sleep(2 ** (attempt - 1))
    raise FetchError(f"{day}: gave up after {attempts} attempts ({reason})")


def days_to_load(con, first_day: date, last_day: date, overlap: int) -> list[date]:
    """Continue after the watermark and reload the last ``overlap`` days to catch late corrections."""
    row = con.execute("SELECT day FROM watermark WHERE name = 'price'").fetchone()
    start = first_day
    if row:
        start = max(first_day, date.fromisoformat(row[0]) + timedelta(days=1 - overlap))
    return [start + timedelta(days=i) for i in range((last_day - start).days + 1)]


def run(con, client, first_day: date, last_day: date, overlap: int = 2, workers: int = 4, sleep=time.sleep) -> int:
    """Load all missing days. If any day fails, nothing from this run is written."""
    days = days_to_load(con, first_day, last_day, overlap)
    if not days:
        return 0
    with ThreadPoolExecutor(workers) as pool:
        batches = list(pool.map(lambda d: fetch_day(client, d, sleep=sleep), days))
    rows = [row for batch in batches for row in batch]
    with con:  # one transaction: data and watermark change together
        con.executemany(
            "INSERT INTO price VALUES (?, ?, ?) ON CONFLICT (day, hour) DO UPDATE SET price = excluded.price", rows
        )
        con.execute(
            "INSERT INTO watermark VALUES ('price', ?) ON CONFLICT (name) DO UPDATE SET day = max(day, excluded.day)",
            (last_day.isoformat(),),
        )
    return len(rows)
