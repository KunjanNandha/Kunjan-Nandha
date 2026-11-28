#!/usr/bin/env python3
"""Ridgeline weather quality checker; Python 3.10+, standard library only.

Run: python checker.py PATH_TO_EXTRACTED_PACK
Inputs are read-only. Output is flags.csv in the current working directory.
All times are naive datetime objects representing UTC, never local civil time.
"""

from __future__ import annotations

import argparse
import copy
import csv
import math
import json
import statistics as stats
import sys
import random
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

CHANNELS = ("temp_c", "rh_pct", "pressure_hpa", "wind_kmh",
            "wind_dir_deg", "rain_mm", "ghi_wm2")
HEADER = ("station_id", "channel", "start_utc", "end_utc", "issue", "action", "note")
# Sensitivity analysis changes only peer-evidence thresholds, never physical bounds.
THRESHOLD_SCALE = 1.0
# Deliberately broad, including polar/high-elevation weather; not local percentiles.
BOUNDS = {"temp_c": (-90, 60), "rh_pct": (0, 100),
          "pressure_hpa": (300, 1100), "wind_kmh": (0, 400),
          "wind_dir_deg": (0, 360), "rain_mm": (0, 1000),
          "ghi_wm2": (-5, 1800)}


@dataclass
class Record:
    source_row: int  # 1-based data row, excluding header; never lost on sorting.
    raw_time: datetime
    time: datetime
    values: dict[str, float]
    duplicate: bool = False


@dataclass
class Station:
    sid: str
    name: str
    lat: float
    lon: float
    elevation: float
    interval: int
    rows: list[Record]
    notes: list[tuple[datetime, str]] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    installed: datetime = datetime.min


@dataclass(frozen=True)
class Flag:
    station_id: str
    channel: str
    start_utc: datetime
    end_utc: datetime
    issue: str
    action: str
    note: str

    def as_dict(self):
        return {k: (getattr(self, k).strftime("%Y-%m-%d %H:%M")
                    if k.endswith("_utc") else getattr(self, k)) for k in HEADER}


def median(values):
    values = [v for v in values if math.isfinite(v)]
    return stats.median(values) if values else math.nan


def mad(values):
    center = median(values)
    return median([abs(v - center) for v in values])


def load_pack(folder: Path) -> dict[str, Station]:
    """Validate structure, retain source order, and attach notebook evidence."""
    with (folder / "stations.csv").open(encoding="utf-8-sig", newline="") as f:
        metadata = list(csv.DictReader(f))
    stations = {}
    for m in metadata:
        sid = m["station_id"]
        if sid in stations or Path(sid).name != sid or "/" in sid or "\\" in sid:
            raise ValueError(f"Invalid or duplicate station ID: {sid!r}")
        rows = []
        with (folder / "data" / f"{sid}.csv").open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not {"timestamp_utc", *CHANNELS}.issubset(reader.fieldnames or []):
                raise ValueError(f"Missing required data columns in {sid}")
            for i, r in enumerate(reader, 1):
                try:
                    t = datetime.strptime(r["timestamp_utc"], "%Y-%m-%d %H:%M")
                except ValueError as error:
                    raise ValueError(f"{sid} data row {i}: invalid timestamp") from error
                values = {}
                for c in CHANNELS:
                    try:
                        values[c] = float(r[c])
                    except (ValueError, TypeError):
                        values[c] = math.nan
                rows.append(Record(i, t, t, values))
        if not rows:
            raise ValueError(f"No records for {sid}")
        interval = int(m["logger_interval_min"])
        if interval <= 0:
            raise ValueError(f"Nonpositive logging interval for {sid}")
        stations[sid] = Station(sid, m["name"], float(m["lat"]), float(m["lon"]),
                                float(m["elevation_m"]), interval, rows)
        stations[sid].installed = datetime.strptime(m["installed"], "%Y-%m-%d")
    notebook = folder / "maintenance_log.md"
    if notebook.exists():
        for line in notebook.read_text(encoding="utf-8-sig").splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[1] in stations:
                try:
                    date = datetime.strptime(parts[0], "%Y-%m-%d")
                except ValueError:
                    continue
                stations[parts[1]].notes.append((date, parts[2]))
    if not stations:
        raise ValueError("No station metadata")
    return stations


def groups(rows, predicate, interval, bridge=0):
    """Runs of selected records, on validated times; never bridge missing data."""
    selected = [r for r in rows if predicate(r)]
    current = []
    for r in selected:
        if current and r.time - current[-1].time > timedelta(minutes=interval * (bridge + 1)):
            yield current
            current = []
        current.append(r)
    if current:
        yield current


def flag(station, channel, rows, issue, action, note):
    return Flag(station.sid, channel, min(r.time for r in rows), max(r.time for r in rows),
                issue, action, note)


def baseline(stations):
    """No peer/GPS assumptions: numeric validity, continuity, spikes, persistence."""
    flags = []
    pack_start = min(r.time for s in stations.values() for r in s.rows)
    pack_end = max(r.time for s in stations.values() for r in s.rows)
    for s in stations.values():
        seen = set()
        duplicates = []
        for r in s.rows:
            key = (r.raw_time, *(v if math.isfinite(v) else str(v) for v in (r.values[c] for c in CHANNELS)))
            if key in seen:
                r.duplicate = True
                duplicates.append(r)
            else:
                seen.add(key)
        if duplicates:
            for block in groups(sorted(duplicates, key=lambda r: r.time), lambda r: True, s.interval):
                flags.append(flag(s, "all", block, "replayed records", "correct",
                                  f"Drop only the {len(block)} later identical occurrences at data rows "
                                  f"{min(r.source_row for r in block)}-{max(r.source_row for r in block)}; retain the first copy."))
        rows = sorted((r for r in s.rows if not r.duplicate), key=lambda r: (r.time, r.source_row))
        expected_start = max(pack_start, s.installed)
        if rows[0].time-expected_start >= timedelta(minutes=s.interval):
            flags.append(Flag(s.sid,"all",expected_start,rows[0].time-timedelta(minutes=s.interval),
                              "missing records","exclude","Leading records are absent relative to the common pack period and installation date; coverage is unknown, not zero."))
        if pack_end-rows[-1].time >= timedelta(minutes=s.interval):
            flags.append(Flag(s.sid,"all",rows[-1].time+timedelta(minutes=s.interval),pack_end,
                              "missing records","exclude","Trailing records are absent relative to the common pack period; resolve the clock before treating this as an outage."))
        repeated = Counter(r.time for r in rows)
        for block in groups(rows, lambda r: repeated[r.time] > 1, s.interval):
            flags.append(flag(s, "all", block, "conflicting timestamp labels", "exclude",
                              "Different observations share logger timestamp labels; preserve their source order and resolve the clock before using or deduplicating them."))
        for a, b in zip(rows, rows[1:]):
            if b.time - a.time > timedelta(minutes=s.interval):
                start, end = a.time + timedelta(minutes=s.interval), b.time - timedelta(minutes=s.interval)
                flags.append(Flag(s.sid, "all", start, end, "missing records", "exclude",
                                  f"No rows for {int((end-start).total_seconds()/60/s.interval)+1} expected intervals; do not fill or count missing rain as zero."))
        for c, (lo, hi) in BOUNDS.items():
            for block in groups(rows, lambda r: not math.isfinite(r.values[c]) or not lo <= r.values[c] <= hi, s.interval):
                flags.append(flag(s, c, block, "invalid reading", "exclude",
                                  f"{len(block)} readings are missing/nonfinite or outside the broad {lo:g} to {hi:g} range; retain other channels."))
        for block in groups(rows,lambda r: math.isfinite(r.values["rain_mm"]) and r.values["rain_mm"] >= 0
                            and abs(r.values["rain_mm"]/.2-round(r.values["rain_mm"]/.2))>.01,s.interval):
            flags.append(flag(s,"rain_mm",block,"rain resolution mismatch","exclude",
                              "Recorded rain is not a multiple of the documented 0.2 mm bucket increment; verify units/configuration instead of rounding measurements."))
        for c in ("temp_c", "rh_pct", "pressure_hpa", "wind_kmh"):
            start = 0
            for i in range(1, len(rows)+1):
                if (i == len(rows) or rows[i].values[c] != rows[start].values[c]
                        or rows[i].time-rows[i-1].time != timedelta(minutes=s.interval)):
                    block = rows[start:i]
                    v = rows[start].values[c]
                    # Saturation and calm may legitimately persist; corroboration is needed.
                    if (len(block)*s.interval >= 12*60 and math.isfinite(v)
                            and not (c == "rh_pct" and v == 100)
                            and not (c == "wind_kmh" and v == 0)):
                        flags.append(flag(s, c, block, "sensor flatline", "exclude",
                                          f"Exactly {v:g} for {len(block)} consecutive readings over at least 12 hours while a weather sensor should vary."))
                    start = i
        # An isolated reversal is much less ambiguous than a one-sided weather front.
        for i in range(1, len(rows)-1):
            a, b, c = rows[i-1:i+2]
            if b.time-a.time != timedelta(minutes=s.interval) or c.time-b.time != timedelta(minutes=s.interval):
                continue
            va, vb, vc = (r.values["temp_c"] for r in (a, b, c))
            if (all(math.isfinite(v) for v in (va, vb, vc)) and abs(vb-(va+vc)/2)>15
                    and abs(va-vc)<5 and BOUNDS["temp_c"][0] <= vb <= BOUNDS["temp_c"][1]):
                flags.append(flag(s, "temp_c", [b], "isolated temperature spike", "exclude",
                                  f"Temperature {vb:g} C differs by over 15 C from both adjacent readings, which agree within 5 C."))
    return flags


def nmea_position(value, hemisphere):
    number = float(value)
    degrees = int(number // 100)
    minutes = number - 100 * degrees
    if not 0 <= minutes < 60 or hemisphere not in ("N", "S", "E", "W"):
        raise ValueError("Invalid NMEA coordinate")
    return (degrees + minutes / 60) * (-1 if hemisphere in ("S", "W") else 1)


def distance_km(lat1, lon1, lat2, lon2):
    p, q = math.radians(lat1), math.radians(lat2)
    a = math.sin((q-p)/2)**2 + math.cos(p)*math.cos(q)*math.sin(math.radians(lon2-lon1)/2)**2
    return 12742 * math.asin(min(1, math.sqrt(a)))


def read_gps(path):
    """Never use a bad checksum or a void fix to establish position/time.

    RMC carries its own UTC date; GGA lacks a date and cannot resolve day errors.
    GGA quality/satellites/HDOP and MSL altitude are retained for diagnostics.
    """
    fixes, gga, rejected = [], [], Counter()
    if not path.exists():
        return fixes, gga, Counter({"missing_file": 1})
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        try:
            logger, sentence = line.split(",", 1)
            logger = datetime.fromisoformat(logger)
            if not sentence.startswith("$"):
                raise ValueError("Missing sentence start")
            body, checksum = sentence[1:].rsplit("*", 1)
            check = 0
            for ch in body:
                check ^= ord(ch)
            if check != int(checksum, 16):
                rejected["checksum"] += 1
                continue
            parts = body.split(",")
            if parts[0].endswith("RMC"):
                if parts[2] != "A":
                    rejected["void_fix"] += 1
                    continue
                date = datetime.strptime(parts[9] + parts[1][:6], "%d%m%y%H%M%S")
                date += timedelta(seconds=float(parts[1][4:]) - int(parts[1][4:6]))
                lat = nmea_position(parts[3], parts[4])
                lon = nmea_position(parts[5], parts[6])
                if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                    raise ValueError("Coordinate outside Earth")
                fixes.append((logger, date, (date-logger).total_seconds(), lat, lon))
            elif parts[0].endswith("GGA"):
                if int(parts[6]) > 0 and int(parts[7]) >= 4 and float(parts[8]) <= 5:
                    gga.append((logger, float(parts[9])))
                else:
                    rejected["gga_quality"] += 1
            else:
                rejected["unsupported"] += 1
        except (ValueError, IndexError):
            rejected["malformed"] += 1
    return fixes, gga, rejected


def gps_checks(stations, folder):
    flags, diagnostics = [], {}
    for s in stations.values():
        fixes, gga, rejected = read_gps(folder / "gps" / f"{s.sid}.nmea")
        diagnostics[s.sid] = {"valid_rmc": len(fixes), "valid_gga": len(gga),
                              "rejected": dict(rejected)}
        if len(fixes) < 6:
            continue
        # Require sustained offsets; seconds of serial/logging latency are harmless.
        bands = [round(f[2] / 60) for f in fixes]
        changes = []
        current = bands[0]
        if bands[:3] == [current]*3 and abs(current) >= 2:
            changes.append((0, current, None))
        for j in range(1, len(fixes)-2):
            if bands[j] != current and bands[j:j+3] == [bands[j]]*3:
                changes.append((j, bands[j], current))
                current = bands[j]
        corrections = []
        previous = 0
        for fix_index, offset, old_offset in changes:
            if fix_index == 0:
                boundary = 0
            else:
                delta = offset - previous
                before = fixes[fix_index-1][1]
                after = fixes[fix_index][1]
                candidates = [i for i in range(1, len(s.rows))
                              if abs((s.rows[i].raw_time-s.rows[i-1].raw_time).total_seconds()/60
                                     - s.interval + delta) < 0.01
                              and before <= s.rows[i].raw_time+timedelta(minutes=offset) <= after]
                if len(candidates) != 1:
                    flags.append(Flag(s.sid, "all", before, after,
                                      "unresolved clock transition", "exclude",
                                      "GPS offset changes but its exact data-row boundary is ambiguous; do not align or correct this interval automatically."))
                    continue
                boundary = candidates[0]
            corrections.append((boundary, offset))
            previous = offset
        for n, (boundary, offset) in enumerate(corrections):
            end = corrections[n+1][0] if n+1 < len(corrections) else len(s.rows)
            block = s.rows[boundary:end]
            for r in block:
                r.time = r.raw_time + timedelta(minutes=offset)
            if offset:
                flags.append(flag(s, "all", block, "logger clock offset", "correct",
                                  f"Add {offset:+d} minutes to original logger labels at data rows {boundary+1}-{end}; "
                                  "consecutive checksum-valid active RMC fixes establish the offset"
                                  + (" and match the source-order clock jump" if boundary else " across this segment")
                                  + ", and flag bounds are corrected UTC."))
        lat, lon = median([f[3] for f in fixes]), median([f[4] for f in fixes])
        separation = distance_km(s.lat, s.lon, lat, lon)
        diagnostics[s.sid].update(latitude=lat, longitude=lon, separation_km=separation,
                                  median_gga_elevation=median([x[1] for x in gga]))
        if separation > 0.5:
            flags.append(flag(s, "metadata", s.rows, "location disagreement", "exclude",
                              f"Withhold location-based attribution: {len(fixes)} valid active RMC fixes center on "
                              f"({lat:.5f}, {lon:.5f}), {separation:.2f} km from the install sheet; verify station/receiver identity before changing coordinates."))
    return flags, diagnostics


def solar_elevation(t, lat, lon):
    """NOAA fractional-year approximation, unrefracted; interval midpoint input.

    Reference: https://gml.noaa.gov/grad/solcalc/solareqns.PDF
    Used only for broad day/night plausibility, not a radiation calibration.
    """
    days = 366 if t.year % 4 == 0 and (t.year % 100 != 0 or t.year % 400 == 0) else 365
    gamma = 2*math.pi/days*(t.timetuple().tm_yday-1+(t.hour+t.minute/60-12)/24)
    eot = 229.18*(0.000075+0.001868*math.cos(gamma)-0.032077*math.sin(gamma)
                  -0.014615*math.cos(2*gamma)-0.040849*math.sin(2*gamma))
    decl = (0.006918-0.399912*math.cos(gamma)+0.070257*math.sin(gamma)
            -0.006758*math.cos(2*gamma)+0.000907*math.sin(2*gamma)
            -0.002697*math.cos(3*gamma)+0.00148*math.sin(3*gamma))
    minutes = t.hour*60+t.minute+t.second/60+eot+4*lon
    hour_angle = math.radians((minutes % 1440)/4-180)
    phi = math.radians(lat)
    return math.degrees(math.asin(math.sin(phi)*math.sin(decl)
                                 + math.cos(phi)*math.cos(decl)*math.cos(hour_angle)))


def solar_checks(stations, uncertain_positions=()):
    flags = []
    for s in stations.values():
        if s.sid in uncertain_positions:
            continue
        rows = sorted((r for r in s.rows if not r.duplicate), key=lambda r: r.time)
        for block in groups(rows, lambda r: r.values["ghi_wm2"] > 50 and
                            solar_elevation(r.time-timedelta(minutes=s.interval/2), s.lat, s.lon) < -6,
                            s.interval):
            if len(block)*s.interval >= 60:
                flags.append(flag(s, "ghi_wm2", block, "sunlight during darkness", "exclude",
                                  "Irradiance exceeds 50 W/m2 for at least an hour with modeled sun below -6 degrees; check clock and radiation sensor before use."))
    return flags


def usable_maps(stations, flags):
    """Reference data excludes diagnosed values; no imputation or interpolation."""
    maps = {}
    for sid, s in stations.items():
        maps[sid] = {r.time: r for r in s.rows if not r.duplicate}
    bad = defaultdict(list)
    for f in flags:
        if f.action == "exclude" and f.channel in CHANNELS:
            bad[(f.station_id, f.channel)].append((f.start_utc, f.end_utc))

    def value(sid, t, channel):
        r = maps[sid].get(t)
        if r is None or any(a <= t <= b for a, b in bad[(sid, channel)]):
            return math.nan
        v = r.values[channel]
        lo, hi = BOUNDS[channel]
        return v if math.isfinite(v) and lo <= v <= hi else math.nan

    return maps, value


def maintenance_matches(s, words):
    return [(d, text) for d, text in s.notes if any(w in text.lower() for w in words)]


def humidity_episodes(stations, existing):
    """Consolidate near-saturation only when impossibility and persistence agree."""
    extra = []
    for s in stations.values():
        rows = sorted((r for r in s.rows if not r.duplicate), key=lambda r: r.time)
        for block in groups(rows, lambda r: r.values["rh_pct"] >= 97, s.interval):
            invalid = sum(r.values["rh_pct"] > 100 for r in block)
            if len(block)*s.interval >= 24*60 and invalid >= 6:
                extra.append(flag(s, "rh_pct", block, "persistent humidity saturation", "exclude",
                                  f"Humidity stays at or above 97% for {len(block)} readings, including {invalid} impossible values above 100%; "
                                  "quarantine this persistent episode rather than clipping to 100%."))
    return extra


def pressure_steps(stations, existing):
    maps, value = usable_maps(stations, existing)
    found = []
    for sid, s in stations.items():
        rows = sorted(maps[sid].values(), key=lambda r: r.time)
        for a, b in zip(rows, rows[1:]):
            if b.time-a.time != timedelta(minutes=s.interval):
                continue
            change = b.values["pressure_hpa"] - a.values["pressure_hpa"]
            if not math.isfinite(change) or abs(change) < 2.0*THRESHOLD_SCALE:
                continue
            # A synoptic front can be rapid, but affects nearby barometers too.
            innovations = []
            supporting = []
            for other in stations:
                if other == sid:
                    continue
                delta = value(other, b.time, "pressure_hpa") - value(other, a.time, "pressure_hpa")
                if math.isfinite(delta):
                    innovations.append(change-delta)
                    before, after = [], []
                    for r in rows:
                        separation = (r.time-b.time).total_seconds()/3600
                        if -48 <= separation < -1 or 1 <= separation < 48:
                            v = value(other, r.time, "pressure_hpa")
                            if math.isfinite(v):
                                (before if separation < 0 else after).append(r.values["pressure_hpa"]-v)
                    if len(before) >= 72 and len(after) >= 72:
                        displacement = median(after)-median(before)
                        noise = max(0.3, 1.4826*mad(before+ [x-displacement for x in after]))
                        if abs(displacement) > max(3*THRESHOLD_SCALE, 4*noise) and displacement*(change-delta)>0:
                            supporting.append(displacement)
            if (len(innovations) >= 3 and abs(median(innovations)) > 3*THRESHOLD_SCALE
                    and len(supporting) >= 3):
                magnitude = median(supporting)
                found.append(flag(s, "pressure_hpa", [r for r in rows if r.time >= b.time],
                                  "persistent pressure step", "exclude",
                                  f"An isolated {change:+.1f} hPa jump leaves a {magnitude:+.1f} hPa shift against {len(supporting)} peers over paired 48-hour windows; "
                                  "withhold subsequent pressure pending reference calibration, not a guessed offset correction."))
    return found


def wind_changes(stations, existing, use_notes=True):
    maps, value = usable_maps(stations, existing)
    found = []
    for sid, s in stations.items():
        days = defaultdict(list)
        for r in maps[sid].values():
            target = r.values["wind_kmh"]
            peers = [value(other, r.time, "wind_kmh") for other in stations if other != sid
                     and abs(stations[other].elevation-s.elevation) < 700]
            peers = [p for p in peers if math.isfinite(p) and p >= 3]
            if len(peers) >= 3 and target > 0:
                days[r.time.date()].append(math.log(target/median(peers)))
        # Daily medians reduce serial dependence; each station needs its own baseline.
        daily = sorted((datetime.combine(d, datetime.min.time()), median(v))
                       for d, v in days.items() if len(v) >= 36)
        if len(daily) < 14:
            continue
        all_values = [v for _, v in daily]
        original_loss = sum(abs(v-median(all_values)) for v in all_values)
        candidates = []
        for k in range(5, len(daily)-5):
            left, right = all_values[:k], all_values[k:]
            m1, m2 = median(left), median(right)
            loss = sum(abs(v-m1) for v in left)+sum(abs(v-m2) for v in right)
            candidates.append((original_loss-loss, k, m1, m2, loss))
        gain, k, m1, m2, loss = max(candidates)
        change = m2-m1
        split = daily[k][0]
        notes = maintenance_matches(s, ("anemometer", "wind sensor", "wind cup")) if use_notes else []
        nearby = [(d, text) for d, text in notes if abs((d-split).days) <= 2]
        stable = sum(abs(v-m2) < math.log(1.7) for v in all_values[k:])/len(all_values[k:])
        if (abs(change) >= math.log(1.8)*THRESHOLD_SCALE and gain > 0.3*original_loss and stable >= .8
                and (nearby or abs(change) >= math.log(2.5)*THRESHOLD_SCALE)):
            # A day-sized guard covers an unresolved within-day maintenance time.
            start = min([split, *(d for d, _ in nearby)])
            block = [r for r in maps[sid].values() if r.time >= start]
            s.evidence["wind"] = {"relative_factor": math.exp(change), "daily_consistency": stable,
                                  "daily_ratios": [(d.isoformat(), math.exp(v)) for d, v in daily]}
            found.append(flag(s, "wind_kmh", block, "wind scale change", "exclude",
                              f"Daily wind-to-peer ratio changes by a factor {math.exp(change):.2f} with {stable:.0%} post-change daily consistency"
                              + (" near an anemometer note" if nearby else "")
                              + "; onset is resolved only to a day, so withhold this guarded interval until sensor units and pulse factor are verified."))
    return found


def temperature_drift(stations, existing, use_notes=True):
    maps, value = usable_maps(stations, existing)
    found = []
    for sid, s in stations.items():
        days = defaultdict(lambda: defaultdict(list))
        for r in maps[sid].values():
            peers = [value(other, r.time, "temp_c") for other in stations if other != sid
                     and abs(stations[other].elevation-s.elevation) < 700]
            peers = [p for p in peers if math.isfinite(p)]
            if len(peers) < 3:
                continue
            v = r.values["temp_c"]
            if not math.isfinite(v) or not -90 <= v <= 60:
                continue
            irradiance = r.values["ghi_wm2"]
            if irradiance > 500:
                days[r.time.date()]["sun"].append(v-median(peers))
            elif irradiance <= 5:
                days[r.time.date()]["dark"].append(v-median(peers))
        daily = sorted((datetime.combine(d, datetime.min.time()), median(v["sun"])-median(v["dark"]))
                       for d, v in days.items() if len(v["sun"]) >= 6 and len(v["dark"]) >= 18)
        if len(daily) < 21:
            continue
        early, late = median([v for _, v in daily[:7]]), median([v for _, v in daily[-7:]])
        slopes = [(b-a)/((tb-ta).total_seconds()/86400) for i, (ta, a) in enumerate(daily)
                  for tb, b in daily[i+1:] if (tb-ta).days >= 7]
        slope = median(slopes)
        notes = maintenance_matches(s, ("paint", "shield", "radiation")) if use_notes else []
        notes = [(d, text) for d, text in notes if daily[5][0] <= d <= daily[-7][0]]
        if late-early >= 2.5*THRESHOLD_SCALE and slope >= .05*THRESHOLD_SCALE and notes:
            start = min(d for d, _ in notes)
            s.evidence["temperature"] = {"early_residual": early, "late_residual": late,
                                         "change_c": late-early, "slope_c_per_day": slope,
                                         "daily_sun_dark_residuals": [(d.isoformat(), v) for d, v in daily]}
            rows = sorted((r for r in maps[sid].values() if r.time >= start), key=lambda r: r.time)
            for block in groups(rows, lambda r: r.values["ghi_wm2"] > 200, s.interval):
                found.append(flag(s, "temp_c", block, "suspected solar heating bias", "exclude",
                                  f"Day-minus-night temperature residual rises {late-early:.1f} C from first to last seven eligible days after shield-related work; "
                                  "conservatively withhold these >200 W/m2 intervals pending a ventilated reference comparison, because local weather remains an alternative."))
    return found


def rain_blockages(stations, existing, use_notes=True):
    maps, value = usable_maps(stations, existing)
    found = []
    for sid, s in stations.items():
        rows = sorted(maps[sid].values(), key=lambda r: r.time)
        i = 0
        while i < len(rows):
            if not math.isfinite(rows[i].values["rain_mm"]) or rows[i].values["rain_mm"] < 5:
                i += 1
                continue
            start = i
            while i+1 < len(rows) and rows[i+1].values["rain_mm"] >= 5 and rows[i+1].time-rows[i].time == timedelta(minutes=s.interval):
                i += 1
            release = rows[start:i+1]
            j = start-1
            while j >= 0 and rows[j].values["rain_mm"] == 0 and rows[j+1].time-rows[j].time == timedelta(minutes=s.interval):
                j -= 1
            dry = rows[j+1:start]
            note = [(d, text) for d, text in maintenance_matches(s, ("funnel", "gauge", "block", "leaves", "nest"))
                    if abs((d.date()-release[0].time.date()).days) <= 1] if use_notes else []
            corroborated = 0
            if dry:
                for other in stations:
                    if other == sid:
                        continue
                    total = sum(v for r in dry if math.isfinite(v := value(other, r.time, "rain_mm")))
                    if total >= 5:
                        corroborated += 1
            bright_dry_air = median([r.values["ghi_wm2"] for r in release]) > 400 and median([r.values["rh_pct"] for r in release]) < 60
            if len(dry)*s.interval >= 72*60 and corroborated >= 3 and bright_dry_air and note:
                found.append(flag(s, "rain_mm", dry, "suspected blocked rain gauge", "exclude",
                                  f"Zero rain persists for {len(dry)} intervals while {corroborated} peers each record at least 5 mm before a logged gauge clearing and release; "
                                  "quarantine the preceding zero run conservatively because the blockage onset is unknown."))
                total = sum(r.values["rain_mm"] for r in release)
                found.append(flag(s, "rain_mm", release, "rain released during clearing", "exclude",
                                  f"A {total:.1f} mm burst in {len(release)*s.interval} minutes follows the zero run at logged gauge cleaning, with bright sunlight and low humidity; "
                                  "do not redistribute it or treat it as fresh rainfall."))
            i += 1
    return found


def coherent_pressure_extreme(stations):
    """Record one material keep decision, selected by values rather than station ID."""
    eligible = {sid: [r for r in s.rows if math.isfinite(r.values["pressure_hpa"])]
                for sid, s in stations.items()}
    eligible = {sid: rows for sid, rows in eligible.items() if rows}
    if not eligible:
        return []
    sid = min(eligible, key=lambda k: min(r.values["pressure_hpa"] for r in eligible[k]))
    s = stations[sid]
    lowest = min(eligible[sid], key=lambda r: r.values["pressure_hpa"])
    count = 0
    for other, peer_rows in eligible.items():
        if other == sid:
            continue
        minimum = min(peer_rows, key=lambda r: r.values["pressure_hpa"])
        if abs((minimum.time-lowest.time).total_seconds()) <= 6*3600:
            count += 1
    expected = 1013.25*math.exp(-s.elevation/8000)
    center = median([r.values["pressure_hpa"] for r in s.rows])
    if count >= 3 and abs(center-expected) < 50:
        return [flag(s, "pressure_hpa", [lowest], "regional low pressure", "keep",
                     f"The {lowest.values['pressure_hpa']:g} hPa minimum coincides within six hours of {count} peer minima; "
                     f"this is station pressure at {s.elevation:g} m, so its low baseline is physically plausible.")]
    return []


def consolidate(flags):
    """Remove redundant fine-grained flags only when a broader exclusion covers them."""
    out = []
    for f in flags:
        covered = any(g is not f and g.station_id == f.station_id and g.channel == f.channel
                      and g.action == f.action == "exclude" and g.issue != "invalid reading"
                      and g.start_utc <= f.start_utc and g.end_utc >= f.end_utc
                      and f.issue == "invalid reading" for g in flags)
        if not covered:
            out.append(f)
    return list(dict.fromkeys(out))


def analyze(stations, folder, mode="full", ablate=()):
    """Retrospective pack audit, not an online forecast or supervised classifier."""
    flags = []
    if mode != "baseline" and "gps" not in ablate:
        gps_flags, _ = gps_checks(stations, Path(folder))
        flags.extend(gps_flags)
    flags.extend(baseline(stations))
    if mode != "baseline":
        flags.extend(solar_checks(stations, {f.station_id for f in flags if f.issue == "location disagreement"}))
    if mode in ("peer", "full") and "peers" not in ablate:
        flags.extend(humidity_episodes(stations, flags))
        flags.extend(pressure_steps(stations, flags))
        use_notes = "maintenance" not in ablate
        flags.extend(wind_changes(stations, flags, use_notes))
        flags.extend(temperature_drift(stations, flags, use_notes))
        flags.extend(rain_blockages(stations, flags, use_notes))
        flags.extend(coherent_pressure_extreme(stations))
    if "persistence" in ablate:
        flags = [f for f in flags if f.issue not in ("sensor flatline", "persistent humidity saturation")]
    if mode == "full":
        flags = consolidate(flags)
    return sorted(flags, key=lambda f: (f.station_id, f.start_utc, f.channel, f.issue))


def check(folder, mode="full", ablate=()):
    stations = load_pack(Path(folder))
    return stations, analyze(stations, folder, mode, ablate)


def audit_summary(stations, flags, folder):
    """Machine-readable numbers used to cross-check the submitted report."""
    summary = {"raw_sensor_rows": sum(len(s.rows) for s in stations.values()),
               "flag_rows": len(flags), "stations": {}, "gps": Counter()}
    for sid, s in stations.items():
        fixes, gga, rejected = read_gps(Path(folder)/"gps"/f"{sid}.nmea")
        for k, v in rejected.items():
            summary["gps"][k] += v
        summary["gps"]["trusted_rmc"] += len(fixes)
        unique = [r for r in s.rows if not r.duplicate]
        expected = int((max(r.time for r in unique)-min(r.time for r in unique)).total_seconds()/60/s.interval)+1
        excluded = {}
        for channel in CHANNELS:
            intervals = [f for f in flags if f.station_id == sid and f.action == "exclude"
                         and f.channel in (channel, "all")]
            excluded[channel] = sum(any(f.start_utc <= r.time <= f.end_utc for f in intervals) for r in unique)
        summary["stations"][sid] = {
            "raw_rows": len(s.rows), "expected_slots": expected,
            "duplicate_rows": sum(r.duplicate for r in s.rows),
            "missing_slots": expected-len(set(r.time for r in unique)),
            "clock_recovered_rows": sum(r.time != r.raw_time for r in s.rows),
            "excluded_observed_values": excluded, "evidence": s.evidence,
            "actions": dict(Counter(f.action for f in flags if f.station_id == sid))}
    return summary


def synthetic_controls(seed=20261128):
    """Known-clean artificial weather, unrelated to the supplied measurements.

    Six stations, three weeks, two temporal fault-onset blocks. These are software
    stress tests, not estimates of sensitivity on real faults or pristine weather.
    """
    rng = random.Random(seed)
    start = datetime(2024, 9, 1)
    stations = {}
    for j in range(6):
        sid = f"TEST{j+11}"
        elevation = 1450+70*j
        rows = []
        for i in range(21*144):
            t = start+timedelta(minutes=10*i)
            day = i/144
            sun = max(0, math.sin(math.radians(solar_elevation(t-timedelta(minutes=5), 40, -105))))
            weather = math.sin(day*math.pi/4)
            values = {"temp_c": 8+12*sun+2*weather-.006*(elevation-1600)+rng.gauss(0,.15),
                      "rh_pct": 75-45*sun+3*weather+rng.gauss(0,.6),
                      "pressure_hpa": 850-.11*(elevation-1500)+8*weather+rng.gauss(0,.07),
                      "wind_kmh": (8+3*math.sin(day*1.3)+2*sun)*(1+j*.03)+rng.uniform(-.3,.3),
                      "wind_dir_deg": (i*.7+j*5) % 360,
                      "rain_mm": .2 if int(day)%3 == 0 and 6 <= t.hour < 12 else 0,
                      "ghi_wm2": round(900*sun, 1)}
            rows.append(Record(i+1,t,t,values))
        stations[sid] = Station(sid, f"Artificial site {j}", 40, -105, elevation, 10, rows)
    return stations


def make_nmea(body):
    checksum = 0
    for ch in body:
        checksum ^= ord(ch)
    return f"${body}*{checksum:02X}"


def write_control_gps(stations, folder, clock_station=None, clock_start=None):
    gps = folder/"gps"
    gps.mkdir(exist_ok=True)
    for sid, s in stations.items():
        lines = []
        # Ground-truth original timeline is independent of shifted logger labels.
        start = datetime(2024,9,1)
        for hour in range(21*24):
            t = start+timedelta(hours=hour)
            logger = t-timedelta(hours=6) if sid == clock_station and t >= clock_start else t
            sentence = make_nmea(f"GPRMC,{t:%H%M%S}.00,A,4000.0000,N,10500.0000,W,0.0,0.0,{t:%d%m%y},,,A")
            lines.append(f"{logger:%Y-%m-%d %H:%M:%S},{sentence}")
        (gps/f"{sid}.nmea").write_text("\n".join(lines),encoding="ascii")


def validate():
    """Fixed-seed, whole-event/station controls; stdout only, no submission extras.

    Thresholds are fixed. Nothing is fit on these cases. Each fault is injected
    once into a separate copy, never split randomly into train and test rows.
    Predicted episodes group repeated flags by station/channel/issue. A hit needs
    the correct issue family and >=50% coverage of a known event interval.
    """
    base = synthetic_controls()
    ids = list(base)
    modes = [("baseline", "baseline", ()), ("gps", "gps", ()),
             ("peer", "peer", ()), ("full", "full", ()),
             ("no_gps", "full", ("gps",)), ("no_peers", "full", ("peers",)),
             ("no_persistence", "full", ("persistence",)), ("no_maintenance", "full", ("maintenance",))]
    families = {
        "humidity": {"invalid reading", "persistent humidity saturation"},
        "spike": {"invalid reading", "isolated temperature spike"},
        "flatline": {"sensor flatline"}, "missing": {"missing records"},
        "replay": {"replayed records"}, "clock": {"logger clock offset"},
        "location": {"location disagreement"}, "pressure": {"persistent pressure step"},
        "wind": {"wind scale change"}, "heating": {"suspected solar heating bias"},
        "rain_block": {"suspected blocked rain gauge"}, "rain_release": {"rain released during clearing"}}
    results = {name: {"true_events": 0, "detected_events": 0, "matched_episodes": 0,
                      "false_episodes": 0, "clean_control_flags": 0, "boundary_errors_minutes": [], "by_case": {}}
               for name, _, _ in modes}
    start = datetime(2024,9,1)
    # Mild faults and extra clean controls were added after the initial stress run;
    # thresholds were not retuned. Retain the misses instead of reporting only easy cases.
    cases = ["clean", "humidity", "spike", "flatline", "missing", "replay", "clock",
             "location", "pressure", "wind", "heating", "rain", "mild_pressure",
             "mild_wind", "coherent_warmth", "fog_and_calm", "corrupt_gps"]
    with tempfile.TemporaryDirectory(prefix="ridgeline_validation_") as temp:
        folder = Path(temp)
        for case_index, case in enumerate(cases):
            control = copy.deepcopy(base)
            sid = ids[case_index % len(ids)]
            s = control[sid]
            # Distinct blocks, with at least a week of uncontaminated context.
            onset_day = 9 if case_index % 2 else 12
            a = start+timedelta(days=onset_day)
            end = s.rows[-1].time
            truth = []
            if case == "humidity":
                b = a+timedelta(hours=6)-timedelta(minutes=10)
                for r in s.rows:
                    if a <= r.time <= b: r.values["rh_pct"] = 104
                truth = [(sid,"rh_pct",a,b,"humidity")]
            elif case == "spike":
                r = s.rows[onset_day*144+30]; r.values["temp_c"] = 45
                truth = [(sid,"temp_c",r.time,r.time,"spike")]
            elif case == "flatline":
                b = a+timedelta(hours=48)-timedelta(minutes=10)
                for r in s.rows:
                    if a <= r.time <= b: r.values["temp_c"] = 6.5
                truth = [(sid,"temp_c",a,b,"flatline")]
            elif case == "missing":
                b = a+timedelta(hours=30)-timedelta(minutes=10)
                s.rows = [r for r in s.rows if not a <= r.time <= b]
                truth = [(sid,"all",a,b,"missing")]
            elif case == "replay":
                b = a+timedelta(days=1)-timedelta(minutes=10)
                extra = copy.deepcopy([r for r in s.rows if a <= r.time <= b])
                for i, r in enumerate(extra, len(s.rows)+1): r.source_row = i
                s.rows.extend(extra)
                truth = [(sid,"all",a,b,"replay")]
            elif case == "clock":
                a += timedelta(hours=16,minutes=10)
                for r in s.rows:
                    if r.time >= a: r.raw_time -= timedelta(hours=6); r.time = r.raw_time
                truth = [(sid,"all",a,end,"clock")]
            elif case == "location":
                s.lat += .3
                truth = [(sid,"metadata",s.rows[0].time,end,"location")]
            elif case == "pressure":
                for r in s.rows:
                    if r.time >= a: r.values["pressure_hpa"] += 7
                truth = [(sid,"pressure_hpa",a,end,"pressure")]
            elif case == "wind":
                for r in s.rows:
                    if r.time >= a: r.values["wind_kmh"] *= .28
                s.notes.append((a,"Replaced anemometer with a different brand."))
                truth = [(sid,"wind_kmh",a,end,"wind")]
            elif case == "heating":
                a = start+timedelta(days=6)
                for r in s.rows:
                    if r.time >= a: r.values["temp_c"] += ((r.time-a).total_seconds()/86400)*.7*r.values["ghi_wm2"]/900
                s.notes.append((a,"Painted the radiation shield post."))
                truth = [(sid,"temp_c",a,end,"heating")]
            elif case == "rain":
                a, b = start+timedelta(days=6), start+timedelta(days=17,hours=19)
                for r in s.rows:
                    if a <= r.time < b: r.values["rain_mm"] = 0
                    if b <= r.time <= b+timedelta(minutes=20): r.values["rain_mm"] = 11.2
                s.notes.append((b.replace(hour=0),"Rain gauge funnel blocked; cleaned out leaves."))
                truth = [(sid,"rain_mm",a,b-timedelta(minutes=10),"rain_block"),
                         (sid,"rain_mm",b,b+timedelta(minutes=20),"rain_release")]
            elif case == "mild_pressure":
                for r in s.rows:
                    if r.time >= a: r.values["pressure_hpa"] += 1.5
                truth = [(sid,"pressure_hpa",a,end,"pressure")]
            elif case == "mild_wind":
                for r in s.rows:
                    if r.time >= a: r.values["wind_kmh"] *= .8
                s.notes.append((a,"Replaced anemometer with a different brand."))
                truth = [(sid,"wind_kmh",a,end,"wind")]
            elif case == "coherent_warmth":
                for station in control.values():
                    for r in station.rows:
                        if a <= r.time < a+timedelta(hours=12): r.values["temp_c"] += 12
            elif case == "fog_and_calm":
                for station in control.values():
                    for r in station.rows:
                        if a <= r.time < a+timedelta(days=2):
                            r.values["rh_pct"],r.values["wind_kmh"],r.values["ghi_wm2"] = 100,0,0
            write_control_gps(control,folder,sid if case == "clock" else None,a if case == "clock" else None)
            if case == "corrupt_gps":
                path = folder/"gps"/f"{sid}.nmea"
                # Invalid checksum and void status must not poison valid time/position.
                junk = f"{start:%Y-%m-%d %H:%M:%S},$GPRMC,000000.00,A,0000.0000,N,00000.0000,E,0,0,010924,,,A*ZZ"
                void = f"{start:%Y-%m-%d %H:%M:%S},"+make_nmea("GPRMC,000000.00,V,,,,,,,010924,,,N")
                path.write_text(path.read_text()+"\n"+junk+"\n"+void,encoding="ascii")
            for name, mode, ablate in modes:
                trial = copy.deepcopy(control)
                flags = analyze(trial,folder,mode,ablate)
                episodes = defaultdict(list)
                for f in flags:
                    if f.action != "keep": episodes[(f.station_id,f.channel,f.issue)].append(f)
                hits, matching = set(), set()
                for n,(target,channel,ta,tb,family) in enumerate(truth):
                    for key, fs in episodes.items():
                        if key[0] != target or key[1] != channel or key[2] not in families[family]: continue
                        # Union of ten-minute slots, so fragmented daily flags cannot inflate recall.
                        expected = {ta+timedelta(minutes=10*i) for i in range(int((tb-ta).total_seconds()/600)+1)}
                        if family == "heating":
                            expected = {t for t in expected if next((r.values['ghi_wm2'] for r in s.rows if r.time==t),0)>200}
                        covered = {t for t in expected if any(f.start_utc <= t <= f.end_utc for f in fs)}
                        if expected and len(covered)/len(expected) >= .5:
                            hits.add(n); matching.add(key)
                            results[name]["boundary_errors_minutes"].append(
                                (abs((min(f.start_utc for f in fs)-min(expected)).total_seconds())
                                 +abs((max(f.end_utc for f in fs)-max(expected)).total_seconds()))/120)
                result = results[name]
                result["true_events"] += len(truth); result["detected_events"] += len(hits)
                result["matched_episodes"] += len(matching)
                result["false_episodes"] += len(set(episodes)-matching)
                if not truth: result["clean_control_flags"] += sum(len(fs) for fs in episodes.values())
                result["by_case"][case] = {"detected":len(hits),"expected":len(truth),"off_target_episodes":len(set(episodes)-matching)}
                if case == "clock" and name == "full":
                    rr = trial[sid].rows
                    assert len({r.time for r in rr}) == len(rr), "Clock recovery lost timestamp uniqueness"
                    assert all(y.time-x.time==timedelta(minutes=10) for x,y in zip(rr,rr[1:])), "Clock recovery broke cadence"
                    assert all(r.time == datetime(2024,9,1)+timedelta(minutes=(r.source_row-1)*10) for r in rr), "Clock recovery is not exact"
            print(f"Validated synthetic case: {case}",file=sys.stderr,flush=True)
        for result in results.values():
            denominator = result["matched_episodes"]+result["false_episodes"]
            result["episode_precision"] = result["matched_episodes"]/denominator if denominator else None
            result["event_recall"] = result["detected_events"]/result["true_events"]
            result["clean_false_flags_per_station_week"] = result["clean_control_flags"]/(4*6*3)
            result["median_boundary_error_minutes"] = median(result["boundary_errors_minutes"])
    return {"seed":20261128,"stations":6,"weeks":3,"cases":len(cases),
            "scope":"Artificial software stress tests, not real-fault accuracy; thresholds fixed before these cases.",
            "results":results}


def main():
    global THRESHOLD_SCALE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", nargs="?", type=Path, help="extracted folder containing stations.csv, data/, gps/")
    parser.add_argument("--mode", choices=("baseline", "gps", "peer", "full"), default="full")
    parser.add_argument("--ablate", choices=("gps", "peers", "persistence", "maintenance"), action="append", default=[])
    parser.add_argument("--audit", action="store_true", help="also print reproducible report numbers as JSON")
    parser.add_argument("--validate", action="store_true", help="run fixed-seed synthetic tests; JSON to stdout, no flags.csv")
    parser.add_argument("--sensitivity", type=float, choices=(.8,1.0,1.2), default=1.0,
                        help="scale peer-evidence thresholds for sensitivity analysis")
    args = parser.parse_args()
    THRESHOLD_SCALE = args.sensitivity
    try:
        if args.validate:
            print(json.dumps(validate(),indent=2))
            return
        if args.pack is None:
            parser.error("provide an extracted pack folder or --validate")
        stations, flags = check(args.pack, args.mode, args.ablate)
        with Path("flags.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=HEADER)
            writer.writeheader()
            writer.writerows(row.as_dict() for row in flags)
        print(f"Read {len(stations)} stations; wrote {len(flags)} flags to {Path.cwd() / 'flags.csv'}", file=sys.stderr)
        if args.audit:
            print(json.dumps(audit_summary(stations,flags,args.pack),indent=2))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Input error: {error}\n")


if __name__ == "__main__":
    main()
