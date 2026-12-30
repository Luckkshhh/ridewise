"""Pydantic data contracts for the RideWise backend API and validation layer."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DriverStatus = Literal["Available", "Busy", "Offline", "Repositioning"]
EventCategory = Literal["cricket", "sports", "concert", "conference", "exhibition", "festival", "other"]
EventStatus = Literal["upcoming", "ongoing", "completed"]
ZoneStatus = Literal["shortage", "balanced", "surplus"]


class ZoneInput(BaseModel):
    """Raw zone definition loaded from a data provider."""

    model_config = ConfigDict(extra="forbid")

    zone_id: str = Field(..., min_length=1, description="Unique identifier for the zone")
    name: str = Field(..., min_length=1, description="Display name of the Bengaluru zone")
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    available_drivers: int = Field(..., ge=0)
    required_drivers: int = Field(..., ge=0)
    max_capacity: int = Field(..., ge=0)

    @model_validator(mode="after")
    def validate_capacity(self) -> ZoneInput:
        if self.required_drivers > self.max_capacity:
            raise ValueError(
                f"Zone {self.zone_id}: required_drivers ({self.required_drivers}) "
                f"cannot exceed max_capacity ({self.max_capacity})"
            )
        return self


class ZoneResponse(BaseModel):
    """Zone status returned by GET /zones."""

    id: str
    zone_id: str
    name: str
    lat: float
    lng: float
    latitude: float
    longitude: float
    predicted_demand: float = Field(..., ge=0.0)
    available_drivers: int = Field(..., ge=0)
    required_drivers: int = Field(..., ge=0)
    fleet: int = Field(..., ge=0)
    max_capacity: int = Field(..., ge=0)
    status: ZoneStatus


class EventRecord(BaseModel):
    """Event metadata affecting Bengaluru zone ride demand and priority."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1)
    id: str | None = None
    name: str = Field(..., min_length=1)
    category: EventCategory
    venue: str = Field(..., min_length=1)
    zone_id: str | None = Field(default=None, min_length=1)
    zone: str | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    lat: float | None = None
    lng: float | None = None
    date: str = Field(..., description="Event date in YYYY-MM-DD format")
    start_time: str = Field(..., description="Start time in HH:MM format (IST)")
    end_time: str = Field(..., description="End time in HH:MM format (IST)")
    start: float | None = None
    end: float | None = None
    estimated_attendance: int | None = Field(default=None, ge=0)
    attendance: int | None = None
    attendance_source: str | None = None
    source_url: str | None = None
    data_status: str | None = None
    status: EventStatus


class PredictionRecord(BaseModel):
    """15-minute zone demand prediction record."""

    model_config = ConfigDict(extra="forbid")

    zone_id: str = Field(..., min_length=1)
    predicted_demand: float = Field(..., ge=0.0)
    timestamp: datetime
    event_influence: bool
    event_influence_factor: float = Field(default=0.0, ge=0.0, le=1.0)
    related_event_id: str | None = None


class DriverRecord(BaseModel):
    """Driver state record from a simulated or live driver provider."""

    model_config = ConfigDict(extra="forbid")

    driver_id: str = Field(..., min_length=1)
    current_zone: str = Field(..., min_length=1)
    status: DriverStatus
    willing_to_reposition: bool


class PriorityWeights(BaseModel):
    """Configurable weights for the event-aware priority score."""

    model_config = ConfigDict(extra="forbid")

    shortage_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    event_weight: float = Field(default=0.3, ge=0.0, le=1.0)
    distance_weight: float = Field(default=0.2, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_positive_signal(self) -> PriorityWeights:
        if self.shortage_weight + self.event_weight + self.distance_weight == 0:
            raise ValueError("At least one priority weight must be greater than zero")
        return self


class RoadEdge(BaseModel):
    """Weighted undirected edge between two zone nodes."""

    model_config = ConfigDict(extra="forbid")

    from_zone: str = Field(..., min_length=1)
    to_zone: str = Field(..., min_length=1)
    distance_km: float = Field(..., gt=0.0)

    @model_validator(mode="after")
    def validate_not_self_loop(self) -> RoadEdge:
        if self.from_zone == self.to_zone:
            raise ValueError(f"Self-loop edge not allowed for zone {self.from_zone}")
        return self


class RepositionRequest(BaseModel):
    """Optional override payload allowing external modules to call POST /reposition."""

    model_config = ConfigDict(extra="forbid")

    weights: PriorityWeights | None = None
    zones: list[ZoneInput] | None = None
    predictions: list[PredictionRecord] | None = None
    drivers: list[DriverRecord] | None = None
    events: list[EventRecord] | None = None
    edges: list[RoadEdge] | None = None
    reference_time: datetime | None = None
    max_distance_km: float | None = Field(default=None, gt=0.0)
    demand_includes_event: bool = True

    @field_validator("drivers")
    @classmethod
    def ensure_unique_driver_ids(
        cls, drivers: list[DriverRecord] | None
    ) -> list[DriverRecord] | None:
        if drivers is None:
            return None
        seen: set[str] = set()
        for driver in drivers:
            if driver.driver_id in seen:
                raise ValueError(f"Duplicate driver_id detected: {driver.driver_id}")
            seen.add(driver.driver_id)
        return drivers


class RecommendationItem(BaseModel):
    """Single driver repositioning recommendation."""

    driver_id: str
    from_zone: str
    to_zone: str
    from_zone_id: str | None = None
    to_zone_id: str | None = None
    reason: str
    estimated_distance_km: float = Field(..., ge=0.0)
    priority_score: float


class RemainingShortage(BaseModel):
    """Shortage remaining after driver allocation, with the reason it stays unfilled."""

    zone_id: str
    zone_name: str
    missing_drivers: int = Field(..., gt=0)
    reason: str | None = None


class ZoneRepositionSummary(BaseModel):
    """Per-zone supply before and after the planned moves."""

    zone_id: str
    zone_name: str
    latitude: float
    longitude: float
    predicted_demand: float
    required_drivers: int
    available_before: int
    drivers_in: int
    drivers_out: int
    available_after: int
    gap_before: int
    gap_after: int
    status_before: ZoneStatus
    status_after: ZoneStatus
    unwilling_spare: int
    unfilled_reason: str | None = None


class RepositionResponse(BaseModel):
    """Response payload for POST /reposition."""

    total_recommendations: int = Field(..., ge=0)
    recommendations: list[RecommendationItem]
    remaining_shortages: list[RemainingShortage]
    unfulfilled_driver_requirements: int = Field(..., ge=0)
    zones: list[ZoneRepositionSummary] = Field(default_factory=list)


class ZoneDashboardSummary(BaseModel):
    """Per-zone supply-demand summary included in GET /dashboard."""

    zone_id: str
    zone_name: str
    available_drivers: int = Field(..., ge=0)
    required_drivers: int = Field(..., ge=0)
    predicted_demand: float = Field(..., ge=0.0)
    max_capacity: int = Field(..., ge=0)
    net_balance: int
    status: ZoneStatus


class DashboardResponse(BaseModel):
    """Aggregated operational overview returned by GET /dashboard."""

    total_zones: int = Field(..., ge=0)
    total_drivers: int = Field(..., ge=0)
    available_drivers: int = Field(..., ge=0)
    busy_drivers: int = Field(..., ge=0)
    offline_drivers: int = Field(..., ge=0)
    repositioning_drivers: int = Field(..., ge=0)
    shortage_zone_count: int = Field(..., ge=0)
    surplus_zone_count: int = Field(..., ge=0)
    balanced_zone_count: int = Field(..., ge=0)
    upcoming_event_count: int = Field(..., ge=0)
    total_predicted_demand: float = Field(..., ge=0.0)
    total_recommendations: int = Field(..., ge=0)
    model: str = "HistGradientBoostingRegressor"
    zone_summaries: list[ZoneDashboardSummary]


class DriverFrontendRecord(BaseModel):
    """Driver record returned by GET /drivers matching both backend & frontend contracts."""

    id: str
    driver_id: str
    zone: str
    current_zone: str
    lat: float
    lng: float
    status: Literal["available", "on trip", "offline", "repositioning"]
    willing_to_reposition: bool


class LoginRequest(BaseModel):
    """Sign-in payload from Driver app or Control Centre."""

    driverId: str | None = None
    loginName: str | None = None
    pin: str | None = None
    password: str | None = None
    role: Literal["driver", "operator"] | None = None


class SignupRequest(BaseModel):
    """Sign-up payload from Driver app or Control Centre."""

    loginName: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=128)
    role: Literal["driver", "operator"] = "driver"


class LoginResponse(BaseModel):
    """Sign-in / sign-up response expected by the frontend."""

    driverId: str | None = None
    controllerId: str | None = None
    loginName: str | None = None
    role: str = "driver"


class ForgotPasswordVerifyRequest(BaseModel):
    """Step 1: Verify a login identity before allowing password reset."""

    loginName: str = Field(..., min_length=1, max_length=100)
    driverId: str | None = Field(default=None, max_length=32)
    role: Literal["driver", "operator"] = "driver"


class ForgotPasswordResetRequest(BaseModel):
    """Step 2: Reset password after verifying the account identity."""

    loginName: str = Field(..., min_length=1, max_length=100)
    driverId: str | None = Field(default=None, max_length=32)
    newPassword: str = Field(..., min_length=1, max_length=128)
    role: Literal["driver", "operator"] = "driver"


class DriverOfferResponsePayload(BaseModel):
    """Driver offer response payload from POST /responses/{driver_id}."""

    status: Literal["accepted", "declined", "completed", "pending"]
    to: str | None = None


class DriverStatusUpdatePayload(BaseModel):
    """Payload for PATCH /drivers/{driver_id}/status."""

    status: str | None = None
    willing_to_reposition: bool | None = None
    current_zone: str | None = None


# ---------------------------------------------------------------------------
# PostgreSQL + PostGIS ORM-aligned Pydantic schemas (no data inserted here)
# ---------------------------------------------------------------------------


class ZoneDBBase(BaseModel):
    """Shared fields for persisted Zone records."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=150)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class ZoneDBRead(ZoneDBBase):
    """Serialized database Zone row with PostGIS point coordinates."""

    model_config = ConfigDict(from_attributes=True)

    created_at: datetime


class ZoneDistanceResult(BaseModel):
    """Result row returned by PostGIS spatial proximity queries."""

    zone_id: str
    zone_name: str
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    distance_km: float = Field(..., ge=0.0)


class EventDBBase(BaseModel):
    """Shared fields for persisted Event records."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=200)
    category: str = Field(..., min_length=1, max_length=50)
    venue: str = Field(..., min_length=1, max_length=200)
    zone_id: str | None = Field(default=None, min_length=1, max_length=32)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    event_datetime: datetime
    end_datetime: datetime | None = None
    estimated_attendance: int | None = Field(default=None, ge=0)
    attendance_source: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    data_status: str | None = Field(default=None, max_length=50)


class EventDBRead(EventDBBase):
    """Serialized database Event row."""

    model_config = ConfigDict(from_attributes=True)

    created_at: datetime


class HistoricalDemandBase(BaseModel):
    """Shared fields for historical ride demand records."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    zone_id: str = Field(..., min_length=1, max_length=32)
    ride_demand: float = Field(..., ge=0.0)
    data_status: str | None = Field(default=None, max_length=50)


class HistoricalDemandRead(HistoricalDemandBase):
    """Serialized historical demand row."""

    model_config = ConfigDict(from_attributes=True)

    id: int


class PredictionDBBase(BaseModel):
    """Shared fields for persisted Prediction records."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    zone_id: str = Field(..., min_length=1, max_length=32)
    predicted_demand: float = Field(..., ge=0.0)
    event_influence: bool = False


class PredictionDBRead(PredictionDBBase):
    """Serialized database Prediction row."""

    model_config = ConfigDict(from_attributes=True)

    id: int


class DriverDBBase(BaseModel):
    """Shared fields for persisted Driver records."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=32)
    current_zone_id: str = Field(..., min_length=1, max_length=32)
    status: DriverStatus
    willing_to_reposition: bool = False


class DriverDBRead(DriverDBBase):
    """Serialized database Driver row."""

    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime


class RepositionRecommendationDBBase(BaseModel):
    """Shared fields for persisted RepositionRecommendation records."""

    model_config = ConfigDict(extra="forbid")

    driver_id: str = Field(..., min_length=1, max_length=32)
    source_zone_id: str = Field(..., min_length=1, max_length=32)
    destination_zone_id: str = Field(..., min_length=1, max_length=32)
    estimated_distance_km: float = Field(..., ge=0.0)
    priority_score: float
    reason: str = Field(..., min_length=1)


class RepositionRecommendationDBRead(RepositionRecommendationDBBase):
    """Serialized database RepositionRecommendation row."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime

