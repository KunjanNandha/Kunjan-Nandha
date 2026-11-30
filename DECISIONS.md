# Decisions

## 1. The visit

Send the technician to S04, Foothills Community Garden, during bright daylight. Its daytime temperature has become increasingly warm relative to nearby stations and its own nighttime readings: the comparison changed by 4.5 C over the pack. The rain gauge also recently needed clearing, so one visit can investigate two problems.

Start with a ventilated reference thermometer beside the station and photograph the exposure. Use the first 10 minutes for that comparison, the next 20 to inspect shield airflow, nearby surfaces and possible paint obstruction, and the next 20 to check the rain funnel, drainage, level and tipping response with a measured water volume and documented gauge area. Reserve the final 10 minutes for before/after readings, configuration and the UTC service time.

S07 is the second choice. Its wind scale changed after the anemometer replacement, but the model, output units and logger pulse setting can first be checked remotely. There is not enough evidence to choose a correction factor.

## 2. Your least certain call

The least certain call is withholding S04 temperature when sunlight exceeds 200 W/m2 after 15 March. The growing daytime difference and the maintenance note make an exposure problem plausible. However, local weather, changes to nearby surfaces and differences between the comparison stations could also contribute. The maintenance date is a cautious boundary, not proof of when a fault started. Subtracting 4.5 C from every reading would not be justified.

A calibrated reference-temperature record from the same location, spanning before and after the work, would settle the historical question. Next week's comparison can test the present condition but cannot establish the earlier onset by itself.

## 3. Where the AI was wrong

The first GPS parsing attempt used `'%Y-%m-%d %H:%M'`, leaving no room for seconds. It failed with `"unconverted data remains: :01"`. Checking the raw sentences showed that the logger timestamps included seconds. The parser was changed to `datetime.fromisoformat`, with separate checks to reject invalid fixes before reading their coordinates. The original failed attempt is preserved in the chat log.

## 4. Next year

At 500 stations, process new records incrementally and cache nearby stations at comparable elevations. Build station-specific historical baselines, version the thresholds and record sensor changes, resolved incidents and false alarms. Replace repeated interval alerts with incidents ranked by affected coverage, confidence and whether the problem can be fixed remotely.

Keep the raw data and a record of every change. Automate supported clock repairs and removal of identical replays; send ambiguous cases for review. Do not automatically change station identity, guess calibration factors, reconstruct blocked rainfall or approve uncertain measurements for publication. The current checker still needs operational validation before unattended use.

## 5. Solar-noon estimate

S04 is at 105.146 degrees west. At 15 degrees per hour, the longitude adjustment is 105.146/15 = 7.0097 hours. Adding this to 12:00 UTC gives mean local noon at about 19:01 UTC. NOAA's equation-of-time approximation for 20 March 2025 is about -8 minutes:

`noon_UTC = 720 - 4 x (-105.146) - (-8.1) = 1,148.7 minutes`

That is approximately **19:09 UTC**. It provides a reference for daytime timing checks, although clouds can shift the observed sunlight peak away from solar noon.

Source: [NOAA General Solar Position Calculations](https://gml.noaa.gov/grad/solcalc/solareqns.PDF), using the pack's installation-sheet longitude.
