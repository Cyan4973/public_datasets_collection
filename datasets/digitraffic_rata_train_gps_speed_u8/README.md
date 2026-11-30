# Fintraffic Digitraffic Rail: Onboard-GPS Train Speed Profiles (uint8)

One uint8 sample per complete Finnish train run: the integer km/h `speed` field
reported by the train's onboard GPS unit about every 5 s, ordered by timestamp,
for every qualifying run of departure dates 2024-01-01 .. 2024-02-29
(60 consecutive daily dumps).

- Source: Fintraffic Digitraffic railway open data,
  <https://www.digitraffic.fi/en/railway-traffic/>; daily dumps at
  <https://rata.digitraffic.fi/api/v1/train-locations/dumps/> (public S3
  bucket `rata-train-location-dumps-prd` behind CloudFront, anonymous GET).
- License: CC BY 4.0. <https://www.digitraffic.fi/en/terms-of-service/>:
  "Fintraffic's open data is licensed under the Creative Commons 4.0 By
  license." Credit line: "Source: Fintraffic / digitraffic.fi, license CC 4.0
  BY". Modification notice: only `speed` is kept, regrouped per run,
  deduplicated by timestamp and serialized as uint8.

## Resources

`sources.tsv` pins the 60 zips (date, filename, size, S3 ETag, LastModified,
URL); 1,091,678,599 bytes total. Each zip holds one deflate member
`train-locations-YYYY-MM-DD.json`, a JSON array of

```json
{"trainNumber": 1, "departureDate": "2024-01-02", "timestamp": "2024-01-02T09:51:12.000Z",
 "location": {"type": "Point", "coordinates": [29.777959, 62.601108]}, "speed": 0, "accuracy": 1}
```

`download.sh` uses `curl -C -` with stall-based limits (no `--max-time`),
then `scripts/rata_speed.py check-download` checks every file. It checks the
size, recomputes the S3 ETag locally (plain MD5 for single-part objects, MD5
of 8 MiB part MD5s for `-N` multipart objects; the part size was confirmed on
2024-01-02), checks the single member name and deflate method, reads the
member to EOF so the zip CRC-32 is checked, and checks the JSON prefix. A file
that fails is deleted, so a re-run fetches it again.

Two dumps are small: 2024-02-02 (1.8 MB) and 2024-02-12 (1.2 MB). They are
what upstream published, and the reason was not verified: 2024-02-01/02
coincides with the Finnish political strikes, and 2024-02-12 may be a strike
or a feed outage. The 2024-02-12 dump was probed. It has 103,123 records in
77 runs, spread over the whole day, and gives 28 kept runs (median 2,309
fixes). Both small days are kept as published. They contribute few runs,
and runs on such days could be shorter than the physical journey if the feed
lost fixes.

## Upstream structure (probed on the full 2024-01-02 dump)

- **Partitioned by departureDate, not by UTC day.** All 1,707,761 records in
  the 2024-01-02 dump have `departureDate = 2024-01-02`, including fixes
  stamped 2024-01-01 (42 runs) or 2024-01-03 (33 runs) UTC. Night trains
  (for example 265, Helsinki to Kolari/Rovaniemi, 17:37 to 06:57 UTC) are
  therefore complete inside one dump. Runs are **not** split across adjacent
  files, so no merging is needed. Build and verify fail hard if any record
  has a departureDate other than the file's date.
- Records are grouped by trainNumber (ascending), with timestamps descending
  within a train. The parser streams through runs one at a time and fails if
  a trainNumber reappears after its group has ended.
- Cadence: whole-second timestamps. 1,424,700 of about 1.7 M inter-fix
  intervals are exactly 5 s, and most of the rest are 4 or 6 s. All 412 kept
  runs that day have a median interval of exactly 5 s.
- 0 duplicate timestamps, 0 null speeds, speed range 0..226 on that day.
  Stale repeated fixes (same speed and coordinates at consecutive distinct
  timestamps) occur. They are genuine feed behaviour and are kept.

## Run policy (natural record = one complete train run)

Applied identically by `build` and by the independent `verify` path:

1. Exclude the whole run if any fix has a speed that is null, missing,
   non-integer, negative or above 255. Nothing is clamped or filled.
2. Sort by timestamp. Collapse identical-timestamp duplicates that have equal
   speed. If duplicates conflict, exclude the run.
3. Keep only runs with at least 1000 distinct-timestamp fixes (about 83 min of
   running at 5 s). This is a length selection: it keeps long-distance
   passenger, long commuter and freight runs, and drops short shuttles and
   shunting moves. On 2024-01-02, 413 of 1,512 runs passed it. The median of
   all runs is about 690 fixes, so without this rule the median-sample floor
   would fail.
4. Exclude runs whose median positive inter-fix interval is outside 4..6 s.
5. Exclude constant runs (for example a train parked at 0 km/h throughout;
   1 run on 2024-01-02).

Output: `samples/digitraffic_rata_train_gps_speed_u8/rata_train_gps_speed_u8/<date>/<date>_train<NNNNN>.u8`,
one byte per fix. Index rows carry `departure_date`, `train_number`, first and
last timestamps, `median_interval_ms`, `min`, `max` and `sha256`. Per-day run
outcomes, the speed histogram, the zero-speed share, the distinct-value count
and the cadence histogram are written to
`filtered/digitraffic_rata_train_gps_speed_u8/build_stats.json`.

## Expected scope

The 2024-01-02 probe (a weekday) gave 412 kept runs and 1,110,772 values. The
median run was 1,937 fixes (min 1,000, max 11,610), the zero-speed share was
22.3%, and 222 distinct speed values occurred. For 60 days, with weekends and
the two small days, expect roughly 20,000-24,000 runs and 55-65 MB of uint8.
The realized `sample_count` and `total_size_bytes` are written into
`manifest.toml` after the build. `verify.sh` requires them to match.

## Realized scope (build of 2026-11-29)

- 60 dumps, 94,619,809 records, 85,313 runs.
- Run outcomes: 23,831 kept, 61,363 short (<1000 fixes), 53 constant,
  56 invalid speed, 9 conflicting duplicates, 1 anomalous cadence.
- 23,831 samples, 61,436,603 uint8 values = 61,436,603 bytes. Run length
  median 1,940, min 1,000, max 16,382 fixes.
- Zero-speed share 19.0%. 229 distinct speed values, max 236 km/h.
- Cadence is uniform over the whole range: 23,822 kept runs have a median
  interval of exactly 5 s, and 9 have 6 s. The one cadence exclusion was on
  2024-02-26.
- 7,918 equal duplicate fixes were collapsed. 2,481 kept runs span UTC
  midnight and are complete inside their departure-date dump.
- Invalid speeds, probed on 2024-02-05/06/22: the out-of-range values are
  the sentinel `999` (16 fixes) and single spikes of 258-468 km/h. They come
  mostly from 73xx-series trains (probably freight). As the policy states,
  those runs are excluded whole rather than clamped.
- Small days: 2024-02-02 gave 30 kept runs and 2024-02-12 gave 28.
- build took about 5.5 min and verify about 7 min (single core).

## Homogeneity and novelty

One quantity (GPS ground speed in integer km/h), one generation process (the
Fintraffic onboard-GPS train-location feed at about 5 s cadence), one network,
one contiguous 60-day window. The 2017-2019 dumps are not mixed in.
Passenger, commuter and freight runs share the unit and the lattice; they
differ only in speed envelope.
The nearest families in the corpus are vehicle telemetry (AEGIS OBD PID values,
OpenF1). The scout's zlsim feature probe put the nearest family at 0.074 or
more, which is above the 0.05 redundancy threshold.

## Scripts

- `download.sh`: fetch and validate the pinned zips (network: curl only).
- `build.sh`: `scripts/rata_speed.py build`. Uses local files only. Streams
  each member in 4 MB chunks with an anchored regex fast path, and falls back
  to `json.raw_decode` for any record the regex does not match.
- `verify.sh`: `scripts/rata_speed.py verify`. Re-parses every dump with
  `json.raw_decode` on every record and `datetime.fromisoformat`, re-applies
  the policy with separate dict-based code, and requires the sample set and
  every sample's bytes to be identical. It also checks the floors, at least
  100 distinct values, a zero share of at most 0.5, no constant sample, and
  that the manifest counts match.

On one weekday dump, check-download took about 0.5 s, build about 5 s and
verify about 8 s.
