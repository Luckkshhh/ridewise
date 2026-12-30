# RideWise frontend

## Run (Node.js 18 or newer)
    npm install
    npm run dev
Open http://localhost:5173. Map tiles need an internet connection.

## Connect FastAPI
Copy `.env.example` to `.env`, set `VITE_API_URL=/api`, run the backend on port 8000, restart `npm run dev`.
The Vite proxy avoids CORS during development.

## API contract (share with the backend developer)
Hours are decimal (19.5 = 19:30). scenario is `normal` or `event`.

| Endpoint | Response |
|---|---|
| GET /zones | `[{id,name,lat,lng}]` |
| GET /events | `[{id,name,venue,zone,lat,lng,start,end,attendance}]` |
| GET /drivers | `[{id,zone,lat,lng,status}]`, status: available, on trip, offline |
| GET /dashboard | `{model}` (label shown in the sidebar) |
| GET /predict?hour&scenario&interval | `{demand:{zoneId:requestsPerHour}, trend:[{hour,demand:{zoneId:n}}]}` |
| GET /reposition?hour&scenario | `[{driverId,from,to,km,reason,lat,lng,driversNeeded,travelMin,expectedRides,earnings,cost,stayEarnings,netGain,willingness}]` (willingness 0 to 100, money in rupees) |

## Mock backend (for testing live mode)
    cd backend
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8000
Then copy `.env.example` to `.env`, set `VITE_API_URL=/api`, and restart `npm run dev`. The server returns the exact contract below,
plus `GET /responses` and `POST /responses/{driverId}` (body `{status: accepted|declined|pending, to: zoneId}`) so Accept and Decline are shared
between the driver app and control centre. `/reposition` also returns `sourceAvailable, sourceNeeded, sourceSpare, destShort, sourceAfter`
so the control centre shows the backend's own reasons. Marked parts of `backend/main.py` (demand, money fields) are placeholders for the real model.
The frontend still contains a mock copy of the allocation logic for offline use only.

## Fleet Command Centre
The control centre opens on one operational screen: forecast window and scenario banner, a six-item summary strip, a Bengaluru-only map
(layers: demand heatmap, drivers clustered by zoom, traffic, recommended routes; zone click shows details), a review panel, the recommendations table
(Review, Accept, Reject) and a Normal-vs-RideWise comparison. English and Kannada switch from the top bar (the driver app has all six languages).
Optional additions the backend may send (nothing breaks without them): `traffic` in `/predict` as `{zoneId: 0 to 1}` (congestion index) and `cost` on each move.
Without `traffic` the screen says "Not connected" and the layer is disabled. Routes are straight lines between zone centres, not road routes.
Waiting time is never shown as a result: it is not simulated. Unserved requests and utilisation are estimates from the forecast and driver counts.
Accept and Reject are simulated in mock mode (labelled) and saved through `/responses` in live mode.
`npm run test:ui` drives the real app in jsdom (no browser needed) and clicks through both interfaces.

## Pages
Driver app (`#driver`): Home, Demand map, Suggestions, Alerts, Profile (language, online switch, demo driver menu).
Control centre (`#centre`): Overview, Demand Forecast, Zone Map, Driver Allocation, Simulation, Model Performance (plus Events and Drivers under More).
Movement status: Recommended (from the allocation), Accepted and Completed (from the driver's own taps, stored via `/responses`), Declined.
Allocation rules (`src/logic.js`, mirrored in `backend/main.py`): largest shortage first; only drivers at least 40% likely to accept; score = km minus willingness/10;
a source zone keeps its need plus a 10% reserve; one move per driver; never more drivers than the shortage; 30 km limit. Willingness is a placeholder score.
`/model-performance` returns `{synthetic, model, mae, rmse, n, points:[{hour,actual,predicted}]}`; the mock returns clearly labelled placeholder numbers.
Zone boundaries are hexagons drawn in `src/components/ZoneMap.jsx`; a `polygon` array on a zone from `/zones` replaces them.

## Check any backend against the contract
    python backend/check_api.py http://localhost:8000
Prints OK, WARN or FAIL for every endpoint (field names, zone ids, number types, hours, duplicate drivers, reply round trip, sign-in).
Give it to whoever builds the backend and ask for zero failures before connecting the frontend. It needs only Python.

## Landing page and driver sign-in
`http://localhost:5173/` shows a landing page with links to both interfaces. The driver app starts with a demo sign-in:
a driver ID (for example `KA-D101`) and PIN `1234`; Profile has Log out. This is not real security. In live mode it calls
`POST /login` with `{driverId, pin}` and expects `{driverId}` back (401 if wrong). The real authentication belongs in the backend.

## Two interfaces
Open `http://localhost:5173/#driver` for the driver app (mobile-first, six languages) and `#centre` for the control centre.
Both read the same data. The driver sees the move the control centre's allocation (`/reposition`) gave them; Accept and Decline
show up in the control centre's Allocation page. Languages live in `src/i18n.js` (add a block there to add a language).
The earlier profit pages (`Driver.jsx`, `profit.js`) are still in the code and tested, but not in the navigation.

## Driver features (earlier profit-based view, not in the navigation)
`My drive` compares staying with moving to each zone for the selected driver: distance, travel time, expected rides,
gross, commission, fuel and net, using that driver's profile (vehicle, fuel price, fare, commission, shift, limits).
Zones that already have enough drivers are skipped. The top three by net are shown, and a move is recommended only if it
beats staying by the driver's minimum gain. The maths is in `src/profit.js`; run `npm test` to check it.
The calculation uses `/predict` (trend), `/zones` and `/drivers`, so no extra endpoint is needed. `/drivers` may include an optional
`profile` object (same fields as the Profile page) to replace the simulated one. With `VITE_API_URL` set the app polls every 15 seconds.
The header badge says "Simulated data" or "Live API". Today's earnings and past outcomes are always simulated for now.

## Assumptions
- One driver serves 2 requests per hour (`src/logic.js`).
- A zone is short or surplus when the gap exceeds 2 drivers.
- Distance is straight line x 1.3; zones are approximate circles.
- Approving a move is simulated in the browser only and resets when controls change.
- Data, events and attendance are invented for the prototype.

- Rupee figures use assumed constants in `src/logic.js`: fare, cost per km, speed and a 2 hour earning window.
- Willingness is a simulated score from distance, gain and a per-driver bias. A real version needs driver history.

## Layout
    src/api/        client.js (mock/real switch), mock.js
    src/components/ MapView.jsx, Panels.jsx
    src/logic.js    zone status and greedy repositioning
    src/App.jsx     navigation, controls, state

## Plan ahead and Demo scenario (both off by default; the normal view is unchanged)
Both options sit in the control centre's top bar and work in mock mode and against the live backend (18 zones).
- **Plan ahead (15 or 30 min, 30 when switched on):** the slider becomes the planning time. Drivers move now for the demand window that starts 15 or 30 minutes later. A move is allowed only if its estimated travel time (km / 22 km/h, the existing placeholder speed) is at most that many minutes, and, in live mode, also within the existing 10 km limit (so 15 min allows 5.5 km, 30 min allows 10 km). Assumption: drivers who are available at the planning time stay available until they arrive; drivers on a trip or offline are not counted.
- **No look-ahead data:** the mock forecast is a function of the clock time and the event schedule only. The live backend uses a separate model trained without any lag or rolling feature (`ml/train_nolag.py`, `ml/demand_model_nolag.pkl`). A backend test changes every recorded demand value and checks the forecast does not move. Its held-out MAE is in `ml/model_metrics_nolag.csv` (2.99 per 15 min per zone, against 2.88 for the normal model of the same type).
- **Demo scenario:** a seeded fleet (seed 42, never tuned), as many available drivers as the zones need in total, placed unevenly. In live mode the backend builds it in memory (`services/demo_fleet.py`) and returns it with the plan; in mock mode `src/plan.js` does. It is never written to Supabase or any database, demo and plan-ahead predictions are not saved, and `POST /responses/DEMO-...` is refused. The top bar says so and shows unmet requests with and without repositioning for the same fleet.
- **API:** `GET /reposition/plan`, `GET /reposition` and `GET /predict` accept `ahead_minutes` (0, 15 or 30) and `demo`. `hour` is the start of the demand window. Without them the requests and responses are as before, plus a few extra fields on the plan (`ahead_minutes`, `demo`, `unmet_before`, `unmet_after`, `forecast`).
- **Estimates:** travel time, travel cost and expected earnings on the driver card are labelled as estimates (fare, cost per km and speed are placeholder constants). The card also shows the predicted unmet requests at the destination, now and after the planned moves.