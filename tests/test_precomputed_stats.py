"""
The panels read precomputed views. These tests hold them to the answers of the
queries that counted failed_logins directly, on made-up data in a real
PostgreSQL that is migrated the way an existing database is.

Requires Docker, like test_integration.py.
"""

import json
import os
import random
import re
import sys
from collections import Counter

import psycopg2
import pytest

from test_integration import (  # noqa: F401 (pg_container is a fixture)
    DB_PASSWORD, DB_PORT, DB_USER, SQL_DIR, SRC_DIR, pg_container,
)

sys.path.insert(0, SRC_DIR)
import ingest  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
DB_NAME = "stats_test"
READER = "grafana_reader"

# The queries as they were when they counted failed_logins themselves, by panel
# id in the dashboard or by file name in the frontend
OLD_QUERIES = {
    # Total Attempts
    1: "SELECT COUNT(*) FROM failed_logins",
    # Countries
    4: """
        SELECT COUNT(DISTINCT g.country_code) FROM failed_logins f
        JOIN ip_geolocations g ON f.source_ip = g.ip WHERE g.country_code != 'XX'""",
    # Failed Logins Per Day
    5: """
        SELECT date_trunc('day', f.timestamp) AS time, COUNT(*) FROM failed_logins f
        LEFT JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE $__timeFilter(f.timestamp) AND g.country IN (${country:sqlstring})
        GROUP BY 1 ORDER BY 1""",
    # Attack Origins, the world map
    7: """
        SELECT g.latitude, g.longitude, g.country, g.city, COUNT(*) AS count FROM failed_logins f
        JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE g.latitude IS NOT NULL AND g.longitude IS NOT NULL
          AND g.country_code != 'XX' AND g.country IN (${country:sqlstring})
        GROUP BY g.latitude, g.longitude, g.country, g.city ORDER BY count DESC LIMIT 200""",
    # Top 10 Countries, attempts
    8: """
        SELECT g.country, COUNT(*) AS n FROM failed_logins f
        JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE g.country_code != 'XX' AND g.country IN (${country:sqlstring})
        GROUP BY g.country ORDER BY n DESC LIMIT 10""",
    # Top 10 Countries, unique IPs
    12: """
        SELECT g.country, COUNT(*) AS n
        FROM (SELECT source_ip FROM failed_logins GROUP BY source_ip) f
        JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE g.country_code != 'XX' AND g.country IN (${country:sqlstring})
        GROUP BY g.country ORDER BY n DESC LIMIT 10""",
    # Top 10 Source IPs
    9: """
        SELECT f.source_ip::TEXT || ' (' || g.country || ')', f.attempts
        FROM (SELECT source_ip, COUNT(*) AS attempts FROM failed_logins
              WHERE source_ip IS NOT NULL GROUP BY source_ip) f
        JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE g.country IN (${country:sqlstring}) ORDER BY attempts DESC LIMIT 10""",
    # Top 10 Targeted Usernames
    10: """
        SELECT f.username, COUNT(*) AS n FROM failed_logins f
        LEFT JOIN ip_geolocations g ON f.source_ip = g.ip
        WHERE g.country IN (${country:sqlstring})
        GROUP BY f.username ORDER BY n DESC LIMIT 10""",
    "StatsBar.tsx": """
        SELECT
          (SELECT COUNT(*) FROM failed_logins),
          (SELECT COUNT(*) FROM failed_logins WHERE timestamp >= CURRENT_DATE),
          (SELECT COUNT(DISTINCT source_ip) FROM failed_logins),
          (SELECT COUNT(DISTINCT country_code) FROM ip_geolocations WHERE country_code != 'XX'),
          (SELECT EXTRACT(DAY FROM NOW() - MIN(timestamp))::INT + 1 FROM failed_logins)""",
    "TopUsernames.tsx": """
        SELECT username, COUNT(*) AS n FROM failed_logins
        GROUP BY username ORDER BY n DESC LIMIT 10""",
}

COUNTRIES = [f"Country {i}" for i in range(12)]
COUNTRY_CHOICES = [COUNTRIES, COUNTRIES[3:4], ["Country 1", "Country 5", "Country 11"]]
TIME_RANGES = [
    ("1970-01-01T00:00:00Z", "2026-12-20T12:00:00Z"),  # everything
    ("2026-11-24T14:23:05.5Z", "2026-12-20T12:00:00Z"),  # starts in the middle of a day
    ("2026-11-28T00:00:00Z", "2026-12-02T09:30:00Z"),  # starts at midnight, ends in a day
    ("2026-11-28T06:00:00Z", "2026-11-28T18:00:00Z"),  # inside one day
    ("2026-11-28T18:00:00Z", "2026-11-29T06:00:00Z"),  # two parts of days
]


def shipped_queries() -> dict:
    """The queries in the dashboard and the frontend, with the keys of OLD_QUERIES."""
    with open(os.path.join(ROOT, "grafana/dashboards/ssh-radar.json"), encoding="utf-8") as f:
        panels = json.load(f)["panels"]
    queries = {p["id"]: p["targets"][0]["rawSql"] for p in panels if "targets" in p}
    for name in ("StatsBar.tsx", "TopUsernames.tsx"):
        with open(os.path.join(ROOT, "frontend/src/components", name), encoding="utf-8") as f:
            queries[name] = re.search(r"rawSql:\s*([`'])(.*?)\1,\n", f.read(), re.DOTALL)[2]
    return queries


def expand(sql: str, countries: list[str], time_range: tuple[str, str]) -> str:
    """Fill in the variable and the macros the way Grafana does."""
    start, end = (f"'{t}'" for t in time_range)
    sql = sql.replace("${country:sqlstring}", ",".join(f"'{c}'" for c in countries))
    sql = re.sub(r"\$__timeFilter\((.*?)\)", rf"\1 BETWEEN {start} AND {end}", sql)
    return sql.replace("$__timeFrom()", start).replace("$__timeTo()", end).strip().rstrip(";")


def connect(user: str = DB_USER, dbname: str = DB_NAME):
    return psycopg2.connect(
        host="127.0.0.1", port=DB_PORT, user=user, password=DB_PASSWORD, dbname=dbname,
    )


def fetch(cur, sql: str) -> list[tuple]:
    cur.execute(sql)
    return cur.fetchall()


def run_sql_file(cur, name: str) -> None:
    with open(os.path.join(SQL_DIR, name), encoding="utf-8") as f:
        cur.execute(f.read())


def add_made_up_data(cur) -> None:
    rng = random.Random(1)
    ips = [f"198.51.100.{i}" for i in range(60)]
    for i, ip in enumerate(ips[:58]):  # the last two have no row in ip_geolocations
        country, code = COUNTRIES[i % 12], f"C{i % 12:X}"
        if i == 56:
            country, code = "Private", "XX"
        elif i == 57:
            country, code = None, None
        lat, lon = (None, None) if i % 7 == 0 else (i % 20, i % 12)
        cur.execute(
            "INSERT INTO ip_geolocations (ip, country_code, country, city, latitude, longitude)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (ip, code, country, None if i % 5 == 0 else f"City {i % 20}", lat, lon),
        )
    for _ in range(4000):
        cur.execute(
            "INSERT INTO failed_logins (username, source_ip, timestamp)"
            " VALUES (%s, %s, '2026-11-20Z'::timestamptz + %s * INTERVAL '1 second')"
            " ON CONFLICT DO NOTHING",
            (
                f"user{int(rng.expovariate(0.1))}",
                None if rng.random() < 0.05 else rng.choice(ips),
                rng.randrange(30 * 86400),
            ),
        )


@pytest.fixture(scope="module")
def db(pg_container):  # noqa: F811
    """An existing database with data, migrated twice: without and with the reader role."""
    admin = connect(dbname="postgres")
    admin.autocommit = True
    admin.cursor().execute(f"CREATE DATABASE {DB_NAME}")
    admin.close()

    conn = connect()
    conn.autocommit = True
    cur = conn.cursor()
    run_sql_file(cur, "001_schema.sql")
    run_sql_file(cur, "002_views.sql")
    for name in ("daily_stats", "monthly_stats", "country_stats"):
        cur.execute(f"CREATE MATERIALIZED VIEW {name} AS SELECT 1 AS replaced")
    add_made_up_data(cur)

    run_sql_file(cur, "003_precomputed_stats.sql")
    cur.execute(f"CREATE ROLE {READER} LOGIN PASSWORD '{DB_PASSWORD}'")
    run_sql_file(cur, "003_precomputed_stats.sql")
    # The dashboard also reads these; the owner granted them long ago
    cur.execute(f"GRANT SELECT ON failed_logins, ip_geolocations TO {READER}")

    yield conn
    conn.close()


def assert_same_answers(cur) -> None:
    shipped = shipped_queries()
    for name, old in OLD_QUERIES.items():
        for countries in COUNTRY_CHOICES:
            for time_range in TIME_RANGES:
                old_sql = expand(old, countries, time_range)
                new_sql = expand(shipped[name], countries, time_range)
                case = (name, countries, time_range)

                # Rows with equal counts have no fixed order, and LIMIT may keep
                # any of them. So compare all rows without LIMIT, and with it
                # the counts in their order.
                everything = [re.sub(r" LIMIT \d+$", "", q) for q in (old_sql, new_sql)]
                old_rows, new_rows = (fetch(cur, q) for q in everything)
                assert old_rows, case
                assert Counter(new_rows) == Counter(old_rows), case
                old_top, new_top = fetch(cur, old_sql), fetch(cur, new_sql)
                assert [r[-1] for r in new_top] == [r[-1] for r in old_top], case


def test_no_changed_query_is_left_out():
    changed = {n for n, q in shipped_queries().items() if "_stats" in q}
    assert changed == set(OLD_QUERIES)


def test_migration_replaces_the_old_views(db):
    names = fetch(db.cursor(), "SELECT matviewname FROM pg_matviews ORDER BY 1")
    assert names == [("ip_daily_stats",), ("username_country_stats",)]


def test_same_answers_as_the_old_queries(db):
    assert_same_answers(db.cursor())


def test_reader_is_not_blocked_by_a_refresh(db):
    refreshing = connect()
    refreshing.cursor().execute("SELECT refresh_materialized_views()")  # locks held until commit
    reader = connect(user=READER)
    cur = reader.cursor()
    cur.execute("SET statement_timeout = '3s'")
    for query in shipped_queries().values():
        cur.execute(expand(query, COUNTRIES, TIME_RANGES[1]))
    reader.close()
    refreshing.close()


def test_refresh_follows_every_kind_of_change(db, monkeypatch):
    """No number is carried over from the last refresh, so none can drift."""
    monkeypatch.setattr(ingest, "get_db_connection", connect)
    cur = db.cursor()
    changes = [
        "INSERT INTO failed_logins (username, source_ip, timestamp)"
        " SELECT 'new', '198.51.100.3', '2026-12-01Z'::timestamptz + n * INTERVAL '1 minute'"
        " FROM generate_series(1, 500) n",
        # What backfill_usernames.py does to stored rows
        "UPDATE failed_logins SET username = 'corrected' WHERE username = 'user2'",
        "DELETE FROM failed_logins WHERE username = 'user3'",
        # An IP that gets its country long after its attempts were counted
        "INSERT INTO ip_geolocations (ip, country_code, country) VALUES ('198.51.100.58', 'C1', 'Country 1')",
        "UPDATE ip_geolocations SET country_code = 'C4', country = 'Country 4' WHERE ip = '198.51.100.15'",
    ]
    for change in changes:
        cur.execute(change)
        assert cur.rowcount > 0, change
        with pytest.raises(AssertionError):
            assert_same_answers(cur)
        ingest.refresh_views()
        assert_same_answers(cur)


def test_failed_refresh_is_not_silent(db, monkeypatch):
    # This database has no refresh function
    monkeypatch.setattr(ingest, "get_db_connection", lambda: connect(dbname="postgres"))
    with pytest.raises(psycopg2.errors.UndefinedFunction):
        ingest.refresh_views()
