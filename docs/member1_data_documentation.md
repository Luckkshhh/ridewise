# Member 1 – Data Collection, Event Intelligence & Simulation Documentation

**Module Owner:** Member 1 (Data Collection and Event Intelligence)  
**City & Timezone:** Bengaluru, India (`Asia/Kolkata`, UTC+05:30)  
**Forecasting Interval:** 15 minutes  

---

## 1. Deliverables Summary

| Deliverable | Path | Status / Provenance |
|---|---|---|
| Geographical Zones | `data/zones.csv` | 18 Bengaluru zones validated against OpenStreetMap coordinates |
| Event Dataset | `data/events/events.csv` | 24 events (21 `verified` real Bengaluru events + 3 `simulated` scenario events) |
| Historical Demand | `data/processed/historical_demand.csv` | 48,384 rows (28 days × 96 intervals/day × 18 zones), `data_status = simulated` |
| Demand Generator | `data/prepare_demand_data.py` | Reproducible Python script documenting all baseline & event-surge assumptions |

---

## 2. Geographical Zones (`data/zones.csv`)

### Schema
`zone_id,zone_name,latitude,longitude`

All 18 zone IDs (`Z01`–`Z18`) match the project handoff specification and must be kept consistent across Members 2, 3, 4, and 5.

### Coordinate Validation & Refinements (OpenStreetMap)
Pairwise geodesic distances were computed using `geopy.distance.geodesic`:
- **Initial overlap flagged:** The initial prototype coordinates placed `Z01` (MG Road, `12.9756, 77.6066`) only **0.84 km** from `Z16` (M. Chinnaswamy Stadium, `12.9788, 77.5996`).
- **Refinements made:**
  - `Z01` (MG Road) was shifted slightly east along the MG Road / Trinity commercial corridor (`12.9740, 77.6135`), increasing separation from `Z16` to **1.61 km** while remaining on MG Road.
  - `Z15` (Palace Grounds) was updated to `13.0035, 77.5891` (central Palace Grounds / Tripura Vasini area on OpenStreetMap).
  - `Z16` (Chinnaswamy Stadium) was verified at `12.9788, 77.5995` (OpenStreetMap Way `28126916`).
  - `Z17` (Manyata Tech Park) was verified at `13.0448, 77.6221`.
  - `Z18` (BIEC) was verified at `13.0559, 77.4754` (OpenStreetMap Way `41181489`).
  - `Z05` (Electronic City) was centered at `12.8452, 77.6602` (Phase 1/2 core).

### Adjacent Zone Pairs (< 3.5 km) — Spatial Spillover Note
Nearby central and suburban pairs should **not** be treated as strictly isolated regions:
- `Z01` (MG Road) ↔ `Z16` (Chinnaswamy Stadium): **1.61 km**
- `Z11` (Majestic) ↔ `Z12` (Rajajinagar): **2.62 km**
- `Z09` (Hebbal) ↔ `Z17` (Manyata Tech Park): **2.90 km**
- `Z15` (Palace Grounds) ↔ `Z16` (Chinnaswamy Stadium): **2.96 km**
- `Z01` (MG Road) ↔ `Z03` (Indiranagar): **3.00 km**
- `Z02` (Koramangala) ↔ `Z07` (HSR Layout): **3.04 km**
- `Z11` (Majestic) ↔ `Z16` (Chinnaswamy Stadium): **3.07 km**

Members 2 and 4 should apply an event influence radius (e.g., **4.0 km**) so nearby zones capture realistic passenger walk-out / spillover demand.

---

## 3. Event Intelligence (`data/events/events.csv`)

### Schema
`event_id,event_name,event_type,venue,latitude,longitude,event_date,start_time,end_time,estimated_attendance,attendance_source,source_url,data_status`

### Data Provenance Rules Applied
1. **Verified real events (`E001`–`E021`, `data_status = verified`):** Sourced from public listings (BCCI, IPL, BIEC calendar, BookMyShow, District, AllEvents Bengaluru, and official event sites).
   - Where official attendance figures were not published, `estimated_attendance` is explicitly recorded as `unknown` (`attendance_source = not published`) rather than invented.
   - For major international/IPL cricket matches at M. Chinnaswamy Stadium (`E001`, `E002`, `E008`), `35000` is listed strictly as a venue seating capacity estimate (`32,000–40,000` per KSCA/IPL specifications).
2. **Simulated scenario events (`E022`–`E024`, `data_status = simulated`):** Explicitly labeled for controlled normal-day vs. event-day evaluation across Manyata Tech Park (`2026-12-14`), M. Chinnaswamy Stadium (`2026-12-20`), and Palace Grounds (`2026-12-20`).
3. **Timezone:** All `event_date`, `start_time`, and `end_time` values are in `Asia/Kolkata`.

---

## 4. Historical Demand Data Investigation & Simulation (`data/processed/historical_demand.csv`)

### Real-World Dataset Investigation
Before simulating demand, public Bengaluru mobility sources were checked:
- **Namma Yatri Open Data (`https://www.nammayatri.in/open`)** & community Kaggle/GitHub exports: Provide aggregate or daily/cumulative ward-level trip counts and conversion metrics, **not** a continuous multi-week, 15-minute zone-level pickup time series aligned with December 2026 events across RideWise's 18 zones.
- **NYC Yellow Taxi Trip Records:** Explicitly excluded because it reflects New York City, not Bengaluru.

Therefore, a documented simulated baseline (`data_status = simulated`) was generated using `data/prepare_demand_data.py` (`RANDOM_SEED = 42`) covering **28 days (`2026-11-23 00:00:00` to `2026-12-20 23:45:00`)** at 15-minute intervals (`48,384` rows).

### Simulation Methodology & Explicit Assumptions
1. **Zone Archetypes:**
   - *IT Corridors* (`Z04`, `Z05`, `Z06`, `Z14`, `Z17`): Strong weekday morning (`~09:15`) and evening (`~18:45`) commute peaks; ~35–45% lower weekend baseline.
   - *CBD / Nightlife* (`Z01`, `Z02`, `Z03`): Sustained daytime demand plus elevated Friday/Saturday late-evening and nightlife activity.
   - *Transit Hubs* (`Z11` Majestic, `Z09` Hebbal): Early-morning and evening arrival/departure waves across all days.
   - *Residential / Mixed* (`Z07`, `Z08`, `Z10`, `Z12`, `Z13`): Morning outflow and evening return patterns.
   - *Venue Zones* (`Z15` Palace Grounds, `Z16` Chinnaswamy, `Z18` BIEC): Lower baseline on non-event days so event spikes stand out clearly.
2. **Stochasticity & Temporal Continuity (Non-Deterministic):**
   - Daily citywide demand variation (`Normal(1.0, 0.08)` clipped to `[0.75, 1.30]`).
   - Zone-level AR(1) autocorrelated noise (`phi = 0.55`) so consecutive 15-minute intervals (`lag_1`, `lag_4`) carry realistic momentum.
   - Final `pickup_count` drawn from a **Poisson distribution** (`rng.poisson(expected_lambda)`).
3. **Continuous Event-Demand Modeling:**
   - **Spatial decay:** Events within `4.0 km` of a zone contribute `exp(-distance_km / 1.8)` weight (capturing nearby-zone spillover, e.g., MG Road during Chinnaswamy matches).
   - **Pre-event & post-event curve:** Arrival surge builds ~90 min before `start_time` (peaking ~35 min before start); mid-event activity stays modest (`0.25x`); post-event dispersal surge peaks ~20 min after `end_time`.
   - **No hardcoding:** Event surges scale logarithmically with attendance (using category defaults when real attendance is `unknown`) multiplied by random event-level turnout jitter (`Uniform(0.82, 1.22)`).
4. **Important Caveat:** Simulated `pickup_count` values represent synthetic modeling inputs for academic prototyping, **not** empirical Bengaluru ride-hailing statistics. Also note that completed pickups in real systems are lower than total passenger ride requests during severe shortages.

---

## 5. Handoff Notes for Members 2, 3, 4, and 5

- **Member 2 (`ml/`):** Load `data/zones.csv`, `data/events/events.csv`, and `data/processed/historical_demand.csv`. Use chronological train/test splits (for example, train on `2026-11-23` through `2026-12-15`, test on `2026-12-16` through `2026-12-20`, which includes both normal intervals and verified/simulated events). Handle `estimated_attendance == "unknown"` cleanly (e.g., impute by `event_type` median or add an indicator feature).
- **Member 3 (`simulation/`):** Use `data/zones.csv` (`Z01`–`Z18`) for simulated driver placement (`data/drivers.json`).
- **Member 4 (`backend/`):** Use `data/zones.csv` coordinates for Haversine/geodesic repositioning distances and `data/events/events.csv` for event priority.
- **Member 5 (`frontend/`):** Display `data_status` badges clearly so users can distinguish `verified` events from `simulated` scenarios and `simulated` demand data.
