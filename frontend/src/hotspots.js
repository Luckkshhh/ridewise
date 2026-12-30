// Place list only: approximate coordinates, to be verified. It holds NO demand figures.
const RAW = `Infosys Gate, Electronic City|12.8500|77.6600
Neeladri Road, Electronic City|12.8390|77.6520
Electronic City Phase 1|12.8490|77.6650
Electronic City Phase 2|12.8420|77.6770
ITPL Main Gate|12.9855|77.7360
Hope Farm Junction|12.9840|77.7520
Hoodi Circle|12.9920|77.7160
Brookefield|12.9650|77.7180
Whitefield|12.9698|77.7500
100 Feet Road, Indiranagar|12.9700|77.6410
12th Main, Indiranagar|12.9704|77.6380
CMH Road, Indiranagar|12.9784|77.6400
JP Nagar 6th Phase|12.9060|77.5857
JP Nagar 7th Phase|12.8940|77.5820
Sarakki Signal|12.9070|77.5730
Koramangala Sony World Signal|12.9368|77.6270
HSR BDA Complex|12.9120|77.6380
BTM Udupi Garden|12.9166|77.6101
Silk Board Junction|12.9176|77.6233
Bellandur|12.9260|77.6762
Marathahalli Bridge|12.9560|77.7010
Hebbal Flyover|13.0400|77.5920
Manyata Tech Park|13.0475|77.6200
MG Road Metro|12.9756|77.6068
Majestic Bus Station|12.9767|77.5713`
export const HOTSPOTS = RAW.split('\n').map(r => { const [name, lat, lng] = r.split('|'); return { name, lat: +lat, lng: +lng } })
const d2 = (a, b) => Math.hypot((a.lat - b.lat) * 111, (a.lng - b.lng) * 108.5)
export const zoneOf = (p, zones) => zones.reduce((a, z) => (d2(p, z) < d2(p, a) ? z : a))
export const freeNear = (p, drivers) => drivers.filter(d => d.status === 'available' && d2(p, d) <= 2).length
export const spotFor = (zoneId, zones, from) => HOTSPOTS.filter(h => zoneOf(h, zones).id === zoneId).sort((a, b) => d2(a, from) - d2(b, from))[0]
export const navUrl = p => `https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lng}`
const S = {
  en: { search: 'Search a hotspot', zoneOnly: 'No hotspot forecast. Zone figure', req: 'requests in 30 min', free: 'available drivers within 2 km', inbound: 'recommended moves into this zone',
    spot: 'Suggested waiting spot', why: 'Why', whyText: '{z} zone needs {n} more drivers. This spot is the closest listed place to you in that zone; demand is not forecast for the spot itself.',
    nav: 'Navigate', note: 'This only moves you. It does not accept a passenger ride.', cost: 'Travel cost (estimate)', traffic: 'Traffic', na: 'Not available',
    earn: 'Expected earnings (estimate)', unmet: 'Unmet requests, next {m} min (predicted)', unmetNow: '{a} ({b} after the planned moves)' },
  kn: { search: 'ಹಾಟ್‌ಸ್ಪಾಟ್ ಹುಡುಕಿ', zoneOnly: 'ಹಾಟ್‌ಸ್ಪಾಟ್ ಮುನ್ಸೂಚನೆ ಇಲ್ಲ. ವಲಯದ ಅಂಕಿ', req: '30 ನಿಮಿಷದ ವಿನಂತಿಗಳು', free: '2 ಕಿ.ಮೀ ಒಳಗೆ ಲಭ್ಯ ಚಾಲಕರು', inbound: 'ಈ ವಲಯಕ್ಕೆ ಶಿಫಾರಸು ಮಾಡಿದ ಚಲನೆಗಳು',
    spot: 'ಸೂಚಿಸಿದ ಕಾಯುವ ಸ್ಥಳ', why: 'ಏಕೆ', whyText: '{z} ವಲಯಕ್ಕೆ ಇನ್ನೂ {n} ಚಾಲಕರು ಬೇಕು. ಇದು ಆ ವಲಯದಲ್ಲಿ ನಿಮಗೆ ಹತ್ತಿರದ ಪಟ್ಟಿಯಲ್ಲಿರುವ ಸ್ಥಳ; ಈ ಸ್ಥಳಕ್ಕೆ ಪ್ರತ್ಯೇಕ ಬೇಡಿಕೆ ಮುನ್ಸೂಚನೆ ಇಲ್ಲ.',
    nav: 'ದಾರಿ ತೋರಿಸಿ', note: 'ಇದು ನಿಮ್ಮ ಸ್ಥಳ ಬದಲಾವಣೆ ಮಾತ್ರ. ಪ್ರಯಾಣಿಕರ ಸವಾರಿ ಸ್ವೀಕಾರವಲ್ಲ.', cost: 'ಪ್ರಯಾಣ ವೆಚ್ಚ (ಅಂದಾಜು)', traffic: 'ಟ್ರಾಫಿಕ್', na: 'ಲಭ್ಯವಿಲ್ಲ' },
}
export const hs = (lang, k, v = {}) => Object.entries(v).reduce((s, [a, b]) => s.replace(`{${a}}`, b), (S[lang]?.[k] ?? S.en[k]))
