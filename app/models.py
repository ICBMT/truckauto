from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class Carrier(Base):
    __tablename__ = "carriers"
    id = Column(Integer, primary_key=True, index=True)
    driver_name = Column(String(160), nullable=False, index=True)
    company_name = Column(String(200), default="")
    phone = Column(String(32), default="", index=True)
    phone_e164 = Column(String(32), default="", index=True)
    email = Column(String(160), default="")
    mc_number = Column(String(32), default="")
    dot_number = Column(String(32), default="", index=True)
    truck_type = Column(String(64), default="Dry Van", index=True)
    equipment = Column(String(120), default="")
    home_base_city = Column(String(80), default="")
    home_base_state = Column(String(8), default="", index=True)
    status = Column(String(24), default="active", index=True)  # active | inactive | do_not_contact
    availability = Column(String(24), default="available", index=True)
    phone_status = Column(String(32), default="unverified", index=True)
    phone_carrier = Column(String(80), default="")
    phone_type = Column(String(32), default="")  # mobile | landline | voip | toll_free | ...

    # ---- risk engine output ----
    answerability_score = Column(Integer, default=0)
    activation_probability = Column(Integer, default=0)
    company_alive_score = Column(Integer, default=0)
    risk_tier = Column(String(16), default="unknown", index=True)
    risk_confidence = Column(Integer, default=0)
    activation_band = Column(String(16), default="inactive", index=True)
    contactability_score = Column(Integer, default=0, index=True)
    best_channel = Column(String(16), default="", index=True)

    # ---- email channel ----
    email_status = Column(String(16), default="unknown", index=True)
    email_score = Column(Integer, default=0)
    email_detail = Column(Text, default="[]")
    risk_reasons = Column(Text, default="[]")

    # ---- carrier registry (FMCSA census via the US DOT open data portal) ----
    authority_status = Column(String(32), default="")
    oos_date = Column(String(32), default="")
    mcs150_date = Column(String(32), default="")
    power_units = Column(Integer, default=0)
    drivers = Column(Integer, default=0)

    # ---- provenance ----
    external_id = Column(String(64), default="", index=True)
    source = Column(String(32), default="manual")     # dot_census | census_csv | csv_import | manual
    source_detail = Column(String(200), default="")
    last_fetched_at = Column(DateTime, nullable=True)
    last_verified_at = Column(DateTime, nullable=True)

    rating = Column(Float, default=5.0)
    total_loads = Column(Integer, default=0)
    notes = Column(Text, default="")
    last_contacted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    loads = relationship("Load", back_populates="carrier")
    call_logs = relationship("CallLog", back_populates="carrier", cascade="all, delete-orphan")


class Load(Base):
    __tablename__ = "loads"
    id = Column(Integer, primary_key=True, index=True)
    load_number = Column(String(32), unique=True, index=True)
    origin = Column(String(160), default="")
    destination = Column(String(160), default="")
    pickup_date = Column(String(32), default="")
    delivery_date = Column(String(32), default="")
    equipment = Column(String(64), default="Dry Van")
    weight = Column(String(32), default="")
    commodity = Column(String(160), default="")
    rate = Column(Float, default=0)
    miles = Column(Integer, default=0)
    status = Column(String(24), default="available", index=True)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=True)
    broker = Column(String(120), default="")
    notes = Column(Text, default="")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    carrier = relationship("Carrier", back_populates="loads")


class CallLog(Base):
    __tablename__ = "call_logs"
    id = Column(Integer, primary_key=True, index=True)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=False, index=True)
    outcome = Column(String(32), default="answered", index=True)
    duration_sec = Column(Integer, default=0)
    notes = Column(Text, default="")
    follow_up_date = Column(String(32), default="")
    called_at = Column(DateTime, server_default=func.now())

    carrier = relationship("Carrier", back_populates="call_logs")


class FetchJob(Base):
    """A running (or finished) harvest of carrier records from a data provider."""
    __tablename__ = "fetch_jobs"
    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(32), default="dot_census", index=True)
    mode = Column(String(24), default="harvest")     # harvest | refresh
    params = Column(Text, default="{}")              # JSON filters
    target_count = Column(Integer, nullable=True)    # null = run until stopped
    continuous = Column(Boolean, default=False)
    status = Column(String(16), default="queued", index=True)  # queued|running|stopping|stopped|done|error
    found = Column(Integer, default=0)
    created_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)
    skipped = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    callable_count = Column(Integer, default=0)
    dead_count = Column(Integer, default=0)
    progress_note = Column(String(300), default="")
    log = Column(Text, default="")
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())


class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, index=True)
    value = Column(Text, default="")
