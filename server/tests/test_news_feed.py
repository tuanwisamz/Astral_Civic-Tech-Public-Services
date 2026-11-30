"""News feed URLs: the hourly job reads the last 3 days; the backfill reads a past date window."""

from datetime import date
from urllib.parse import parse_qs, urlparse

from app.ingest.news import _feed_url


def _q(url: str) -> str:
    return parse_qs(urlparse(url).query)["q"][0]


def test_hourly_feed_reads_the_last_three_days():
    assert _q(_feed_url("lubang jalan", "ms")) == "lubang jalan when:3d"


def test_backfill_feed_reads_a_date_window():
    url = _feed_url("pothole road Malaysia", "en", (date(2026, 1, 1), date(2026, 1, 31)))
    assert _q(url) == "pothole road Malaysia after:2026-01-01 before:2026-01-31"
    assert "ceid=MY:en" in url
