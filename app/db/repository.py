from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from app.db.models import (
    Category,
    CategoryDailyStat,
    DailyStat,
    EvaluationRecord,
    RagExample,
    SeenAd,
)

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    api_url TEXT NOT NULL,
    query_params_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    poll_interval_sec INTEGER NOT NULL DEFAULT 75,
    min_price_byn REAL,
    max_price_byn REAL,
    stop_words_json TEXT NOT NULL DEFAULT '[]',
    reference_config TEXT NOT NULL DEFAULT '',
    adjustments_table TEXT NOT NULL DEFAULT '',
    min_discount_percent REAL NOT NULL DEFAULT 10.0,
    min_deal_score INTEGER NOT NULL DEFAULT 6,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_polled_at TEXT
);

CREATE TABLE IF NOT EXISTS seen_ads (
    ad_id TEXT PRIMARY KEY,
    category_id INTEGER NOT NULL,
    seller_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    ad_url TEXT NOT NULL DEFAULT '',
    price_byn REAL NOT NULL,
    last_price_byn REAL NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'seen',
    filter_reason TEXT,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_seen_ads_category ON seen_ads(category_id);

CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    price_byn REAL NOT NULL,
    old_price_byn REAL,
    extracted_specs_json TEXT NOT NULL DEFAULT '{}',
    base_price_byn REAL NOT NULL,
    adjustments_json TEXT NOT NULL DEFAULT '[]',
    estimated_market_price_byn REAL NOT NULL,
    discount_percent REAL NOT NULL,
    red_flags_json TEXT NOT NULL DEFAULT '[]',
    deal_score INTEGER NOT NULL,
    is_below_market INTEGER NOT NULL,
    needs_more_photos INTEGER NOT NULL DEFAULT 0,
    short_summary TEXT NOT NULL DEFAULT '',
    model_used TEXT NOT NULL DEFAULT '',
    passes_count INTEGER NOT NULL DEFAULT 1,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    alerted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_evaluations_cat_date ON evaluations(category_id, created_at);

CREATE TABLE IF NOT EXISTS blocked_sellers (
    seller_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id TEXT NOT NULL,
    category_id INTEGER,
    user_id INTEGER NOT NULL,
    vote TEXT NOT NULL CHECK(vote IN ('up', 'down')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_stats (
    stat_date TEXT PRIMARY KEY,
    filtered_count INTEGER NOT NULL DEFAULT 0,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    alert_count INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS category_daily_stats (
    stat_date TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    filtered_count INTEGER NOT NULL DEFAULT 0,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    alert_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (stat_date, category_id),
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bot_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        if self.path != Path(":memory:"):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._conn

    # ------------------------------------------------------------------
    # Bot state (pause flag, quota notification date, etc.)
    # ------------------------------------------------------------------
    async def get_state(self, key: str, default: str | None = None) -> str | None:
        async with self.conn.execute(
            "SELECT value FROM bot_state WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return row["value"] if row else default

    async def set_state(self, key: str, value: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO bot_state (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        await self.conn.commit()

    async def is_paused(self) -> bool:
        val = await self.get_state("monitoring_paused", "0")
        return val == "1"

    async def set_paused(self, paused: bool) -> None:
        await self.set_state("monitoring_paused", "1" if paused else "0")

    # ------------------------------------------------------------------
    # Categories
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_category(row: aiosqlite.Row) -> Category:
        return Category(
            id=row["id"],
            name=row["name"],
            source_url=row["source_url"],
            api_url=row["api_url"],
            query_params=json.loads(row["query_params_json"] or "{}"),
            is_active=bool(row["is_active"]),
            poll_interval_sec=row["poll_interval_sec"],
            min_price_byn=row["min_price_byn"],
            max_price_byn=row["max_price_byn"],
            stop_words=json.loads(row["stop_words_json"] or "[]"),
            reference_config=row["reference_config"] or "",
            adjustments_table=row["adjustments_table"] or "",
            min_discount_percent=row["min_discount_percent"],
            min_deal_score=row["min_deal_score"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_polled_at=row["last_polled_at"],
        )

    async def create_category(
        self,
        *,
        name: str,
        source_url: str,
        api_url: str,
        query_params: dict[str, Any],
        poll_interval_sec: int = 75,
        min_price_byn: float | None = None,
        max_price_byn: float | None = None,
        stop_words: list[str] | None = None,
        reference_config: str = "",
        adjustments_table: str = "",
        min_discount_percent: float = 10.0,
        min_deal_score: int = 6,
        is_active: bool = True,
    ) -> Category:
        now = utc_now_iso()
        cur = await self.conn.execute(
            """
            INSERT INTO categories (
                name, source_url, api_url, query_params_json, is_active,
                poll_interval_sec, min_price_byn, max_price_byn, stop_words_json,
                reference_config, adjustments_table, min_discount_percent,
                min_deal_score, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                source_url,
                api_url,
                json.dumps(query_params, ensure_ascii=False),
                1 if is_active else 0,
                poll_interval_sec,
                min_price_byn,
                max_price_byn,
                json.dumps(stop_words or [], ensure_ascii=False),
                reference_config,
                adjustments_table,
                min_discount_percent,
                min_deal_score,
                now,
                now,
            ),
        )
        await self.conn.commit()
        cat = await self.get_category(int(cur.lastrowid))
        assert cat is not None
        return cat

    async def get_category(self, category_id: int) -> Category | None:
        async with self.conn.execute(
            "SELECT * FROM categories WHERE id = ?", (category_id,)
        ) as cur:
            row = await cur.fetchone()
            return self._row_to_category(row) if row else None

    async def list_categories(self, active_only: bool = False) -> list[Category]:
        sql = "SELECT * FROM categories"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY id ASC"
        async with self.conn.execute(sql) as cur:
            rows = await cur.fetchall()
            return [self._row_to_category(r) for r in rows]

    async def update_category(self, category_id: int, **fields: Any) -> Category | None:
        allowed = {
            "name",
            "source_url",
            "api_url",
            "query_params",
            "is_active",
            "poll_interval_sec",
            "min_price_byn",
            "max_price_byn",
            "stop_words",
            "reference_config",
            "adjustments_table",
            "min_discount_percent",
            "min_deal_score",
            "last_polled_at",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"Unsupported category field: {key}")
            if key == "query_params":
                updates.append("query_params_json = ?")
                values.append(json.dumps(value, ensure_ascii=False))
            elif key == "stop_words":
                updates.append("stop_words_json = ?")
                values.append(json.dumps(value, ensure_ascii=False))
            elif key == "is_active":
                updates.append("is_active = ?")
                values.append(1 if value else 0)
            else:
                updates.append(f"{key} = ?")
                values.append(value)

        if not updates:
            return await self.get_category(category_id)

        updates.append("updated_at = ?")
        values.append(utc_now_iso())
        values.append(category_id)

        await self.conn.execute(
            f"UPDATE categories SET {', '.join(updates)} WHERE id = ?",
            values,
        )
        await self.conn.commit()
        return await self.get_category(category_id)

    async def delete_category(self, category_id: int) -> None:
        await self.conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Seen ads & deduplication / price drop detection
    # ------------------------------------------------------------------
    async def get_seen_ad(self, ad_id: str) -> SeenAd | None:
        async with self.conn.execute(
            "SELECT * FROM seen_ads WHERE ad_id = ?", (ad_id,)
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return None
            return SeenAd(
                ad_id=row["ad_id"],
                category_id=row["category_id"],
                seller_id=row["seller_id"],
                title=row["title"],
                ad_url=row["ad_url"],
                price_byn=row["price_byn"],
                last_price_byn=row["last_price_byn"],
                first_seen_at=row["first_seen_at"],
                last_seen_at=row["last_seen_at"],
                status=row["status"],
                filter_reason=row["filter_reason"],
            )

    async def record_seen_ad(
        self,
        *,
        ad_id: str,
        category_id: int,
        seller_id: str | None,
        title: str,
        ad_url: str,
        price_byn: float,
        status: str = "seen",
        filter_reason: str | None = None,
    ) -> tuple[bool, float | None]:
        """Store or update ad sighting.

        Returns (should_process, old_price_if_dropped).
        - New ad -> (True, None)
        - Existing ad with same/higher price -> (False, None)
        - Existing ad with strictly lower price -> (True, previous_price)
        """
        existing = await self.get_seen_ad(ad_id)
        now = utc_now_iso()
        if existing is None:
            await self.conn.execute(
                """
                INSERT INTO seen_ads (
                    ad_id, category_id, seller_id, title, ad_url,
                    price_byn, last_price_byn, first_seen_at, last_seen_at,
                    status, filter_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ad_id,
                    category_id,
                    seller_id,
                    title,
                    ad_url,
                    price_byn,
                    price_byn,
                    now,
                    now,
                    status,
                    filter_reason,
                ),
            )
            await self.conn.commit()
            return True, None

        # Price dropped strictly
        if price_byn > 0 and existing.last_price_byn > 0 and price_byn < existing.last_price_byn:
            old_price = existing.last_price_byn
            await self.conn.execute(
                """
                UPDATE seen_ads
                SET price_byn = ?, last_price_byn = ?, last_seen_at = ?,
                    title = ?, ad_url = ?, seller_id = ?, status = ?, filter_reason = ?
                WHERE ad_id = ?
                """,
                (
                    price_byn,
                    price_byn,
                    now,
                    title,
                    ad_url,
                    seller_id,
                    status,
                    filter_reason,
                    ad_id,
                ),
            )
            await self.conn.commit()
            return True, old_price

        # Same or higher price: touch last_seen_at only
        await self.conn.execute(
            "UPDATE seen_ads SET last_seen_at = ? WHERE ad_id = ?",
            (now, ad_id),
        )
        await self.conn.commit()
        return False, None

    async def update_seen_ad_status(
        self, ad_id: str, status: str, filter_reason: str | None = None
    ) -> None:
        await self.conn.execute(
            "UPDATE seen_ads SET status = ?, filter_reason = ? WHERE ad_id = ?",
            (status, filter_reason, ad_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Blocked sellers
    # ------------------------------------------------------------------
    async def is_seller_blocked(self, seller_id: str | None) -> bool:
        if not seller_id:
            return False
        async with self.conn.execute(
            "SELECT 1 FROM blocked_sellers WHERE seller_id = ?", (seller_id,)
        ) as cur:
            return await cur.fetchone() is not None

    async def block_seller(self, seller_id: str, reason: str = "Added from Telegram") -> None:
        await self.conn.execute(
            """
            INSERT INTO blocked_sellers (seller_id, reason, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(seller_id) DO UPDATE SET reason = excluded.reason
            """,
            (seller_id, reason, utc_now_iso()),
        )
        await self.conn.commit()

    async def get_blocked_sellers(self) -> set[str]:
        async with self.conn.execute("SELECT seller_id FROM blocked_sellers") as cur:
            rows = await cur.fetchall()
            return {r["seller_id"] for r in rows}

    # ------------------------------------------------------------------
    # Evaluations & RAG-lite
    # ------------------------------------------------------------------
    async def save_evaluation(
        self,
        *,
        ad_id: str,
        category_id: int,
        price_byn: float,
        old_price_byn: float | None,
        extracted_specs: dict[str, str],
        base_price_byn: float,
        adjustments: list[dict[str, Any]],
        estimated_market_price_byn: float,
        discount_percent: float,
        red_flags: list[str],
        deal_score: int,
        is_below_market: bool,
        needs_more_photos: bool,
        short_summary: str,
        model_used: str,
        passes_count: int,
        input_tokens: int,
        output_tokens: int,
        alerted: bool,
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO evaluations (
                ad_id, category_id, price_byn, old_price_byn,
                extracted_specs_json, base_price_byn, adjustments_json,
                estimated_market_price_byn, discount_percent, red_flags_json,
                deal_score, is_below_market, needs_more_photos, short_summary,
                model_used, passes_count, input_tokens, output_tokens, alerted, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ad_id,
                category_id,
                price_byn,
                old_price_byn,
                json.dumps(extracted_specs, ensure_ascii=False),
                base_price_byn,
                json.dumps(adjustments, ensure_ascii=False),
                estimated_market_price_byn,
                discount_percent,
                json.dumps(red_flags, ensure_ascii=False),
                deal_score,
                1 if is_below_market else 0,
                1 if needs_more_photos else 0,
                short_summary,
                model_used,
                passes_count,
                input_tokens,
                output_tokens,
                1 if alerted else 0,
                utc_now_iso(),
            ),
        )
        await self.conn.commit()
        return int(cur.lastrowid)

    async def get_recent_rag_examples(
        self,
        category_id: int,
        *,
        limit: int = 8,
        max_age_days: int = 14,
        exclude_ad_id: str | None = None,
    ) -> list[RagExample]:
        if limit <= 0:
            return []
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).replace(
            microsecond=0
        ).isoformat()
        params: list[Any] = [category_id, cutoff]
        exclude_sql = ""
        if exclude_ad_id:
            exclude_sql = " AND e.ad_id != ?"
            params.append(exclude_ad_id)
        params.append(limit)
        sql = f"""
            SELECT e.ad_id, COALESCE(s.title, '') AS title, e.price_byn,
                   e.extracted_specs_json, e.created_at
            FROM evaluations e
            LEFT JOIN seen_ads s ON s.ad_id = e.ad_id
            WHERE e.category_id = ?
              AND e.created_at >= ?
              AND e.extracted_specs_json != '{{}}'
              {exclude_sql}
            ORDER BY e.created_at DESC
            LIMIT ?
        """
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [
                RagExample(
                    ad_id=r["ad_id"],
                    title=r["title"],
                    price_byn=r["price_byn"],
                    extracted_specs=json.loads(r["extracted_specs_json"] or "{}"),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Feedback
    # ------------------------------------------------------------------
    async def save_feedback(
        self, ad_id: str, user_id: int, vote: str, category_id: int | None = None
    ) -> None:
        if vote not in ("up", "down"):
            raise ValueError("vote must be 'up' or 'down'")
        await self.conn.execute(
            """
            INSERT INTO feedback (ad_id, category_id, user_id, vote, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ad_id, category_id, user_id, vote, utc_now_iso()),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Daily statistics
    # ------------------------------------------------------------------
    async def increment_stats(
        self,
        *,
        category_id: int | None = None,
        filtered: int = 0,
        llm_calls: int = 0,
        alerts: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        errors: int = 0,
        stat_date: str | None = None,
    ) -> None:
        day = stat_date or today_str()
        await self.conn.execute(
            """
            INSERT INTO daily_stats (
                stat_date, filtered_count, llm_calls, alert_count,
                input_tokens, output_tokens, error_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(stat_date) DO UPDATE SET
                filtered_count = filtered_count + excluded.filtered_count,
                llm_calls = llm_calls + excluded.llm_calls,
                alert_count = alert_count + excluded.alert_count,
                input_tokens = input_tokens + excluded.input_tokens,
                output_tokens = output_tokens + excluded.output_tokens,
                error_count = error_count + excluded.error_count
            """,
            (day, filtered, llm_calls, alerts, input_tokens, output_tokens, errors),
        )
        if category_id is not None:
            await self.conn.execute(
                """
                INSERT INTO category_daily_stats (
                    stat_date, category_id, filtered_count, llm_calls, alert_count
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(stat_date, category_id) DO UPDATE SET
                    filtered_count = filtered_count + excluded.filtered_count,
                    llm_calls = llm_calls + excluded.llm_calls,
                    alert_count = alert_count + excluded.alert_count
                """,
                (day, category_id, filtered, llm_calls, alerts),
            )
        await self.conn.commit()

    async def get_daily_stat(self, stat_date: str | None = None) -> DailyStat:
        day = stat_date or today_str()
        async with self.conn.execute(
            "SELECT * FROM daily_stats WHERE stat_date = ?", (day,)
        ) as cur:
            row = await cur.fetchone()
            if not row:
                return DailyStat(stat_date=day)
            return DailyStat(
                stat_date=row["stat_date"],
                filtered_count=row["filtered_count"],
                llm_calls=row["llm_calls"],
                alert_count=row["alert_count"],
                input_tokens=row["input_tokens"],
                output_tokens=row["output_tokens"],
                error_count=row["error_count"],
            )

    async def get_category_daily_stats(
        self, stat_date: str | None = None
    ) -> dict[int, CategoryDailyStat]:
        day = stat_date or today_str()
        async with self.conn.execute(
            "SELECT * FROM category_daily_stats WHERE stat_date = ?", (day,)
        ) as cur:
            rows = await cur.fetchall()
            return {
                r["category_id"]: CategoryDailyStat(
                    category_id=r["category_id"],
                    filtered_count=r["filtered_count"],
                    llm_calls=r["llm_calls"],
                    alert_count=r["alert_count"],
                )
                for r in rows
            }
