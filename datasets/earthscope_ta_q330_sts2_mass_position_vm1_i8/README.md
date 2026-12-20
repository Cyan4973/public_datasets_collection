# EarthScope USArray TA: STS-2 G3 seismometer mass position (VM1), 2013 station-years, int8

Native signed 8-bit counts of the **mass (boom) position of a Streckeisen
STS-2 G3 broadband seismometer**, mass 1, as digitised by the Quanterra Q330
datalogger's mass-position channel `VM1` (empty location code, 0.1 samples/s,
10 counts per volt, so ±12.7 V maps to ±127 counts) at unattended USArray
Transportable Array (network `TA`) stations. One sample is one station's
complete calendar year 2013 (up to 3,153,600 values), decoded from the
miniSEED served by the NSF EarthScope (formerly IRIS DMC) FDSN web services.

The STS-2 is a force-feedback seismometer. The mass-position output is the
low-frequency part of the feedback signal that holds the proof mass at the
centre of its travel. It drifts slowly with vault temperature and ground or
pier tilt, dithers ±1 count at the 10 s cadence around the drifting level,
and jumps when the station operator (or the datalogger) recentres the mass.
These recentring transients can briefly swing to the −128/127 rails. A mass
that is locked or saturated sits on a rail for long stretches.

## Source and license

- Seismometer identification: `fdsnws/station/1/query?net=TA&cha=BHZ&loc=--&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01`
  (693 BHZ epochs. 310 are "Streckeisen STS-2 G3/Quanterra 330 Linear Phase Co";
  the others are Guralp CMG3T, Trillium 120/240, STS-2.5, STS-4B and 330HR or
  Below-100 datalogger variants).
- Channel metadata: `fdsnws/station/1/query?net=TA&cha=VM1&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01`
  (659 epochs, all with empty location, scale 10.0 counts/V, units V, 0.1 sps).
- Data: `fdsnws/dataselect/1/query?net=TA&sta=<sta>&loc=--&cha=VM1&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00&nodata=404`,
  one request per station-year.
- License: CC BY 4.0. The EarthScope data-license page
  (<https://www.unavco.org/data/policies_forms/data-policy/data-license.html>,
  re-fetched 2026-12-20, 44,906 bytes) states that "all data originating from
  EarthScope operated facilities will be licensed under the Creative Commons
  Attribution 4.0 International License (CC BY 4.0)". The TA was built and
  operated by IRIS for the NSF EarthScope/SAGE facility. `download.sh`
  re-fetches the page and fails if that text disappears. This is the same
  basis as the accepted `earthscope_ta_q330_soh_supply_voltage_vep_u8` and
  `earthscope_ta_hyperion_infrasound_bdf_i32` recipes.
- Citation: IRIS Transportable Array (2003). USArray Transportable Array.
  International Federation of Digital Seismograph Networks.
  doi:[10.7914/SN/TA](https://doi.org/10.7914/SN/TA).

## Why this is not a sibling of the VEP family

`earthscope_ta_q330_soh_supply_voltage_vep_u8` comes from the same network,
archive, datalogger, rate and year. The physical sensor and the signal are
different:

| | VEP (accepted) | VM1 (this recipe) |
|---|---|---|
| Sensor | Q330 input power bus (battery / solar charger) | STS-2 G3 seismometer feedback electronics, mass 1 |
| Quantity | supply voltage, 6.66667 counts/V, unsigned | mass-position voltage, 10 counts/V, signed |
| Values | 60..115 counts, never near 0 | about −60..+50, crosses zero, rare ±127/−128 rails |
| Dynamics | diurnal solar charge / discharge, 11–18-count daily swings | piecewise slow thermal / tilt drift with daily range 0–2 counts, ±1 dither, step jumps at recentring |
| Daily cycle | dominant | essentially absent |

The scout's Strict v2 probe (12 STS-2 station-quarters) put VEP at fdist
0.671 (d_bf 1.75) from VM1, far outside the clone thresholds (fdist < 0.15
and d_bf < 5%). Its nearest family was a local 8-bit feature-code family at
fdist 0.53. Of the three mass channels only VM1 is collected. VM2 and VM3
are symmetric masses of the same sensor in the same regime, and adding them
would only create intra-recipe sibling clones.

## Selection

`selection.tsv` (made by `discover.sh`, `ta_vm1_mseed.py plan`) pins **all
109** TA stations that meet both conditions:

- their only 2013 BHZ (empty location) epoch is "Streckeisen STS-2 G3/Quanterra
  330 Linear Phase Co" and spans all of 2013;
- their only 2013 VM1 epoch is "Quanterra 330 Linear Phase Composite" (10.0
  counts/V, V, 0.1 sps, empty location) and spans all of 2013.

Stations whose VM1 or BHZ epoch starts or ends inside 2013 are excluded at
selection (for example 058A/059A, which end 2013-11-09). So are the 330HR,
Below-100, STS-2.5, STS-4B, CMG-3T and Trillium variants, because their
mass-position semantics or digitiser chain differ. The pinned stations are 91 east of
90° W (the 2013 TA footprint from the Gulf Coast to the Great Lakes and New
England), 9 central and 9 western reference or adopted stations
(`061Z` .. `Z54A`). `check-station` re-derives the candidate set from the live
listings at download, build and verify time. It fails if any pinned row
(coordinates, both sensor descriptions, both epochs) has changed.

`download.sh` handles responses as follows:

- HTTP 204/404 responses, and HTTP 200 bodies that do not decode as
  `TA.<sta>.--.VM1` miniSEED with every value in −128..127, become empty
  marker files. The station is recorded in `downloads/<id>/missing_stations.tsv`
  and skipped.
- The run fails if more than 10 payloads in it are invalid.
- Any other HTTP error is fatal; a re-run resumes at station granularity.
- fdsnws-dataselect ignores HTTP Range (probed: a 1-byte range GET returns 200
  with the full body), so `curl -C -` cannot resume. Each file is about
  3.5 MB, so an interrupted one is refetched whole. Transfers use
  `--retry`, `--speed-limit/--speed-time` and no `--max-time`.

## Calibration probe (`probe_stats_2026-12-20.txt`)

Six one-day windows (the 15th of Jan, Mar, May, Jul, Sep and Nov 2013) were
taken for all 109 candidates, 7.5 MB in total. Every station decoded cleanly
with Steim2 (records of 4096 bytes, plus 512 bytes at some stations).

- Within a day VM1 barely moves. The median daily max−min is 0–1 count. The
  probe has 4–75 distinct values per station over six days.
- About 6% of consecutive samples differ, mostly ±1 dithering.
- Recentring transients show as single days with 14–224-count ranges, for
  example L44A, X43A, WHTX, M50A and D52A.
- Rail values appear only in transients: L44A −127, X43A −128, Z41A −127.

One full-year probe (TA.J46A, 3,489,792 bytes, 852 records of 4096 bytes)
decoded to exactly 3,153,600 in-year values in one segment. The final record
starts at exactly 2014-01-01T00:00:00 and trims to nothing. The J46A
statistics:

- range −128..46, 52 distinct values, dominant value 9.5% of the year;
- rail fraction 1e-6 (one recentring sample), zero-diff fraction 0.941;
- longest constant run 125,574 samples (14.5 days);
- xz −9 ratio 0.0244.

This is a **low-entropy** stream: slow steps with dither, compressing about
41× with xz. It is far from constant, but much more compressible than VEP
(xz 0.155). The judge should weigh this.

## Decode and policy (`scripts/ta_vm1_mseed.py`, pure standard library)

The decoder, record checks and assembly are those of the accepted VEP recipe
(`scripts/ta_vep_mseed.py`), changed only for the channel, the station
selection, the signed range and the quality rules.

- miniSEED 2.4: a 48-byte big-endian fixed header and blockette 1000. The
  encoding must be 10 (Steim1) or 11 (Steim2) and the word order big-endian.
  The SEED rate pair must be within 1e-4 of 0.1 sps, and the stream must be
  `TA.<sta>.--.VM1`. An unapplied time correction is added.
- Steim frames: X0 forward constant, first differences (all three Steim1 and
  all seven Steim2 packings), and an Xn reverse-constant check on every
  record.
- Assembly: records are sorted by start time. A record within 5 s (half a
  sample) of the predicted next time continues the current segment. A later
  start is a gap: a new segment begins and nothing is interpolated. An
  earlier start is an overlap: the already-covered samples are dropped and
  any mismatches are counted. Segments are trimmed to
  `[2013-01-01, 2014-01-01)` and concatenated in time order.
- **Range**: every decoded value must be in −128..127. Anything else is a
  fatal decode error, not a rejection, because the Q330 mass-position field
  is 8-bit.
- A station-year is kept only if all of these hold (same constants in
  `build` and `verify`; `verify` re-applies them to the signed read-back of
  the stored bytes):
  - at least 90% of 3,153,600 values;
  - at least 8 distinct values. Fewer means a near-constant or dead channel.
  - no single value covers 60% or more of the year;
  - **rail rule**: fewer than 5% of values (about 18 days) on −128, −127 or
    127. More means a locked or saturated mass. Short recentring transients
    that touch a rail are kept verbatim.

  Rejections and their reasons go to `filtered/<id>/ingest_stats.json`. The
  index records, per sample: `dominant_fraction` (mode share),
  `distinct_values`, `rail_fraction`, `zero_diff_fraction`,
  `max_identical_run`, `median_daily_range`, `max_daily_range`, completeness,
  gaps, overlaps, and both channel epochs.
- Output: one int8 sample per kept station-year,
  `samples/<id>/ta_sts2_mass_position_vm1_counts_i8/TA_<sta>_VM1_2013.bin`
  (`numeric_kind = "int"`, two's complement), plus `index/<id>/samples.jsonl`.
- `verify.sh` re-decodes every pinned source and requires byte equality. It
  re-checks completeness, distinct values, mode share and rail share on the
  signed stored bytes, compares every index field, and rejects identical-byte
  duplicates and samples that are indexed but not derivable. It also checks
  the manifest totals.
- `selftest` (run by every script) does the following:
  - round-trips 80 random Steim1/Steim2 payloads covering every packing;
  - checks synthetic signed records for trimming, gaps, reordering, duplicate
    and partial overlaps, corruption, and the foreign and sibling (`VM2`)
    channels;
  - checks that out-of-range values (130, −129) are fatal;
  - checks the drift, near-constant, dominant and rail-locked quality rules.

## Size and realized build (2026-12-20)

- Download: 109 of 109 station-years fetched, 398,284,800 bytes of miniSEED
  (398.7 MB total with the listings and the license page). No 404/204
  responses and no invalid payloads.
- Output: **106 samples, 331,850,269 bytes** (int8, one byte per value).
  Three station-years were rejected as incomplete: 121A (0.584), D50A
  (0.891) and J52A (0.894). None was rejected by the distinct-value,
  mode-share or rail rules.
- Kept samples:
  - completeness 0.905–1.0; 60 are 100% complete;
  - 10–164 distinct values (median 66.5);
  - mode share 0.039–0.439;
  - rail fraction at most 0.000236, and 11 samples touch a rail at all;
  - overall range −128..121;
  - zero-diff fraction 0.922–0.960 (median 0.947);
  - no overlap value mismatches.
- Gaps: 61 samples are a single segment. Five stations that fall back to
  512-byte real-time telemetry records have many short telemetry dropouts:
  T52A (5,695 segments), S51A (3,974), S52A (2,658), D51A (881) and J47A
  (279). They have no overlaps and no off-lattice records, and they still
  meet the 90% rule (0.916–0.9999). The gaps are concatenated, not filled.
- Whole-corpus `xz -9` ratio: 7,575,932 / 331,850,269 = 0.0228, about 44×.

## Known questions

- Low entropy: see the calibration section. The material is a coherent
  physical sensor signal (servo offset with thermal drift, dither and
  recentring steps), not a fill or flag stream. It is still highly
  compressible.
- Housekeeping or measurement: mass position is a calibrated voltage with
  documented sensitivity that operators use to diagnose the sensor. It is not
  an ID, flag or count.
