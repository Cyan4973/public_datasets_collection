# ILRS full-rate SLR to LAGEOS-1 (2021, EDC archive): two-way time of flight, float64

Satellite laser ranging (SLR) stations of the International Laser Ranging
Service (ILRS) fire short laser pulses at retroreflector-equipped satellites
and time each returned photon. This recipe collects the **per-shot two-way
time of flight** of every return in **all LAGEOS-1 full-rate CRD data
archived by the ILRS EUROLAS Data Center (EDC) for 2021**. These come from
the `fr_crd` directory; EDC's `fr_crd_v2` directory starts in 2022. LAGEOS-1
is a geodetic satellite (ILRS id 7603901, about 5,900 km altitude). Coverage
is what stations submitted and EDC archived, not a guaranteed census of
every shot the ILRS network fired.

- Source: ILRS EUROLAS Data Center (EDC, DGFI-TUM),
  <https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/2021/>
- Format: CRD (Consolidated Laser Ranging Data format) full-rate files,
  one gzip file per UTC day (`lageos1_YYYYMMDD.frd.gz`). Each file is the
  concatenation of the station pass files received for that day.
- Scope: 364 of the 365 daily files listed for 2021, 800,538,794 bytes gz
  in total. The smallest is `lageos1_20210106` at 40,988 B and the largest
  is `lageos1_20210218` at 8,728,353 B. The 12 monthly aggregates
  `lageos1_2021MM.frd.gz` duplicate the dailies and are excluded. No other
  satellites or years are included.
- Excluded day: `lageos1_20210912.frd.gz` (998,422 B). The CHAL (7237) pass
  that starts at line 17372 (10:16-10:19 UTC) has a normal LAGEOS-1 `H3`
  (`lageos1 7603901 1155 8820`), but all 41,795 of its times of flight are
  0.1315-0.1353 s. That is about 19,700-20,300 km one way at 51-62°
  elevation, which LAGEOS-1 cannot be, so the pass belongs to another target
  that was mislabelled. Following the out-of-range policy, the whole file is
  dropped instead of being trimmed. `discover.sh` skips it, and `crd.py` and
  `verify_samples.py` refuse it if it is pinned. A full scan of the other
  364 files found no other out-of-range pass.
- Why 2021: in 2022-2023 the ILRS stations migrated from CRD v1 (EDC
  `fr_crd`) to CRD v2 (EDC `fr_crd_v2`, which starts in August 2022). An
  earlier draft of this recipe collected 2023 from `fr_crd`. That directory
  shrinks from 75.8 MB gz in January 2023 to 1.3 MB in December, falling to
  4 stations, so the draft was incomplete. For 2021, `fr_crd` is EDC's only
  full-rate archive and holds a single-format population.

## License and citation

ILRS (<https://ilrs.gsfc.nasa.gov/about/cite.html>, checked by `download.sh`):

> The ILRS components are funded by their respective institutions. The data
> and products are not copyrighted; however, in the event that you publish
> data or results using these data, we request that you include the following
> citation: Pearlman, M.R., Noll, C.E., Pavlis, E.C. et al. The ILRS:
> approaching 20 years and planning for the future. J Geod 93, 2161–2180
> (2019). DOI: https://doi.org/10.1007/s00190-019-01241-1

This is a no-copyright statement with a citation request, not a formal
licence text. EDC is one of the two ILRS global data centres (with CDDIS).

Citation: Pearlman, M.R., Noll, C.E., Pavlis, E.C., et al. (2019). *The
ILRS: approaching 20 years and planning for the future.* Journal of Geodesy
93, 2161–2180. https://doi.org/10.1007/s00190-019-01241-1

## Output

One primary series, `lageos1_fullrate_two_way_time_of_flight_f64`:

- One sample per daily file:
  `samples/<id>/lageos1_fullrate_two_way_time_of_flight_f64/lageos1_YYYYMMDD.bin`
- Raw little-endian IEEE-754 float64. Values are in file order: station
  pass by station pass, chronological within a pass.
- The value is CRD record `10` field 3 ("time of flight", seconds), which
  stations write with 12 decimals (1 ps) or occasionally 13. It is parsed
  with Python `float()` and packed as `<d`, with no rounding, rescaling or
  lattice snapping.
- There is no auxiliary series. Seconds-of-day epochs, angles, meteorology
  and calibration records are not emitted.

Realized build (2026-11-30):

- 364 samples, 66,041,929 values, 528,335,432 bytes.
- Values per sample: median 153,235, min 1,557 (`lageos1_20210106`; the
  next smallest is `lageos1_20211224` at 1,821, then 15,199), max 773,675.
- Time of flight ranges from 0.039061 s to 0.066492 s.
- 6,429 station passes from 25 stations, all CRD v1. 64,804,096 values have
  12 decimals and 1,237,833 have 13.
- Filter flags: 65,741,511 data (2), 274,145 noise (1), 26,273 unknown (0).
- 85,722 verbatim duplicate record-10 lines are kept.

## Policies

- **Filter flag**: every record 10 is kept regardless of its CRD filter flag
  (0 unknown, 1 noise, 2 data). Per-file counts are in
  `filtered/<id>/ingest_stats.json`. Build and verify apply the same policy.
- **Duplicates**: some stations' files repeat a record-10 line verbatim
  (same seconds-of-day and time of flight). These are upstream content and
  are kept. The count per file is `duplicate_records` in `ingest_stats.json`.
- **Sanity range**: every time of flight must be finite and within
  [0.035, 0.070] s. LAGEOS-1 is about 0.070 s away at 0° elevation and about
  0.039 s at zenith. A value outside this range points to another target or
  to corrupt lines, and is fatal.
- **Structure**:
  - The first record must be an `H1 CRD` header (v1 or v2). Header keys are
    matched case-insensitively, because station files use both `H1` and `h1`.
  - Every `H3` must be `lageos1` with ILRS id 7603901, SIC 1155 and NORAD id
    8820, compared as integers.
  - Every `H4` must be full rate (data type 0) with two-way ranges (range
    type 2), compared as unsigned integers. GLSL writes the data type as
    `00` (with H3 NORAD `00008820`): 15 of the 2021 days hold 16 such passes,
    and the first download failed on them under a strict string check.
  - Records `10` must sit inside an H1..H8 pass block, and the file must end
    with `H9`.
- **H3 integers and the strict-string finding**: 2021 files contain
  zero-padded fixed-width forms. GRSM writes `07603901`; HERL writes NORAD
  `08820` and `CRD 01`. The strict string comparison of the 2023 draft
  rejected `lageos1_20210106.frd.gz` line 2168,
  `H3 lageos1    07603901 1155     8820 0 1` (station GRSM). The comparison
  is now numeric. The added SIC and NORAD checks make the target test
  stricter than before.

## Scripts

- `discover.sh [YEAR]`: shows how `sources.tsv` was resolved from the EDC
  listing (default 2021; prints to stdout only).
- `sources.tsv`: the 364 pinned daily file names, sizes and listing mtimes.
- `download.sh` runs these steps:
  1. Checks the ILRS citation page.
  2. Re-checks the live listing against `sources.tsv`.
  3. Deletes any unpinned `*.frd.gz` or `.part` files left in
     `downloads/<id>/files/`, such as those from the earlier 2023 pin.
  4. Fetches whole files in passes. EDC ignores HTTP Range, so `.part` files
     are discarded and refetched rather than resumed; each fetch is bounded
     by `--speed-limit/--speed-time` to catch stalls.
  5. Accepts a file only on exact pinned size plus gzip magic.
  6. Fully decodes and validates every file (`scripts/crd.py check-downloads`)
     and writes per-file SHA-256 to `downloads/<id>/sha256.tsv`.
- `build.sh`: runs the synthetic self-test `scripts/selftest_crd.py`, then
  `scripts/crd.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json` (per-file
  and aggregate flags, stations, CRD versions, duplicates, per-month value
  totals).
- `verify.sh`: `scripts/verify_samples.py` re-derives each sample with an
  independent decoder (raw zlib multi-member gunzip, byte-level split,
  `struct` packing) and byte-compares it with the output. It also checks
  index fields, min/max, distinct values, floors, the 1 GB cap and the
  manifest totals.

## Notes and caveats

- Homogeneity: one target, one quantity, one unit and one 1 ps decimal
  lattice. Stations differ in repetition rate (10 Hz to 2 kHz), detector and
  noise level. Each daily sample therefore mixes several stations' passes,
  which is the natural content of a daily file.
- Within a pass the time of flight follows a smooth range curve with
  sub-nanosecond noise. It jumps between passes.
