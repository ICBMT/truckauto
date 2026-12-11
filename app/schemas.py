from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from datetime import datetime


class CarrierBase(BaseModel):
    driver_name: str = Field(..., min_length=1, max_length=160)
    company_name: str = ""
    phone: str = ""
    email: str = ""
    mc_number: str = ""
    dot_number: str = ""
    truck_type: str = "Dry Van"
    equipment: str = ""
    home_base_city: str = ""
    home_base_state: str = ""
    status: str = "active"
    availability: str = "available"
    rating: float = 5.0
    notes: str = ""
    source: str = "manual"
    authority_status: str = ""
    oos_date: str = ""
    mcs150_date: str = ""
    power_units: int = 0
    drivers: int = 0


class CarrierCreate(CarrierBase):
    pass


class CarrierUpdate(BaseModel):
    driver_name: Optional[str] = None
    company_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    mc_number: Optional[str] = None
    dot_number: Optional[str] = None
    truck_type: Optional[str] = None
    equipment: Optional[str] = None
    home_base_city: Optional[str] = None
    home_base_state: Optional[str] = None
    status: Optional[str] = None
    availability: Optional[str] = None
    rating: Optional[float] = None
    notes: Optional[str] = None
    authority_status: Optional[str] = None
    oos_date: Optional[str] = None
    mcs150_date: Optional[str] = None
    power_units: Optional[int] = None
    drivers: Optional[int] = None


class CarrierOut(CarrierBase):
    id: int
    phone_e164: str = ""
    phone_status: str = "unverified"
    phone_carrier: str = ""
    phone_type: str = ""
    answerability_score: int = 0
    activation_probability: int = 0
    company_alive_score: int = 0
    risk_tier: str = "unknown"
    risk_confidence: int = 0
    activation_band: str = "inactive"
    contactability_score: int = 0
    best_channel: str = ""
    email_status: str = "unknown"
    email_score: int = 0
    email_detail: str = "[]"
    risk_reasons: str = "[]"
    external_id: str = ""
    source_detail: str = ""
    last_fetched_at: Optional[datetime] = None
    last_verified_at: Optional[datetime] = None
    total_loads: int = 0
    last_contacted_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class LoadBase(BaseModel):
    load_number: str = Field(..., min_length=1)
    origin: str = ""
    destination: str = ""
    pickup_date: str = ""
    delivery_date: str = ""
    equipment: str = "Dry Van"
    weight: str = ""
    commodity: str = ""
    rate: float = 0
    miles: int = 0
    status: str = "available"
    carrier_id: Optional[int] = None
    broker: str = ""
    notes: str = ""


class LoadCreate(LoadBase):
    pass


class LoadUpdate(BaseModel):
    origin: Optional[str] = None
    destination: Optional[str] = None
    pickup_date: Optional[str] = None
    delivery_date: Optional[str] = None
    equipment: Optional[str] = None
    weight: Optional[str] = None
    commodity: Optional[str] = None
    rate: Optional[float] = None
    miles: Optional[int] = None
    status: Optional[str] = None
    carrier_id: Optional[int] = None
    broker: Optional[str] = None
    notes: Optional[str] = None


class LoadOut(LoadBase):
    id: int
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class CallLogCreate(BaseModel):
    carrier_id: int
    outcome: str = "answered"
    duration_sec: int = 0
    notes: str = ""
    follow_up_date: str = ""


class CallLogOut(CallLogCreate):
    id: int
    called_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class VerifyResult(BaseModel):
    phone: str
    phone_e164: str
    valid: bool
    phone_status: str
    phone_type: str = ""
    phone_carrier: str = ""
    answerability_score: int = 0
    activation_probability: int = 0
    risk_tier: str = ""
    detail: str = ""
    source: str = "offline"


class ImportResult(BaseModel):
    total: int
    created: int
    skipped_duplicates: int
    errors: list[str] = []


class DashboardStats(BaseModel):
    total_carriers: int
    active_carriers: int
    available_now: int
    verified_numbers: int
    unverified_numbers: int
    invalid_numbers: int
    avg_contactability: float = 0.0
    email_live: int = 0
    phone_reachable: int = 0
    callable_count: int = 0
    caution_count: int = 0
    stale_count: int = 0
    dead_count: int = 0
    avg_activation: float = 0.0
    total_loads: int
    active_loads: int
    total_calls: int
    answer_rate: float
    voicemail_rate: float
    no_answer_rate: float
