# RideWise

**Event-Aware Ride Demand Prediction and Smart Driver Repositioning System for Bengaluru**

## Project Overview

RideWise is an academic CSE/ISE mini-project that forecasts ride demand across Bengaluru geographical zones at 15-minute intervals—incorporating upcoming local events (concerts, sports matches, conferences, festivals)—and recommends smart driver repositioning from surplus zones to shortage zones.

## Folder Structure

```text
ridewise/
├── data/
│   ├── raw/          # Raw source datasets (unmodified)
│   ├── processed/    # Cleaned & processed 15-minute demand datasets
│   ├── events/       # Bengaluru event schedules & metadata
│   ├── zones.csv     # Bengaluru geographical zones (consistent zone_id)
│   └── drivers.json  # Simulated driver fleet state
├── ml/               # Demand prediction training & inference scripts
├── simulation/       # Driver simulation & supply-demand analysis
├── backend/          # Repositioning logic & FastAPI service
├── frontend/         # React + Leaflet (OpenStreetMap) dashboard
├── docs/             # Data documentation, assumptions & notes
└── README.md
```

## Module Ownership

- **Member 1:** Data Collection & Event Intelligence (`data/`, `docs/`)
- **Member 2:** Machine Learning & Demand Prediction (`ml/`)
- **Member 3:** Driver Simulation & Supply-Demand Analysis (`simulation/`)
- **Member 4:** Driver Repositioning & FastAPI Backend (`backend/`)
- **Member 5:** React Frontend & Interactive Map (`frontend/`)

## Notes on Data Provenance

All datasets strictly distinguish **verified**, **estimated**, **hypothetical**, and **simulated** records. Simulated driver availability and demand baselines are used where real-time ride-hailing telemetry is unavailable and are documented in `docs/`.
