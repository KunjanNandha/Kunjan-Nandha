# Decisions

## 1. The visit

Have the technician come to S04, Foothills Community Garden, in the daylight hours. The temperature at the time of the day has been warming at this station compared to other stations and their own nighttime temperature: the difference at the time of day increased by 4.5 C across the pack. The rain gauge was also recently cleaned out, and a visit can address two issues.

Take a reading on a vented reference thermometer next to the station and take a photo. In the first 10 minutes take that comparison, then in the next 20 minutes inspect the shield airflow, any nearby object that could obstruct painting, and the rain funnel, drainage, level response and tipping response for a given water volume, with a documented gauge area; then in the next 20 minutes, inspect the rain funnel, drainage, level response and tipping response for a measured quantity of water. Set aside the last 10 minutes before/after to configure and for the UTC service time.

S07 is the second choice. The model, output units and logger pulse setting can be checked remotely and its wind scale has been changed following the anemometer replacement. There is not enough evidence to choose a correction factor.

## 2. Your least certain call

The most uncertain call is for withholding S04 temperature when sun is more than 200 W/m2 after March 15th. The increasing differences in day exposure and the maintenance note suggest that there may be an exposure problem. But local weather, changes in nearby surfaces and differences between the comparison stations also may play a role. The maintenance date is a prudent limit and NOT the date of first fault. It is not correct to take 4.5 C from each reading.

There is a historical question that can be answered by a calibrated record of reference temperature from the same site, before and after. Next week's comparison can be used to test the condition at the time of the comparison, but by itself cannot establish the earlier onset.

## 3. Where the AI was wrong

The first GPS parsing attempt was with the string `'%Y-%m-%d %H:%M'`, which meant that no seconds were used. It failed with the following error message: `"unconverted data remains: :01"`. Raw sentences were examined to determine if seconds were included in the logger timestamps – they were. The parser was modified to be `datetime.fromisoformat`, and there were additional checks to determine if the fix is invalid before trying to read the coordinates. The previous unsuccessful attempt is available in the chat log.

## 4. Next year

Implement new record in a manner of increments at 500 stations and cache stations near the site at similar elevations. Build station-specific historical baselines, version the thresholds and record sensor changes, resolved incidents and false alarms. Switch repeated interval alerts to incidents sorted by the impact on their coverage, confidence, and if the problem can be addressed remotely.

Maintain raw data and history of all changes. Automated assisting clock repair and removal of duplicate replays; send up ambiguous cases. Avoid automatic change of station identity, assumptions of calibration factors, and reconstruction of missing rainfall data and/or the approval of questionable measurements for publication. The present checkered system requires further functional validation prior to the use in the absence of an operator.

## 5. Solar-noon estimate

S04 is at 105.146 degrees west. At 15 degrees per hour, the longitude adjustment is 105.146/15 = 7.0097 hours. This combined with 12:00 UTC rounds off to about 19:01 UTC for mean local noon. According to NOAA's approximation for 20 March 2025 the equation of time is approximately -8 minutes.

`noon_UTC = 720 - 4 x (-105.146) - (-8.1) = 1,148.7 minutes`

This is around 19:09 UTC. It serves as an anchor for daytime timing checks, but may cause the timing of the peak of sunlight to vary from the time of solar noon due to clouds.

Based on the longitude that is specified on the installation sheet for the pack, from the [NOAA General Solar Position Calculations](https://gml.noaa.gov/grad/solcalc/solareqns.PDF).
