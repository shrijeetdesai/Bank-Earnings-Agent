"""SQLite history of every quarter processed, with the source quote behind each number."""
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS quarterly_metrics (
    bank        TEXT NOT NULL,
    quarter     TEXT NOT NULL,
    metric      TEXT NOT NULL,
    value       REAL,
    unit        TEXT,
    status      TEXT NOT NULL,
    extractor   TEXT,
    source_file TEXT,
    location    TEXT,
    quote       TEXT,
    loaded_at   TEXT NOT NULL,
    PRIMARY KEY (bank, quarter, metric)
);
"""


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def save(con, bank: str, quarter: str, results: dict, source_file: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for key, r in results.items():
        e = r.extraction
        rows.append((bank, quarter, key, r.value, e.unit if e else None, r.status,
                     e.extractor if e else None, source_file, e.loc if e else None,
                     e.quote if e else None, now))
    con.executemany("INSERT OR REPLACE INTO quarterly_metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()


def quarter_key(q: str) -> tuple[int, int]:
    """'Q2-2027' -> (2027, 2) so quarters sort in time order."""
    qn, fy = q[1], q.split("-")[1]
    return int(fy), int(qn)


def history(con, bank: str, usable_only: bool = True) -> dict[str, dict[str, float]]:
    sql = "SELECT quarter, metric, value FROM quarterly_metrics WHERE bank=?"
    if usable_only:
        sql += " AND status IN ('PASS','REVIEW')"
    out: dict[str, dict[str, float]] = {}
    for q, m, v in con.execute(sql, (bank,)):
        out.setdefault(q, {})[m] = v
    return dict(sorted(out.items(), key=lambda kv: quarter_key(kv[0])))


def previous_quarter(con, bank: str, quarter: str) -> dict | None:
    earlier = [q for q in history(con, bank) if quarter_key(q) < quarter_key(quarter)]
    return history(con, bank)[earlier[-1]] if earlier else None
