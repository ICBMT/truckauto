"""Database engine, session factory and forward-only schema migration."""
from __future__ import annotations

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

if settings.is_sqlite:
    _connect_args = {"check_same_thread": False}
    _engine_kwargs = {}
else:
    _connect_args = {}
    _engine_kwargs = {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_pre_ping": True,
        "pool_recycle": 1800,
    }

engine = create_engine(
    settings.database_url,
    connect_args=_connect_args,
    echo=settings.db_echo,
    future=True,
    **_engine_kwargs,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columns added after a release. SQLite cannot drop or alter columns cheaply, so
# upgrades are additive: existing installs gain the new columns with defaults and
# keep every row.
_ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "carriers": [
        ("activation_probability", "INTEGER DEFAULT 0"),
        ("company_alive_score", "INTEGER DEFAULT 0"),
        ("risk_tier", "VARCHAR(16) DEFAULT 'unknown'"),
        ("risk_confidence", "INTEGER DEFAULT 0"),
        ("risk_reasons", "TEXT DEFAULT '[]'"),
        ("activation_band", "VARCHAR(16) DEFAULT 'inactive'"),
        ("contactability_score", "INTEGER DEFAULT 0"),
        ("best_channel", "VARCHAR(16) DEFAULT ''"),
        ("email_status", "VARCHAR(16) DEFAULT 'unknown'"),
        ("email_score", "INTEGER DEFAULT 0"),
        ("email_detail", "TEXT DEFAULT '[]'"),
        ("authority_status", "VARCHAR(32) DEFAULT ''"),
        ("oos_date", "VARCHAR(32) DEFAULT ''"),
        ("mcs150_date", "VARCHAR(32) DEFAULT ''"),
        ("power_units", "INTEGER DEFAULT 0"),
        ("drivers", "INTEGER DEFAULT 0"),
        ("external_id", "VARCHAR(64) DEFAULT ''"),
        ("source_detail", "VARCHAR(200) DEFAULT ''"),
        ("last_fetched_at", "DATETIME"),
    ],
}

_ADDED_INDEXES: dict[str, list[tuple[str, str]]] = {
    "carriers": [
        ("ix_carriers_contactability", "contactability_score"),
        ("ix_carriers_risk_tier", "risk_tier"),
        ("ix_carriers_external_id", "external_id"),
        ("ix_carriers_dot_number", "dot_number"),
        ("ix_carriers_phone_e164", "phone_e164"),
        ("ix_carriers_state", "home_base_state"),
    ],
}


def migrate() -> dict:
    """Add missing columns and indexes. Safe to run on every boot."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    added_columns: list[str] = []
    added_indexes: list[str] = []

    with engine.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in tables:
                continue
            present = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns:
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    added_columns.append(f"{table}.{name}")

        for table, indexes in _ADDED_INDEXES.items():
            if table not in tables:
                continue
            existing = {i["name"] for i in insp.get_indexes(table)}
            for index_name, column in indexes:
                if index_name in existing:
                    continue
                if column not in {c["name"] for c in insp.get_columns(table)}:
                    continue
                try:
                    conn.execute(text(
                        f"CREATE INDEX IF NOT EXISTS {index_name} ON {table} ({column})"
                    ))
                    added_indexes.append(index_name)
                except Exception:
                    pass

    return {"columns": added_columns, "indexes": added_indexes}


def init_db() -> dict:
    import importlib
    importlib.import_module("app.models")   # registers the ORM tables on Base.metadata
    Base.metadata.create_all(bind=engine)
    return migrate()


def healthcheck() -> tuple[bool, str]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
