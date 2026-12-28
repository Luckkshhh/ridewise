# Backend support needed for hotspot-level predictions
The API forecasts six zones. Hotspots in `src/hotspots.js` are places only (approximate coordinates; verify before use).
Proposed additive endpoint, leaving existing contracts unchanged:
`GET /hotspots?hour&scenario` -> `[{id,name,lat,lng,zone,demand,available,traffic}]`
The model needs trip pickups with coordinates and timestamps, aggregated per hotspot. Live driver GPS and a traffic feed are also needed.
