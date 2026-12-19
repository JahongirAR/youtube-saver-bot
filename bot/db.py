import asyncpg
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "youtube_saver.sqlite3"

connection: sqlite3.Connection | None = None
pool: asyncpg.Pool | None = None
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    full_name  TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_usage (
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    day     TEXT    NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS downloads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    url           TEXT,
    quality       TEXT,
    final_quality TEXT,
    size_mb       REAL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'))
);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    BIGINT PRIMARY KEY,
    username   TEXT,
    full_name  TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS daily_usage (
    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    day     DATE   NOT NULL,
    count   INT    NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS downloads (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    url           TEXT,
    quality       TEXT,
    final_quality TEXT,
    size_mb       REAL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def _today_tashkent() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=5)).date().isoformat()


def _get_connection() -> sqlite3.Connection:
    if connection is None:
        raise RuntimeError("Ma'lumotlar bazasi ishga tushirilmagan")
    return connection


async def init(database_path: str | Path | None = None) -> None:
    global connection, pool
    target = str(database_path) if database_path else str(DEFAULT_DATABASE_PATH)
    await close()
    if target.startswith(("postgresql://", "postgres://")):
        new_pool = await asyncpg.create_pool(target, min_size=1, max_size=5)
        try:
            async with new_pool.acquire() as db_connection:
                await db_connection.execute(POSTGRES_SCHEMA)
        except Exception:
            await new_pool.close()
            raise
        pool = new_pool
        return

    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if connection is not None:
            connection.close()
        connection = sqlite3.connect(
            str(path), timeout=30, check_same_thread=False, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)


async def close() -> None:
    global connection, pool
    with _lock:
        if connection is not None:
            connection.close()
            connection = None
    if pool is not None:
        await pool.close()
        pool = None


async def upsert_user(user_id: int, username: str | None, full_name: str | None) -> None:
    if pool is not None:
        await pool.execute(
            """
            INSERT INTO users (user_id, username, full_name)
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO UPDATE
            SET username = EXCLUDED.username,
                full_name = EXCLUDED.full_name,
                last_seen = now()
            """,
            user_id, username, full_name,
        )
        return

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _lock:
        _get_connection().execute(
            """
            INSERT INTO users (user_id, username, full_name, created_at, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                last_seen = excluded.last_seen
            """,
            (user_id, username, full_name, now, now),
        )


async def used_today(user_id: int) -> int:
    if pool is not None:
        row = await pool.fetchrow(
            "SELECT count FROM daily_usage WHERE user_id = $1 AND day = "
            "(now() AT TIME ZONE 'Asia/Tashkent')::date",
            user_id,
        )
        return row["count"] if row else 0

    with _lock:
        row = _get_connection().execute(
            "SELECT count FROM daily_usage WHERE user_id = ? AND day = ?",
            (user_id, _today_tashkent()),
        ).fetchone()
    return row["count"] if row else 0


async def reserve_download_slot(user_id: int, daily_limit: int | None) -> bool:
    if daily_limit is None:
        return True
    if daily_limit <= 0:
        return False

    if pool is not None:
        row = await pool.fetchrow(
            """
            INSERT INTO daily_usage (user_id, day, count)
            VALUES ($1, (now() AT TIME ZONE 'Asia/Tashkent')::date, 1)
            ON CONFLICT (user_id, day) DO UPDATE
            SET count = daily_usage.count + 1
            WHERE daily_usage.count < $2
            RETURNING count
            """,
            user_id,
            daily_limit,
        )
        return row is not None

    today = _today_tashkent()
    with _lock:
        conn = _get_connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
            row = conn.execute(
                "SELECT count FROM daily_usage WHERE user_id = ? AND day = ?",
                (user_id, today),
            ).fetchone()
            if row and row["count"] >= daily_limit:
                conn.execute("COMMIT")
                return False
            conn.execute(
                """
                INSERT INTO daily_usage (user_id, day, count) VALUES (?, ?, 1)
                ON CONFLICT (user_id, day) DO UPDATE SET count = count + 1
                """,
                (user_id, today),
            )
            conn.execute("COMMIT")
            return True
        except Exception:
            conn.execute("ROLLBACK")
            raise


async def release_download_slot(user_id: int) -> None:
    if pool is not None:
        async with pool.acquire() as db_connection:
            async with db_connection.transaction():
                row = await db_connection.fetchrow(
                    "SELECT count FROM daily_usage WHERE user_id = $1 AND day = "
                    "(now() AT TIME ZONE 'Asia/Tashkent')::date FOR UPDATE",
                    user_id,
                )
                if not row:
                    return
                if row["count"] <= 1:
                    await db_connection.execute(
                        "DELETE FROM daily_usage WHERE user_id = $1 AND day = "
                        "(now() AT TIME ZONE 'Asia/Tashkent')::date",
                        user_id,
                    )
                else:
                    await db_connection.execute(
                        "UPDATE daily_usage SET count = count - 1 WHERE user_id = $1 AND day = "
                        "(now() AT TIME ZONE 'Asia/Tashkent')::date",
                        user_id,
                    )
        return

    today = _today_tashkent()
    with _lock:
        conn = _get_connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT count FROM daily_usage WHERE user_id = ? AND day = ?",
                (user_id, today),
            ).fetchone()
            if row:
                if row["count"] <= 1:
                    conn.execute(
                        "DELETE FROM daily_usage WHERE user_id = ? AND day = ?",
                        (user_id, today),
                    )
                else:
                    conn.execute(
                        "UPDATE daily_usage SET count = count - 1 WHERE user_id = ? AND day = ?",
                        (user_id, today),
                    )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


async def add_download(
    user_id: int, url: str, quality: str, final_quality: str, size_mb: float
) -> None:
    """Yuklash tarixini saqlaydi; limit sloti oldindan band qilingan."""
    if pool is not None:
        await pool.execute(
            """
            INSERT INTO downloads (user_id, url, quality, final_quality, size_mb)
            VALUES ($1, $2, $3, $4, $5)
            """,
            user_id, url, quality, final_quality, size_mb,
        )
        return

    with _lock:
        _get_connection().execute(
            """
            INSERT INTO downloads (user_id, url, quality, final_quality, size_mb)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, url, quality, final_quality, size_mb),
        )


async def stats() -> dict:
    if pool is not None:
        row = await pool.fetchrow(
            """
            SELECT
              (SELECT count(*) FROM users) AS users,
              (SELECT count(*) FROM users
                 WHERE last_seen >= now() - interval '24 hours') AS active_24h,
              (SELECT count(*) FROM downloads) AS downloads_total,
              (SELECT count(*) FROM downloads
                 WHERE (created_at AT TIME ZONE 'Asia/Tashkent')::date =
                       (now() AT TIME ZONE 'Asia/Tashkent')::date) AS downloads_today
            """
        )
        return dict(row)

    with _lock:
        row = _get_connection().execute(
            """
            SELECT
              (SELECT count(*) FROM users) AS users,
              (SELECT count(*) FROM users
                 WHERE julianday(last_seen) >= julianday('now', '-24 hours')) AS active_24h,
              (SELECT count(*) FROM downloads) AS downloads_total,
              (SELECT count(*) FROM downloads
                 WHERE date(created_at, '+5 hours') = ?) AS downloads_today
            """,
            (_today_tashkent(),),
        ).fetchone()
    return dict(row)