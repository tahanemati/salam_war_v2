from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from bot.config import settings


class Base(DeclarativeBase):
    pass


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
)

async_session_maker = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# ستون‌های جدید ورژن ۲ برای مهاجرت امن روی دیتابیس فعلی (PostgreSQL و SQLite)
# فرمت: (نام جدول، نام ستون، تعریف در PostgreSQL، تعریف در SQLite)
V2_COLUMN_MIGRATIONS: list[tuple[str, str, str, str]] = [
    ("users", "xp", "BIGINT NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "streak_days", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "last_streak_date", "VARCHAR(10)", "VARCHAR(10)"),
    ("users", "referred_by_id", "INTEGER", "INTEGER"),
    ("users", "bp_started_at", "TIMESTAMPTZ", "DATETIME"),
    ("users", "bp_expires_at", "TIMESTAMPTZ", "DATETIME"),
    ("users", "bp_cycle_id", "VARCHAR(32) NOT NULL DEFAULT ''", "VARCHAR(32) NOT NULL DEFAULT ''"),
    ("users", "medal_badge", "VARCHAR(30) NOT NULL DEFAULT ''", "VARCHAR(30) NOT NULL DEFAULT ''"),
    ("tribes", "pinned_order", "TEXT NOT NULL DEFAULT ''", "TEXT NOT NULL DEFAULT ''"),
    ("tribes", "last_ping_at", "TIMESTAMPTZ", "DATETIME"),
    ("tribes", "last_emergency_shield_at", "TIMESTAMPTZ", "DATETIME"),
    ("territories", "protected_until", "TIMESTAMPTZ", "DATETIME"),
    ("operations", "target_territory_id", "INTEGER", "INTEGER"),
    ("coin_packages", "item_type", "VARCHAR(20) NOT NULL DEFAULT 'coins'", "VARCHAR(20) NOT NULL DEFAULT 'coins'"),
    ("coin_orders", "item_type", "VARCHAR(20) NOT NULL DEFAULT 'coins'", "VARCHAR(20) NOT NULL DEFAULT 'coins'"),
]


def _apply_v2_migrations(sync_conn) -> None:
    inspector = inspect(sync_conn)
    existing_tables = set(inspector.get_table_names())
    is_pg = sync_conn.dialect.name == "postgresql"

    for table_name, col_name, pg_def, sqlite_def in V2_COLUMN_MIGRATIONS:
        if table_name not in existing_tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
        if col_name not in existing_cols:
            col_def = pg_def if is_pg else sqlite_def
            sync_conn.execute(
                text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
            )


async def init_db() -> None:
    # ایمپورت مدل‌ها برای ثبت در Metadata قبل از ساخت جداول
    import db.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_apply_v2_migrations)