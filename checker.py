#!/usr/bin/env python3
"""Ridgeline weather quality checker; Python 3.10+, standard library only.

Run: python checker.py PATH_TO_EXTRACTED_PACK
Inputs are read-only. Output is flags.csv in the current working directory.
All times are naive datetime objects representing UTC, never local civil time.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics as stats
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

CHANNELS = ("temp_c", "rh_pct", "pressure_hpa", "wind_kmh",
            "wind_dir_deg", "rain_mm", "ghi_wm2")
HEADER = ("station_id", "channel", "start_utc", "end_utc", "issue", "action", "note")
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
    for s in stations.values():
        seen = set()
        duplicates = []
        for r in s.rows:
            key = (r.raw_time, *(r.values[c] for c in CHANNELS))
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
        for a, b in zip(rows, rows[1:]):
            if b.time - a.time > timedelta(minutes=s.interval):
                start, end = a.time + timedelta(minutes=s.interval), b.time - timedelta(minutes=s.interval)
                flags.append(Flag(s.sid, "all", start, end, "missing records", "exclude",
                                  f"No rows for {int((end-start).total_seconds()/60/s.interval)+1} expected intervals; do not fill or count missing rain as zero."))
        for c, (lo, hi) in BOUNDS.items():
            for block in groups(rows, lambda r: not math.isfinite(r.values[c]) or not lo <= r.values[c] <= hi, s.interval):
                flags.append(flag(s, c, block, "invalid reading", "exclude",
                                  f"{len(block)} readings are missing/nonfinite or outside the broad {lo:g} to {hi:g} range; retain other channels."))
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
                                  "consecutive checksum-valid active RMC fixes and the source-order clock jump agree, and flag bounds are corrected UTC."))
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


def solar_checks(stations):
    flags = []
    for s in stations.values():
        rows = sorted((r for r in s.rows if not r.duplicate), key=lambda r: r.time)
        for block in groups(rows, lambda r: r.values["ghi_wm2"] > 50 and
                            solar_elevation(r.time-timedelta(minutes=s.interval/2), s.lat, s.lon) < -6,
                            s.interval):
            if len(block)*s.interval >= 60:
                flags.append(flag(s, "ghi_wm2", block, "sunlight during darkness", "exclude",
                                  "Irradiance exceeds 50 W/m2 for at least an hour with modeled sun below -6 degrees; check clock and radiation sensor before use."))
    return flags


def check(folder, mode="gps"):
    stations = load_pack(Path(folder))
    flags = []
    if mode != "baseline":
        gps_flags, _ = gps_checks(stations, Path(folder))
        flags.extend(gps_flags)
    flags.extend(baseline(stations))
    if mode != "baseline":
        flags.extend(solar_checks(stations))
    return stations, sorted(flags, key=lambda f: (f.station_id, f.start_utc, f.channel, f.issue))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path, help="extracted folder containing stations.csv, data/, gps/")
    parser.add_argument("--mode", choices=("baseline", "gps"), default="gps")
    args = parser.parse_args()
    try:
        stations, flags = check(args.pack, args.mode)
        with Path("flags.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=HEADER)
            writer.writeheader()
            writer.writerows(row.as_dict() for row in flags)
        print(f"Read {len(stations)} stations; wrote {len(flags)} flags to {Path.cwd() / 'flags.csv'}", file=sys.stderr)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Input error: {error}\n")


if __name__ == "__main__":
    main()
