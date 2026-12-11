from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base

class Carrier(Base):
    __tablename__ = "carriers"
    id = Column(Integer, primary_key=True, index=True)
    driver_name = Column(String(120), nullable=False, index=True)
    company_name = Column(String(160), default="")
    phone = Column(String(32), default="", index=True)
    phone_e164 = Column(String(32), default="", index=True)
    email = Column(String(160), default="")
    mc_number = Column(String(32), default="")
    dot_number = Column(String(32), default="")
    truck_type = Column(String(64), default="Dry Van", index=True)
    equipment = Column(String(120), default="")
    home_base_city = Column(String(80), default="")
    home_base_state = Column(String(8), default="", index=True)
    status = Column(String(24), default="active", index=True)  # active | inactive | do_not_contact
    availability = Column(String(24), default="available", index=True)  # available | on_load | home_time | unavailable
    phone_status = Column(String(32), default="unverified", index=True)  # unverified | verified | invalid | disconnected_risk | voicemail_risk
    phone_carrier = Column(String(80), default="")
    phone_type = Column(String(32), default="")  # mobile | landline | voip | unknown
    answerability_score = Column(Integer, default=0)  # 0-100
    last_verified_at = Column(DateTime, nullable=True)
    rating = Column(Float, default=5.0)
    total_loads = Column(Integer, default=0)
    notes = Column(Text, default="")
    source = Column(String(32), default="manual")  # manual | csv_import | referral | api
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
    status = Column(String(24), default="available", index=True)  # available | assigned | in_transit | delivered | cancelled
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
    outcome = Column(String(32), default="answered", index=True)  # answered | voicemail | no_answer | busy | callback_requested | wrong_number | disconnected
    duration_sec = Column(Integer, default=0)
    notes = Column(Text, default="")
    follow_up_date = Column(String(32), default="")
    called_at = Column(DateTime, server_default=func.now())

    carrier = relationship("Carrier", back_populates="call_logs")

class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, index=True)
    value = Column(Text, default="")
