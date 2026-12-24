# Cascadia Initiative OBS (FDSN 7D) LDEO absolute pressure gauge counts (HDH, 125 sps), int32

Native int32 logger counts of **absolute seafloor pressure** from Paroscientific
Digiquartz absolute pressure gauges (APG) mounted on Lamont-Doherty (LDEO)
ocean-bottom seismometers of the Cascadia Initiative Community Experiment, OBS
component: FDSN network **7D** (2011-2017 epoch, DOI
[10.7914/SN/7D_2011](https://doi.org/10.7914/SN/7D_2011)), channel **HDH**,
sensor `Parosci APG Pressure/LDEO_APG_logger`, nominal response 99.7254
counts/Pa, 125 samples/s. One sample = one complete UTC day (10,800,000 values,
43,200,000 bytes) of one station. 20 stations, 5 per deployment year
(2011-12, 2012-13, 2013-14, 2014-15), spanning 52-3130 m water depth.
Data come from the NSF EarthScope (formerly IRIS DMC) FDSN web services.

**The values are logger counts, not absolute pascals.** Each station and
deployment has its own large logger offset: the built days range from about
-21,300,000 to +25,800,000 counts, and many stations are negative. The counts
cannot be turned into water depth without the instrument calibration, so they
are stored unscaled.

## Content

- Ocean tide: semidiurnal and diurnal, 1-3.5 m along Cascadia, i.e. ~1-3.5
  million counts per day at every depth.
- Shelf sites (52-200 m): surface swell and infragravity waves on top of the
  tide. In winter this reaches ~700,000 counts within one minute (FN01A
  2012-01-15 probe).
- Slope and abyssal sites (650-3130 m): swell is filtered out by the water
  column. Microseism, seismic and tsunami arrivals ride on the tide, with
  ~10-15k counts of variation per minute and 1-s deltas up to a few thousand
  counts.
- 21-25 significant bits. This is a real 32-bit stream, not a widened 16-bit
  one.

## License

- The DataCite record of DOI 10.7914/SN/7D_2011 has an empty `rightsList`.
  Its title is "Cascadia Initiative Community Experiment - OBS Component",
  its creator "IRIS OBSIP" and its publisher FDSN. The
  [FDSN network page](https://www.fdsn.org/networks/detail/7D_2011/) states no
  license either.
- The [EarthScope data-license page](https://www.unavco.org/data/policies_forms/data-policy/data-license.html)
  says: "Effective immediately, all data originating from EarthScope operated
  facilities will be licensed under the Creative Commons Attribution 4.0
  International License (CC BY 4.0)".
- For provider data it adds: "If data have a more permissive license or no
  explicit license at all, CC BY 4.0 will now apply by default."
- The 7D OBS data were collected with the NSF Ocean Bottom Seismograph
  Instrument Pool (OBSIP), which IRIS managed. They are archived and served
  openly by the EarthScope SAGE data center: no `restrictedStatus`, anonymous
  dataselect. CC BY 4.0 therefore applies under either clause. Cite the
  network DOI.
- `download.sh` re-fetches the license page and fails unless it still
  contains both quoted phrases. It also stores the DataCite JSON.
- The accepted EarthScope recipes use the same license basis: TA BDO, TA BDF,
  PB strain and 4P MT.

## Homogeneity

- The 7D HDH listing (2026-12-24) holds 92 epochs:
  - 88 are `Parosci APG Pressure/LDEO_APG_logger`, scale 99.7254 PA, 125 sps.
  - 1 LDEO epoch has scale 9.97254 (FN09A). It is excluded.
  - 3 are `DPG OBSIP-SIO/ABALONES` at 100 sps. They are excluded.
- The BDH/LDH differential pressure gauge channels are not touched, nor are
  any seismometer channels.
- Every pinned station must match exactly one standard epoch (`check-station`),
  so all samples share one sensor/logger type, unit lattice and sample rate.
- Per-station offsets and the depth regime differ (swell-dominated shelf
  versus microseism-dominated deep sites). This is one generation process
  observed at different depths, like the multi-station accepted TA BDO family.
  It is a single primary series with no auxiliary channels.

## Selection (`selection.tsv`)

- **Stations:** 5 per deployment year, one per water-depth tier. No site is
  repeated across years (J26A is used, J26C is not, and so on).

| Deployment | Shelf 52-67 m | Outer shelf 123-198 m | Slope 650-1015 m | Mid slope 1297-1764 m | Abyssal 2389-3130 m |
|---|---|---|---|---|---|
| A 2011-12 | FN01A 54 | J41A 175 | FN12A 650 | J42A 1540 | J26A 2864 |
| B 2012-13 | FS15B 52 | G17B 123 | M18B 720 | FS07B 1297 | G34B 2954 |
| C 2013-14 | FN02C 67 | FN09C 198 | FN17C 1015 | FN13C 1764 | J59C 2389 |
| D 2014-15 | FS12D 55 | J25D 136 | M14D 997 | G02D 1741 | G18D 3130 |

- **Candidate days:** d0 = epoch start + 90 + 23*k days, where k = 0..4 is
  the station's depth rank within its year. Then d0+1 .. d0+5. Days are
  therefore spread over October-April, the stormy season.
- **G02D exception:** its archived data stop in mid-February 2015 (1-minute
  probes: data on 2015-02-15, HTTP 404 from 2015-03-15). Its candidates are
  2015-02-01..06 instead of 02-22..27.
- **Liveness:** 1-minute probes at 00:00, 12:00 and 23:58 of every
  first-choice day returned data (`probe_report.txt`).
- **Completeness:** the fdsnws availability service is retired, so
  completeness is checked on the payload. `download.sh` fetches the
  candidates in order and keeps the first day that `apg.py inspect` finds
  complete and clean.
- **Records:** gapped or degenerate days are deleted and listed with their
  reason in `downloads/.../rejected_v2.tsv`; HTTP 404/204 and a body that is
  still truncated after 8 fetches are recorded there too. (The first download
  run used a fixed-lattice rule that wrongly rejected two FN01A days with
  `off_lattice`; its `rejected.tsv` is deleted and ignored.)
  The kept day, its size and its sha256 go to `downloads/.../chosen.tsv`,
  which build and verify enforce.
- **Floor:** at least 18 of the 20 stations must yield a day or the download
  fails. The manifest declares 20; it is corrected after the build if fewer
  are realized.

## Decode (`scripts/mseed.py`, `scripts/apg.py`, pure standard library)

**Decoder.** `mseed.py` is copied from the accepted SG recipe, which took it
from the PB strain recipe. The one change: records also carry the
blockette-1000 word order.

**Record parsing.**
- The header byte order is detected from the plausibility of the BTIME
  year/day.
- The record length, encoding and word order come from blockette 1000.
- Steim2 decoding handles all control codes and dnib subcases: 4x8, 1x30,
  2x15, 3x10, 5x6, 6x5 and 7x4.
- Every record is checked against its X0 and Xn integration constants.

**Fatal stream checks.** A record is fatal unless it is
`7D.<sta>..HDH`, encoding 11, word order 1 and exactly 125 sps.

**Build** (`mseed.chain_day`):
- Records are sorted by start time and exact duplicate records dropped.
- Each record must start within 0.2 ms of where the previous record ended
  (start + n/125 s). The LDEO logger re-stamps its record start times by
  single 0.1 ms BTIME ticks as its clock drifts. On FN01A 2011-10-25 the
  stamp steps back by one tick about every 3,345 s, 26 steps or -2.6 ms over
  the day, with no sample missing. So a fixed 8-ms lattice anchored at
  midnight does not hold over a whole day; the first download run used one
  and wrongly rejected that day. A missing sample is a full 8 ms step, far
  outside the tolerance, and rejects the day, as does a conflicting overlap.
- The day is the 10,800,000 consecutive samples starting at the first sample
  stamped at or after midnight (0.5 ms rounding allowance). That sample must
  be stamped before midnight + 7.5 ms, so there is no leading gap. Because of
  the drift, the boundary sample at 23:59:59.999x can fall outside the 10.8M
  window. Steps before the first kept sample (previous-day tail) or after the
  last (next-day head) are ignored.
- The index records `first_sample_offset_ns` and `clock_step_ns`, the summed
  record-start steps inside the kept run.
- Output is little-endian int32 in time order. Index min/max come from the
  stored words.

**Verify** (independent path):
- Records are concatenated sequentially. Each must start within 0.5 ms of
  where the previous one ended.
- The run starts at the first sample stamped at or after midnight, which
  must lie within one period of it. Exactly the next 10,800,000 samples are
  taken, and the run must be that long.
- The result must be byte-identical to the sample file. Index rows, file set,
  sha256 values and manifest totals are checked too.

**Degeneracy screen** (inspect, build and verify). A day is rejected if it:
- is constant or contains an int32 rail value;
- has a daily range under 300,000 counts (~3 kPa; the gauge must see the
  tide);
- has fewer than 20,000 distinct counts;
- has one count above 1% of samples;
- has an identical run longer than 1,250 samples (10 s).

**Selftest** (run by every script):
- synthetic Steim2 frames with every word type, an Xn corruption, a
  multi-frame payload;
- big-endian and little-endian headers;
- gap, duplicate, foreign-stream, wrong-rate and text-body rejection;
- full-length (10.8M-sample) chained assemblies with one-tick clock re-stamps
  (cumulative step > 0.4 ms), a previous-day tail, a next-day head gap, and
  gap, conflicting-overlap, leading-gap, short-day and truncated-buffer cases;
- the degeneracy screen.

**Pre-download testing.** An end-to-end synthetic full-day miniSEED went
through inspect, build and verify. A local mock fdsnws exercised
`download.sh`'s reject-then-fallback and cache logic.

## Scripts

- `download.sh`:
  - selftest, then the channel listing and `check-station`;
  - the license page and DataCite record;
  - per station, the candidate-day loop.

  Day pulls use curl with `--speed-limit 1024 --speed-time 120`, no
  `--max-time`, and no curl-internal retry, so a partial body is never
  appended to. The script makes up to 8 whole-day attempts. It checks curl's
  exit status, because `%{http_code}` still reads 200 when a chunked body is
  cut short, which made the first run fail. A body that ends inside a record
  (`inspect` exit 4) is also refetched. Small metadata pulls use
  `--retry 10 --retry-all-errors`.
  dataselect bodies are generated per request (chunked, no byte ranges), so
  `-C -` resume is impossible and a failed transfer restarts. That is cheap
  at ~21-23 MB per day. Writes go to `.part` files, renamed only after
  inspection.
- `build.sh`: selftest, `check-station`, `apg.py build`. Uses local files
  only.
- `verify.sh`: selftest, `apg.py verify`, then the manifest totals check.

## Novelty and breadth

- **Prior coverage:** no 7D, Cascadia Initiative, OBSIP or OBS-APG recipe
  exists in `datasets/`, the registry or the pipeline ledger. `seafloor_bottom_pressure` is
  covered at 32 bits only by `ndbc_dart_bpr_water_column_height_mm_i32`
  (DART tsunameter, 15 s-15 min, mm of water column), and at 64 bits by the
  OOI BOTPT and GeoNet DART floats.
- **What is new:** a different instrument line (OBS-mounted APG with the LDEO
  logger), a 125 Hz cadence and swell, infragravity and microseism content.
  The honest label is new content in a known modality.
- **Early Strict v2 gate (2026-12-24):**
  - Input: six 3-hour windows (FN01A 54 m, FN12A 650 m, J26A 2864 m,
    FS15B 52 m, J58C 1527 m, G18D 3130 m).
  - Verdict **OK**, best_bf 3.71, production gap -3.58%.
  - Nearest family: `urban_das_channel_day_f32` at fdist 0.175 (d_bf 0.18,
    c_top3 0.30), not a clone.
  - TA BDO, SG and the other EarthScope count families were not among the 10
    nearest neighbours.
  - The real gate must be re-run on the built full days.
- **Full-day Strict v2 gate on the built output (2026-12-24):** verdict
  **OK**, best_bf 3.742 (top op `zl.range_pack`), production geomean 3.569,
  gap -1.95%, mode_share 0.0003. No redundant series, sibling-clone, fill or
  interleave warnings. Nearest neighbours: `urban_das_channel_day_f32`
  (TR train, and local `zenodo_spica_urban_das_f32`) at fdist 0.243/0.247,
  d_bf 0.19/0.16, c_top3 0.31/0.25, so not clones. Next is the SensSmartTech ECG
  counts at fdist 0.52. TA BDO and SG counts are not among the nearest.

## Realized output (build of 2026-12-24)

- 20 of 20 stations kept: 20 samples x 10,800,000 int32 = 864,000,000 bytes.
  The downloaded miniSEED totals 404,830,895 bytes (15.0-23.2 MB per day).
- Kept days: the first-choice candidate for 17 stations. Three first choices
  were rejected and the next day kept: M18B 2012-11-27 (`short_1_missing`), J25D
  2015-01-12 (`leading_gap_7.500ms`) and M14D 2015-01-24 (`short_1_missing`).
- Per-day ranges run from 1.5 to 5.4 million counts. Offsets run from about
  -21.3M (FN13C) to +25.8M (G18D) counts. There are 0.54-3.6 million distinct
  counts per day, the largest mode share is 0.008%, and the longest identical
  run is 6 samples.
- The summed record-start re-stamps inside a kept day range from -2.6 ms to
  +3.6 ms (`clock_step_ns` in the index).

## Notes and risks

- **Rights:** the data come from the NSF OBSIP pool, not from a facility
  EarthScope itself runs today. Coverage rests on the page's clause for
  provider data with no explicit license, together with IRIS/EarthScope's
  role as OBSIP manager and archive.
- **Scope:** 20 station-days is 864 MB, under the 1 GB cap. A natural day is
  not tiled. 20 samples is at the "acceptable when limited" level, chosen
  because one day is already 43 MB.
- **Timing:** the archived record start times are used as served; whether
  the archive applied an OBS clock-drift correction was not checked. The drift
  visible in the stamps shows up as single 0.1 ms re-stamps of record
  starts, a few ms per day. Samples are taken in record order, not resampled.
  A step larger than 0.2 ms between records rejects the day.
