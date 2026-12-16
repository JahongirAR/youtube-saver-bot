import asyncpg

pool: asyncpg.Pool | None = None

# Kun chegarasi Toshkent vaqti bilan hisoblanadi
TODAY = "(now() AT TIME ZONE 'Asia/Tashkent')::date"

SCHEMA = """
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


async def init(dsn: str) -> None:
    global pool
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5)
    async with pool.acquire() as c:
        await c.execute(SCHEMA)


async def close() -> None:
    if pool:
        await pool.close()


async def upsert_user(user_id: int, username: str | None, full_name: str | None) -> None:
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


async def used_today(user_id: int) -> int:
    row = await pool.fetchrow(
        f"SELECT count FROM daily_usage WHERE user_id = $1 AND day = {TODAY}",
        user_id,
    )
    return row["count"] if row else 0


async def reserve_download_slot(user_id: int, daily_limit: int | None) -> bool:
    if daily_limit is None:
        return True
    row = await pool.fetchrow(
        f"""
        INSERT INTO daily_usage (user_id, day, count)
        VALUES ($1, {TODAY}, 1)
        ON CONFLICT (user_id, day) DO UPDATE
        SET count = daily_usage.count + 1
        WHERE daily_usage.count < $2
        RETURNING count
        """,
        user_id,
        daily_limit,
    )
    return row is not None


async def release_download_slot(user_id: int) -> None:
    async with pool.acquire() as c:
        async with c.transaction():
            row = await c.fetchrow(
                f"SELECT count FROM daily_usage WHERE user_id = $1 AND day = {TODAY} FOR UPDATE",
                user_id,
            )
            if not row:
                return
            if row["count"] <= 1:
                await c.execute(
                    f"DELETE FROM daily_usage WHERE user_id = $1 AND day = {TODAY}",
                    user_id,
                )
            else:
                await c.execute(
                    f"UPDATE daily_usage SET count = count - 1 WHERE user_id = $1 AND day = {TODAY}",
                    user_id,
                )


async def add_download(
    user_id: int, url: str, quality: str, final_quality: str, size_mb: float
) -> None:
    """Muvaffaqiyatli yuklashni tarixga yozadi; limit oldindan band qilingan."""
    await pool.execute(
        """
        INSERT INTO downloads (user_id, url, quality, final_quality, size_mb)
        VALUES ($1, $2, $3, $4, $5)
        """,
        user_id, url, quality, final_quality, size_mb,
    )


async def stats() -> dict:
    row = await pool.fetchrow(
        f"""
        SELECT
          (SELECT count(*) FROM users) AS users,
          (SELECT count(*) FROM users
             WHERE last_seen >= now() - interval '24 hours') AS active_24h,
          (SELECT count(*) FROM downloads) AS downloads_total,
          (SELECT count(*) FROM downloads
             WHERE (created_at AT TIME ZONE 'Asia/Tashkent')::date = {TODAY}) AS downloads_today
        """
    )
    return dict(row)