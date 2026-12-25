from collections import Counter
from datetime import date

import httpx
import pytest

from ingest import FetchError, connect, run

D = [date(2026, 1, d) for d in range(1, 11)]


class FakeApi:
    """An API that can fail a given number of times per day."""

    def __init__(self, failures=None, price=50.0):
        self.failures = dict(failures or {})
        self.price = price
        self.calls = Counter()

    def __call__(self, request):
        day = request.url.params["day"]
        self.calls[day] += 1
        failure = self.failures.get(day)
        if failure and self.calls[day] <= failure[0]:
            if failure[1] == "timeout":
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(failure[1])
        return httpx.Response(200, json=[{"hour": h, "price": self.price + h} for h in range(24)])

    def client(self):
        return httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(self))


@pytest.fixture
def con(tmp_path):
    con = connect(tmp_path / "prices.db")
    yield con
    con.close()


def load(con, api, last, **kwargs):
    waits = []
    n = run(con, api.client(), D[0], last, sleep=waits.append, **kwargs)
    return n, waits


def count(con):
    return con.execute("SELECT count(*) FROM price").fetchone()[0]


def test_first_run_loads_every_day(con):
    assert load(con, FakeApi(), D[4])[0] == 5 * 24
    assert count(con) == 5 * 24


def test_second_run_only_asks_for_new_and_overlapping_days(con):
    load(con, FakeApi(), D[4])
    api = FakeApi()
    load(con, api, D[6])
    assert sorted(api.calls) == ["2026-01-04", "2026-01-05", "2026-01-06", "2026-01-07"]
    assert count(con) == 7 * 24


def test_late_corrections_replace_old_values(con):
    load(con, FakeApi(price=50), D[4])
    load(con, FakeApi(price=80), D[4])
    prices = dict(con.execute("SELECT day, price FROM price WHERE hour = 0"))
    assert prices["2026-01-03"] == 50
    assert prices["2026-01-05"] == 80
    assert count(con) == 5 * 24


@pytest.mark.parametrize("kind", [503, 429, "timeout"])
def test_temporary_failures_are_retried(con, kind):
    n, waits = load(con, FakeApi({"2026-01-02": (2, kind)}), D[2])
    assert n == 3 * 24
    assert waits == [1, 2]


def test_permanent_failure_writes_nothing(con):
    with pytest.raises(FetchError, match="2026-01-02"):
        load(con, FakeApi({"2026-01-02": (99, 500)}), D[2])
    assert count(con) == 0
    assert load(con, FakeApi(), D[2])[0] == 3 * 24


def test_client_errors_are_not_retried(con):
    api = FakeApi({"2026-01-01": (99, 404)})
    with pytest.raises(httpx.HTTPStatusError):
        load(con, api, D[0])
    assert api.calls["2026-01-01"] == 1


def test_an_older_end_date_does_not_move_the_watermark_back(con):
    load(con, FakeApi(), D[6])
    load(con, FakeApi(), D[5])
    assert con.execute("SELECT day FROM watermark").fetchone() == ("2026-01-07",)
