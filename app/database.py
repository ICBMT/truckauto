import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./truckauto.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columns added after the first release. SQLite's ALTER TABLE ADD COLUMN is
# cheap and safe, so existing installs upgrade in place without losing data.
_ADDED_COLUMNS = {
    "carriers": [
        ("activation_probability", "INTEGER DEFAULT 0"),
        ("company_alive_score", "INTEGER DEFAULT 0"),
        ("risk_tier", "VARCHAR(16) DEFAULT 'unknown'"),
        ("risk_confidence", "INTEGER DEFAULT 0"),
        ("activation_band", "VARCHAR(16) DEFAULT 'inactive'"),
        ("risk_reasons", "TEXT DEFAULT '[]'"),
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


def _migrate():
    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns:
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db():
    from app import models  # noqa: F401  (registers tables)
    Base.metadata.create_all(bind=engine)
    _migrate()
