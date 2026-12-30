"""SQLAlchemy 2.0 + GeoAlchemy2 ORM models for RideWise (PostgreSQL + PostGIS).

All geographical point columns use WGS 84 (SRID 4326) with longitude/latitude
ordering: POINT(longitude latitude).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.session import Base

DEFAULT_SRID = 4326


class Zone(Base):
    """Bengaluru operational zone with coordinates and PostGIS point geometry."""

    __tablename__ = "zones"
    __table_args__ = (
        CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_zones_latitude_range"),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0", name="ck_zones_longitude_range"
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, unique=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    location: Mapped[Any] = mapped_column(
        Geometry(geometry_type="POINT", srid=DEFAULT_SRID, spatial_index=True),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    events: Mapped[list[Event]] = relationship(back_populates="zone")
    historical_demands: Mapped[list[HistoricalDemand]] = relationship(back_populates="zone")
    predictions: Mapped[list[Prediction]] = relationship(back_populates="zone")
    drivers: Mapped[list[Driver]] = relationship(back_populates="current_zone")
    outgoing_recommendations: Mapped[list[RepositionRecommendation]] = relationship(
        back_populates="source_zone",
        foreign_keys="RepositionRecommendation.source_zone_id",
    )
    incoming_recommendations: Mapped[list[RepositionRecommendation]] = relationship(
        back_populates="destination_zone",
        foreign_keys="RepositionRecommendation.destination_zone_id",
    )


class Event(Base):
    """Scheduled or ongoing city event linked to a RideWise zone."""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(
            "estimated_attendance IS NULL OR estimated_attendance >= 0",
            name="ck_events_attendance_non_negative",
        ),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90.0 AND latitude <= 90.0)",
            name="ck_events_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180.0 AND longitude <= 180.0)",
            name="ck_events_longitude_range",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    venue: Mapped[str] = mapped_column(String(200), nullable=False)
    zone_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    event_datetime: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    end_datetime: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    estimated_attendance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attendance_source: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    data_status: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    zone: Mapped[Zone | None] = relationship(back_populates="events")


class HistoricalDemand(Base):
    """Observed historical ride demand time-series per zone."""

    __tablename__ = "historical_demand"
    __table_args__ = (
        CheckConstraint("ride_demand >= 0.0", name="ck_historical_demand_non_negative"),
        UniqueConstraint("timestamp", "zone_id", name="uq_historical_demand_timestamp_zone"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    zone_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ride_demand: Mapped[float] = mapped_column(Float, nullable=False)
    data_status: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)

    zone: Mapped[Zone] = relationship(back_populates="historical_demands")


class Prediction(Base):
    """Predicted 15-minute ride demand per zone with event influence flag."""

    __tablename__ = "predictions"
    __table_args__ = (
        CheckConstraint("predicted_demand >= 0.0", name="ck_predictions_demand_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    zone_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    predicted_demand: Mapped[float] = mapped_column(Float, nullable=False)
    event_influence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    zone: Mapped[Zone] = relationship(back_populates="predictions")


class Driver(Base):
    """Driver state record associated with a current Bengaluru zone."""

    __tablename__ = "drivers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Available', 'Busy', 'Offline', 'Repositioning')",
            name="ck_drivers_valid_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    current_zone_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    willing_to_reposition: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    current_zone: Mapped[Zone] = relationship(back_populates="drivers")
    recommendations: Mapped[list[RepositionRecommendation]] = relationship(
        back_populates="driver"
    )
    response: Mapped[DriverResponse | None] = relationship(
        back_populates="driver", uselist=False
    )


class DriverCredential(Base):
    """Persisted driver login credentials."""

    __tablename__ = "driver_credentials"

    driver_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    login_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, unique=True, index=True
    )
    pin_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    last_login_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ControllerCredential(Base):
    """Persisted Control Centre controller credentials."""

    __tablename__ = "controller_credentials"

    controller_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    login_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, unique=True, index=True
    )
    pin_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    last_login_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class DriverResponse(Base):
    """Persisted driver accept/decline/complete status for a repositioning offer."""

    __tablename__ = "driver_responses"
    __table_args__ = (
        CheckConstraint(
            "status IN ('accepted', 'declined', 'completed', 'pending')",
            name="ck_driver_responses_valid_status",
        ),
    )

    driver_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("drivers.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    destination_zone_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    driver: Mapped[Driver] = relationship(back_populates="response")


class RepositionRecommendation(Base):
    """Persisted driver repositioning recommendation generated by RideWise."""

    __tablename__ = "reposition_recommendations"
    __table_args__ = (
        CheckConstraint(
            "estimated_distance_km >= 0.0",
            name="ck_reposition_recommendations_distance_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    driver_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("drivers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_zone_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    destination_zone_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("zones.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    estimated_distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    priority_score: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    driver: Mapped[Driver] = relationship(back_populates="recommendations")
    source_zone: Mapped[Zone] = relationship(
        back_populates="outgoing_recommendations",
        foreign_keys=[source_zone_id],
    )
    destination_zone: Mapped[Zone] = relationship(
        back_populates="incoming_recommendations",
        foreign_keys=[destination_zone_id],
    )
