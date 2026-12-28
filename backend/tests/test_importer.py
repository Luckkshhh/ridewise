"""Tests for the CSV-to-PostgreSQL/PostGIS importer and CSV-backed DataService."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from models.db_models import Event, HistoricalDemand, Zone
from models.schemas import ZoneDistanceResult
from services.data_importer import (
    ASIA_KOLKATA,
    import_drivers_csv,
    import_events_csv,
    import_historical_demand_csv,
    import_predictions_csv,
    import_zones_csv,
    parse_attendance,
    parse_kolkata_datetime,
    parse_kolkata_timestamp,
    parse_optional_coordinate,
)
from services.data_service import DataService


class TestCSVParsingHelpers:
    def test_parse_attendance_preserves_unknown_as_none(self) -> None:
        assert parse_attendance("unknown") is None
        assert parse_attendance(" UNKNOWN ") is None
        assert parse_attendance("") is None
        assert parse_attendance(None) is None
        assert parse_attendance("35000") == 35000
        with pytest.raises(ValueError, match="non-negative"):
            parse_attendance("-5")

    def test_parse_kolkata_datetime_and_timestamp(self) -> None:
        dt = parse_kolkata_datetime("2026-03-28", "19:30")
        assert dt.tzinfo == ASIA_KOLKATA
        assert dt.hour == 19 and dt.minute == 30

        ts = parse_kolkata_timestamp("2026-11-23 00:15:00")
        assert ts.tzinfo == ASIA_KOLKATA
        assert ts.minute == 15

    def test_parse_optional_coordinate_validates_bounds(self) -> None:
        assert parse_optional_coordinate("", name="latitude", minimum=-90.0, maximum=90.0) is None
        assert parse_optional_coordinate("12.974", name="latitude", minimum=-90.0, maximum=90.0) == 12.974
        with pytest.raises(ValueError, match="latitude"):
            parse_optional_coordinate("95.0", name="latitude", minimum=-90.0, maximum=90.0)


class TestCSVImporterWithMockSession:
    def test_import_zones_csv_idempotent_and_reports_invalid_rows(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "zones.csv"
        csv_file.write_text(
            "zone_id,zone_name,latitude,longitude\n"
            "Z01,MG Road,12.9740,77.6135\n"
            "Z01,MG Road,12.9740,77.6135\n"
            "Z99,Bad Lat,999.0,77.6000\n",
            encoding="utf-8",
        )

        mock_db = MagicMock()
        mock_db.scalars.return_value.all.return_value = []

        summary = import_zones_csv(mock_db, csv_path=csv_file)
        assert summary.total_found == 3
        assert summary.inserted == 1
        assert summary.skipped_duplicates == 1
        assert summary.invalid == 1
        assert summary.invalid_rows[0].row_number == 4
        mock_db.commit.assert_called_once()

        # Second run with existing identical zone -> skipped as duplicate
        existing_zone = Zone(id="Z01", name="MG Road", latitude=12.9740, longitude=77.6135, location="POINT(77.6135 12.9740)")
        mock_db.reset_mock()
        mock_db.scalars.return_value.all.return_value = [existing_zone]
        summary2 = import_zones_csv(mock_db, csv_path=csv_file)
        assert summary2.inserted == 0
        assert summary2.skipped_duplicates == 2
        assert summary2.invalid == 1

    def test_import_events_csv_handles_unknown_attendance_and_nearest_zone(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "events.csv"
        csv_file.write_text(
            "event_id,event_name,event_type,venue,latitude,longitude,event_date,start_time,end_time,estimated_attendance,attendance_source,source_url,data_status\n"
            "E003,Tech Summit,conference,BIEC,13.0559,77.4754,2026-11-17,09:30,18:00,unknown,not published,https://www.biec.in/,verified\n",
            encoding="utf-8",
        )

        mock_db = MagicMock()
        mock_db.scalars.return_value.all.return_value = []

        with patch(
            "services.data_importer.find_nearest_zones",
            return_value=[
                ZoneDistanceResult(
                    zone_id="Z18",
                    zone_name="BIEC",
                    latitude=13.0559,
                    longitude=77.4754,
                    distance_km=0.0,
                )
            ],
        ):
            summary = import_events_csv(mock_db, csv_path=csv_file)

        assert summary.inserted == 1
        added_event: Event = mock_db.add.call_args[0][0]
        assert added_event.estimated_attendance is None
        assert added_event.zone_id == "Z18"
        assert added_event.source_url == "https://www.biec.in/"
        mock_db.commit.assert_called_once()

    def test_import_historical_demand_validates_fk_and_duplicates(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "historical_demand.csv"
        csv_file.write_text(
            "timestamp,zone_id,pickup_count,data_status\n"
            "2026-11-23 00:00:00,Z01,8,simulated\n"
            "2026-11-23 00:00:00,Z01,8,simulated\n"
            "2026-11-23 00:00:00,Z99,5,simulated\n",
            encoding="utf-8",
        )

        mock_db = MagicMock()
        mock_db.scalars.return_value.all.return_value = ["Z01"]
        mock_db.execute.return_value.all.return_value = []

        summary = import_historical_demand_csv(mock_db, csv_path=csv_file, batch_size=10)
        assert summary.total_found == 3
        assert summary.inserted == 1
        assert summary.skipped_duplicates == 1
        assert summary.invalid == 1
        assert "FK violation" in summary.invalid_rows[0].reason
        mock_db.commit.assert_called_once()

    def test_importer_rolls_back_on_database_error(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "zones.csv"
        csv_file.write_text(
            "zone_id,zone_name,latitude,longitude\n"
            "Z01,MG Road,12.9740,77.6135\n",
            encoding="utf-8",
        )

        mock_db = MagicMock()
        mock_db.scalars.return_value.all.return_value = []
        mock_db.commit.side_effect = SQLAlchemyError("connection lost")

        with pytest.raises(SQLAlchemyError):
            import_zones_csv(mock_db, csv_path=csv_file)
        mock_db.rollback.assert_called_once()

    def test_import_drivers_and_predictions_csv_idempotent(self, tmp_path: Path) -> None:
        drivers_csv = tmp_path / "drivers.csv"
        drivers_csv.write_text(
            "driver_id,current_zone,status,willing_to_reposition\n"
            "KA-D001,Z01,Available,true\n"
            "KA-D002,Z99,Available,true\n",
            encoding="utf-8",
        )
        preds_csv = tmp_path / "predictions.csv"
        preds_csv.write_text(
            "zone_id,predicted_demand,timestamp,event_influence,event_influence_factor,related_event_id\n"
            "Z01,29.4,2026-12-27T18:15:00+05:30,true,0.92,E001\n",
            encoding="utf-8",
        )

        mock_db = MagicMock()
        mock_db.scalars.side_effect = [
            MagicMock(all=lambda: ["Z01"]),
            MagicMock(all=lambda: []),
        ]
        drv_summary = import_drivers_csv(mock_db, csv_path=drivers_csv)
        assert drv_summary.inserted == 1
        assert drv_summary.invalid == 1

        mock_pred_db = MagicMock()
        mock_pred_db.scalars.return_value.all.return_value = ["Z01"]
        mock_pred_db.execute.return_value.all.return_value = []
        pred_summary = import_predictions_csv(mock_pred_db, csv_path=preds_csv)
        assert pred_summary.inserted == 1
        assert pred_summary.invalid == 0


class TestProjectCSVDatasetsWithoutObsoleteJSON:
    def test_obsolete_json_files_removed_and_csvs_present(self) -> None:
        data_dir = BACKEND_DIR / "data"
        assert not (data_dir / "zones.json").exists()
        assert not (data_dir / "events.json").exists()
        assert not (data_dir / "drivers.json").exists()
        assert not (data_dir / "predictions.json").exists()
        assert (data_dir / "zones.csv").exists()
        assert (data_dir / "events.csv").exists()
        assert (data_dir / "historical_demand.csv").exists()
        assert (data_dir / "drivers.csv").exists()
        assert (data_dir / "predictions.csv").exists()

        service = DataService(data_dir=data_dir)
        zones = service.load_zones()
        events = service.load_events(zones=zones)
        drivers = service.load_drivers(valid_zone_ids={z.zone_id for z in zones})
        predictions = service.load_predictions(valid_zone_ids={z.zone_id for z in zones})
        assert len(zones) == 18
        assert len(events) == 24
        assert len(drivers) == 250
        assert all(d.driver_id.startswith("KA-D") for d in drivers)
        assert len(predictions) == 10
        assert any(ev.estimated_attendance is None for ev in events)
