Kunjan
kunjannandha@gmail.com
VIDEO LINK — add your three-minute recording
Run: python checker.py "../ridgeline_pack"

# Ridgeline weather checker

Python 3.10 or later; standard library only. Extract the source archive into `ridgeline_pack` beside this repository, or replace the command's argument with your extracted folder containing `stations.csv`, `data/` and `gps/`. Run from this repository's root. It writes [flags.csv](flags.csv) in the current directory. Inputs are never changed. No downloads or external weather data are needed.

The name and email above come from the local Git configuration; the full applicant name is not confirmed. No recording link has been supplied or invented.

Read [report.html](report.html) in a browser; print on A4 at 100%, without browser headers/footers. The report recommends S04 and identifies channel-specific exceptions, rather than rejecting whole stations.

## Checks and preprocessing

- **Structure and coverage:** read station IDs, dates and cadence from the pack; validate required fields; flag internal gaps and absent edges relative to the common pack period, respecting installation dates. Malformed timestamps or missing required files fail with a clear error. Invalid numeric cells become nonfinite values and are flagged, never filled.
- **Order, time and replay:** retain original row order and labels. Use only checksum-valid, active RMC fixes, including their UTC dates. A sustained GPS offset plus a unique matching source-order clock jump identifies a repair boundary. Correct internally before comparing stations. Mark only later identical records as replay; conflicting nonidentical timestamps remain unresolved. Bounds are inclusive record-end timestamps in validated UTC; correction notes identify the original data rows, excluding the header.
- **Ranges and persistence:** broad physical bounds, isolated reversing temperature spikes, twelve-hour flatlines, and documented 0.2 mm rain resolution. Calm wind, saturated humidity, dry spells and nighttime sunlight zeros are not rejected just for being constant. Persistent near-saturation is quarantined only when it also contains impossible humidity.
- **GPS and sunlight:** reject bad checksums/void fixes as evidence, not the associated weather observations. Flag persistent location disagreement without replacing coordinates. Check strong sunlight during modeled darkness at interval midpoints; skip that check where location is disputed.
- **Peer evidence:** pressure steps require an isolated jump and persistent displacement against at least three peers. Wind changes use daily log ratios against several stations within 700 m elevation. Suspected heating needs an increasing daytime-versus-nighttime temperature contrast against peers plus relevant maintenance evidence. Already diagnosed invalid values are removed from peer references; no spatial imputation is performed.
- **Rain and real extremes:** a long zero run, wet peers, a bright/dry-air release and a clearing note support gauge blockage. Its onset is unknown: quarantine the preceding zero run conservatively. Do not redistribute released water. Keep coherent regional low pressure, accounting for station elevation.

`exclude` applies only to the named channel and interval; `metadata` can withhold geographic attribution without discarding measurements. `correct` describes a supported transformation, not a delivered cleaned dataset. All other measurements remain provisionally usable; absence of a flag is not certification.

## Reproduce and challenge the decisions

```sh
python checker.py "/absolute/path/to/extracted_pack" --audit
python checker.py --validate
```

`--audit` writes the same CSV and prints report counts and intermediate evidence as JSON. `--validate` uses seed **20261128**, prints results to stdout and leaves no output files. Its 17 artificial cases rotate across six renamed stations and two event-onset blocks, retaining whole events and continuous baseline context. No thresholds are fit on test cases; no random row split is used.

The baseline, GPS, peer and final variants use the same cases. Detection requires the correct issue family and at least 50% coverage; repeated daily flags cannot inflate event recall. Harmful decisions on clean controls are counted separately from `keep` decisions. Boundaries and exact clock recovery are checked too.

| Variant | Artificial events detected / 14 |
|---|---:|
| Baseline | 5 |
| Add GPS | 7 |
| Add peer/context checks | 12 |
| Consolidate redundant flags | 12 |
| Final without GPS | 10 |
| Final without peers | 7 |
| Final without sensor persistence | 11 |
| Final without maintenance context | 9 |

The final checker misses the **1.5 hPa pressure step and 20% wind reduction**. These lower-amplitude cases and extra clean controls were added after the first run; thresholds were unchanged. Four clean controls cover **72 artificial station-weeks** with zero harmful flags, including shared warmth, fog/calm and unusable GPS sentences. Median boundary error is zero minutes on the detected artificial events; clock recovery is exact. Removing GPS creates three off-target episodes, including wrongly blaming sunlight for clock trouble. These limited tests are software checks, **not estimates of real-world precision or recall**. No real fault labels exist. The whole supplied pack was inspected during development; it is not an unseen test set.

Peer-threshold sensitivity is exposed through `--sensitivity 0.8` and `--sensitivity 1.2`; physical bounds stay fixed. Both retain the same 46 flag rows on this pack. Use `--mode baseline`, `gps`, `peer` or `full`, or repeat `--ablate gps|peers|persistence|maintenance` for ablations.

## Limitations and unfinished submission items

This is a retrospective audit, not an unattended monitoring system. Slow/small faults, correlated failures and real local weather can defeat peer checks. Temperature heating is a hypothesis, not proven paint damage; rain-blockage onset and within-day wind-replacement timing are unresolved. Missing rain stays unknown. Do not apply guessed pressure or wind calibration factors.

[DECISIONS.md](DECISIONS.md) is now an explicitly AI-assisted working draft, including the solar-noon calculation. It does **not** satisfy the brief's applicant-authorship or independent-hand-calculation requirements. The applicant must resolve those requirements before submission. Confirm the full name/email, add the voiced recording link, confirm the deadline, name the public repository correctly and submit the form; these steps are not complete.

[ai_logs/aeron-visible-chat.json](ai_logs/aeron-visible-chat.json) is a timestamped export of this conversation's available user-visible messages and tool calls/results, preserving failed attempts and original wording. It is a snapshot through its recorded cutoff: refresh it after subsequent replies, and add exports of any other AI conversations used. System/developer instructions and private internal records are outside the visible-chat export. Do not publish the source pack or present the package as submission-ready while required items remain open.

Technical references used: [SBG Systems NMEA message definitions](https://developer.sbg-systems.com/sbgECom/5.6/nmea_msg.html), [NOAA solar-position approximation](https://gml.noaa.gov/grad/solcalc/solareqns.PDF), [NWS station-pressure definitions](https://www.weather.gov/bou/pressure_definitions). Sources support parsing/physics, not station-specific fault claims.
