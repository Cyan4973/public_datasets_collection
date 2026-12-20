# Swift XRT photon-counting cleaned event lists: per-event arrival `TIME` (float64)

One sample is the complete `TIME` column of one Swift X-Ray Telescope (XRT)
photon-counting (PC), standard-window (w3) **cleaned** event file
`sw<obsid>xpcw3po_cl.evt.gz` from the HEASARC Swift archive: the arrival time of
every screened X-ray event of one observation segment, native big-endian
IEEE-754 float64 byte-swapped to little-endian, in stored (time) order.

Pinned scope: every observation segment that started 2025-01-01..2025-11-30
(archive months `obs/2025_01`..`obs/2025_11`), was processed by pipeline
`PROCVER 3.20.02`, and whose cleaned w3 PC file holds **at least 1,000 events**.
That is 3,632 files, 15,053,724 values and 120,429,792 primary bytes. Per-file
values: min 1,000, median 1,864, p90 7,388, max 164,332. Download: 293,468,785
gzip bytes.

## What the numbers are

    TTYPE1 = 'TIME' / Time of events     TFORM1 = '1D'   TUNIT1 = 's'

These are seconds of Swift mission elapsed time (MET, TT, since 2001-01-01, about
7.6e8 s in 2025). In PC mode the CCD reads its 600x600 window once per frame
(`TIMEDEL = CCDEXPOS = 2.5073 s`, `TIMEPIXR = 0`), and every event detected in
a frame carries that frame's time. So within a file:

- the values are non-decreasing, and most successive differences are exactly
  0. Realized per-file zero-delta fraction (3,632 files): min 0.20, p10
  0.37, median 0.71, p90 0.95, max 0.999. It is higher for bright targets;
- nonzero steps are integer multiples of about 2.5073 s, interrupted by GTI,
  snapshot and orbit (~96 min) gaps;
- distinct values per file: min 4, p10 282, median 593, p90 1,261, max 6,984.
  Largest single-value share per file: median 0.9%, p90 2.2%, max 41.9%. All
  are below the 80% fill threshold;
- edge case: 21 files have fewer than 10 distinct values. They are ~40 s
  snapshots (S-CUBED SMC survey fields `SMCJ...` and GW/GRB `Tiling (...)`
  fields) with several hundred cleaned events per frame, probably
  high-background or optically loaded frames. They are genuine pipeline
  cleaned products on the same frame lattice and were kept unchanged.

The values are not float32-representable (sub-microsecond frame times on a
~7.6e8 offset), so float64 is the native width. The column has no
`TZERO`/`TSCAL`/`TNULL`.

The rate per frame follows the target: AGN monitoring (NGC 4151 has 188
segments, Mrk 590 has 65), Galactic Center monitoring (176), X-ray binaries,
transients and GRB afterglows. The pinned set covers 1,323 distinct `OBJECT`
names. This is one Poisson-on-a-frame-lattice process with a rate parameter
that varies by target. The tick lattice, unit, instrument mode, screening and
pipeline version are the same in every file.

## Homogeneity decisions

- **Cleaned files only.** The `_uf` (unfiltered) files are a different regime
  (hot pixels, bias events, >99% zero deltas) and are never fetched. So are
  `_ufre` and all WT-mode files (1.8 ms row-time lattice).
- **Window 3 only.** Other PC windows (`xpcw2`, `xpcw4`, …) have different
  frame times. The filename selects w3, and the headers must also say
  `WHALFWD = WHALFHT = 300` and `TIMEDEL = 2.5073`.
- **One pipeline version.** `PROCVER` changed six times during 2024
  (3.19.03 → 3.20.02), and has been 3.20.02 for every segment since
  2024-08/09 (checked through 2026-10 in the TAP table). The scope therefore
  starts at 2025-01, and build/verify fail on any other `PROCVER`. `CALDBVER`
  varies per segment (calibration index dates). It is recorded in the index but
  does not affect `TIME`.
- **Minimum-event cut (filtering rule).** Swift segments are short (typically
  0.5–2 ks), and about 80% of PC files hold fewer than 1,000 events. The cut
  `NAXIS2 >= 1000` keeps the median sample above the 1,000-value floor.
  Records are always kept whole: no sample is cut, padded or concatenated. The
  cut biases the set toward brighter targets and longer exposures, so the
  zero-delta fraction is higher than in a random PC file.
- One sample per obsid (obsids are unique), no duplicate content.

## Selection and pinning (`discover.sh`, author phase only)

1. HEASARC TAP `swiftmastr`: every 2025 segment with `obsid`, `start_time`,
   `xrt_expo_pc`, `processing_version` (24,178 rows). The month of `start_time`
   equals the archive directory month (checked: 2,274/2,274 for 2025_01).
2. For each month from 2025_01, in order: list `obs/YYYY_MM/`, keep obsids with
   `xrt_expo_pc > 0` and `processing_version = 3.20.02`, and range-GET the
   first 16 KiB of the w3 PC cleaned file. A 404 means the segment has no
   such file (54 cases). The script decodes the gzip prefix, walks the HDUs to
   `EXTNAME = EVENTS` and applies the regime checks and the cut.
3. Whole months are taken until cumulative primary bytes reach 120 MB. This
   happened after 2025_11: 17,772 files probed, 3,632 selected, 14,086 below
   1,000 events, 0 regime failures. Per-month counts are in `discover.log`.

`sources.tsv` pins each file's URL, gzip size, ETag, Last-Modified,
NAXIS1/NAXIS2, EVENTS data offset, TIME offset, TSTART/TSTOP, DATE-OBS,
OBJECT, PROCVER, CALDBVER, TIMEPIXR, and EVENTS CHECKSUM/DATASUM.

## Scripts

- `download.sh` checks the NASA SMD license page for the CC0 sentence. It then
  runs a liveness range GET and fetches each pinned file with
  `curl -C - --retry … --speed-limit/--speed-time`, requiring the exact pinned
  size and gzip magic. Last, `scripts/check_payload.py all` validates every
  file: gzip CRC, FITS CHECKSUM of every HDU (= -0), recomputed EVENTS DATASUM,
  pinned header values, regime keywords, NAXIS2 >= 1000, and TIME finite,
  non-decreasing and inside [TSTART, TSTOP]. It deletes invalid files (a
  re-run refetches them) and writes `download_plan.tsv` with SHA-256s.
- `build.sh` runs `scripts/selftest.py` and then `scripts/build.py`. The self-test
  builds synthetic FITS files with a GTI HDU before EVENTS, TIME at a non-zero
  offset, and 1I/1J/16X neighbours. It checks the HDU walk, TFORM geometry,
  big→little-endian extraction, DATASUM against a naive reference, and the
  rejection paths. The build re-applies every check, writes
  `samples/<id>/swift_xrt_pc_w3_cleaned_event_time_met_f64/sw<obsid>xpcw3po_cl.bin`,
  `index/<id>/samples.jsonl` (min/max from the stored float64) and
  `filtered/<id>/file_stats.json` (rows, distinct values, zero-delta fraction,
  max value share).
- `verify.sh` uses its own FITS reader and none of the build modules. It
  re-decodes every file, recomputes the TIME offset from the TFORMs, compares
  the stored bytes, and checks the index, stats, floors, duplicates and
  manifest totals.

## Rights

NASA SMD data license (https://science.data.nasa.gov/about/license): "Unless
the data file is marked with a restrictive notice or license, data that is
provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero."
Swift is a NASA MIDEX mission led by GSFC, and the headers carry no
restrictive notice. HEASARC: "HEASARC materials are all available freely for
your use." Swift data have no proprietary period.

## Nearest existing families

`fermi_gbm_tte_nai_photon_arrival_times_f64` (continuous 2 µs-tick time-tagged
events, mostly unique values), `mast_hst_cos_fuv_rawtag_photon_time_f32`,
and the u64 time-tagger families (NIST Bell test, QKD). All of those are
time-tagger streams. This one is a CCD frame-readout process: exact repeats on
a coarse 2.5 s lattice (median 71% zero deltas per file) with orbit gaps. No Swift recipe
exists at any width.
