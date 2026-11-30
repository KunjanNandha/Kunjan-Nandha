# DECISIONS - AI-assisted working draft

Prepared by AI at the applicant's request. This is not applicant-authored writing, and item 5 was not worked out independently by hand; those brief requirements remain unmet.

## 1. The visit

Prioritize S04, Foothills Community Garden, during bright daylight. Its daytime-versus-nighttime temperature contrast relative to peers increased by 4.5 C, and its rain gauge recently required clearing. One visit can investigate both.

First 10 minutes: compare temperature with a ventilated reference and photograph the exposure. Minutes 10-30: inspect shield airflow, nearby surfaces and possible paint obstruction; do not assume paint caused the drift. Minutes 30-50: inspect funnel, drainage and level, then perform a measured-water tipping test using the documented gauge area. Final 10 minutes: record before/after readings, configuration and UTC service time.

S07 is runner-up. Its changed wind scale matters, but sensor model, units and logger pulse settings can first be checked remotely. No conversion factor is justified yet.

## 2. Your least certain call

The least certain decision is excluding S04 temperature during >200 W/m2 intervals after 15 March. The increasing sun-linked contrast and a shield-related maintenance note support an exposure problem. Genuine local weather, surface changes and differences between peer stations remain alternatives. The maintenance date is a conservative boundary, not a demonstrated fault onset; 4.5 C is a change in a comparison statistic, not a correction to subtract.

The decisive missing information is a concurrent, calibrated, co-located reference-temperature series spanning before and after the work. Next week's comparison can test the present condition, but cannot establish the historical onset by itself.

## 3. Where the AI was wrong

An early AI-generated GPS parser assumed the format `'%Y-%m-%d %H:%M'`. The run failed with `"unconverted data remains: :01"`: actual GPS logger timestamps include seconds. The exception and raw sentence inspection exposed the incorrect assumption. Parsing changed to `datetime.fromisoformat`; production checks separately reject invalid fixes before using coordinates. This was an actual development failure, not an invented illustration, and appears in the chat export.

## 4. Next year

Use incremental processing, cached geographically/elevationally comparable peers, station-specific historical baselines and versioned thresholds. Record sensor changes, resolved incidents and measured false-alarm rates. Group repeated flags into incidents ranked by affected coverage, confidence and whether a remote repair is possible; drop routine per-interval alert flooding.

Keep raw data and reversible audit trails. Automate proven replay removal and well-supported clock repairs, with ambiguity routed for review. Refuse automatic geographic reassignment, guessed sensor calibration, reconstruction of blocked rainfall, or final publication decisions from uncertain flags. The current checker is a retrospective prototype, not a validated unattended service.

## 5. By hand

**AI-assisted reference calculation, not independent hand work:** S04 longitude is 105.146 degrees west. Earth turns 15 degrees per hour, so mean local noon occurs about 105.146/15 = 7.0097 hours after 12:00 UTC: approximately 19:01 UTC. NOAA's equation-of-time approximation for 20 March 2025 is about -8 minutes. Using noon_UTC = 720 - 4 x longitude - equation_of_time gives 1,148.7 minutes after midnight, approximately **19:09 UTC**. This anchors daytime timing checks; clouds can move the observed irradiance peak away from solar noon.

Source: [NOAA General Solar Position Calculations](https://gml.noaa.gov/grad/solcalc/solareqns.PDF), using the pack's installation-sheet longitude.
