# Swift XRT photon-counting cleaned event TIME float64 development

## Outcome

Accepted `heasarc_swift_xrt_pc_cleaned_event_frame_time_f64` from the official
HEASARC Swift observation archive.

Each sample is the complete `EVENTS/TIME` column of one Swift X-Ray Telescope
photon-counting (PC), standard-window (w3), pointed, **cleaned** event list
`sw<obsid>xpcw3po_cl.evt.gz`: the arrival time of every screened X-ray event,
in seconds of Swift mission elapsed time (MET, TT). PC mode reads the CCD
every 2.5073 s, and every event in a frame carries the frame time. The series
is therefore non-decreasing and run-heavy (median per-file zero-delta fraction
0.71), with nonzero steps on integer multiples of 2.5073 s broken by GTI and
orbit gaps.

The family is distinct from `fermi_gbm_tte_nai_photon_arrival_times_f64`, a
continuous 2 µs-tick time tagger with mostly unique values relative to the
trigger, and from the HST COS f32 and the u64 time-tagger families. It shares
their measurement type (`photon_event_times`) but comes from a new source with
a different regime: a CCD frame readout. Strict v2 measured it as STRONG.

## Source and rights

- Source: `https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/YYYY_MM/<obsid>/xrt/event/`
- Selection: every 2025-01..2025-11 observation segment with
  `processing_version = 3.20.02` (from the HEASARC TAP `swiftmastr` table)
  whose w3 PC cleaned file has `NAXIS2 >= 1000`.
- Files: 3,632. Gzip bytes: 293,468,785 (largest file 2,467,391).
- Pinned per file in `sources.tsv`: URL, size, ETag, Last-Modified,
  NAXIS1/NAXIS2, EVENTS data offset, TIME offset, TSTART/TSTOP, PROCVER,
  CALDBVER, EVENTS CHECKSUM/DATASUM.
- `download.sh` checks the exact size, the gzip CRC, the FITS CHECKSUM of
  every HDU, the recomputed EVENTS DATASUM, the pinned header values and the
  regime keywords. It records each SHA-256 in `download_plan.tsv`.
- License: CC0 1.0 under the NASA SMD data license for NASA-led missions.
  Swift is a GSFC-led MIDEX mission and the headers carry no restrictive
  notice. `download.sh` re-fetches the license page and requires the CC0
  sentence. The HEASARC open-use statement also applies.

## Shape and conversion

- One natural record is one observation-segment cleaned event file, kept
  whole: nothing is cut, padded or concatenated.
- Conversion: gunzip, walk the HDUs to `EXTNAME=EVENTS`, compute the TIME
  offset from the TFORMs (they must sum to NAXIS1), and byte-swap the
  big-endian `'1D'` TIME of each row to little-endian float64.
- TIME carries no `TZERO`, `TSCAL` or `TNULL`. No values are differenced,
  rescaled or reordered.
- Values are not float32-representable (sub-µs frame times on a ~7.6e8 s
  offset), so float64 is the native width.
- Regime pins, enforced in download, build and verify: `TELESCOP=SWIFT`,
  `INSTRUME=XRT`, `DATAMODE=PHOTON`, `OBS_MODE=POINTING`, `WHALFWD=WHALFHT=300`,
  `TIMEDEL=2.5073`, `DSVAL1=0:12`, `TIMESYS=TT`, `PROCVER=3.20.02`.
- `CALDBVER` takes 7 values (m/x calibration dates only), recorded in the
  index. TIME does not depend on them.
- Filtering: the `NAXIS2 >= 1000` whole-record cut excludes 14,086 of the
  17,772 probed files; 54 segments had no w3 PC cleaned file. This follows
  the Pfam and Edged-USLAM precedents for minimum-record cuts. It biases the
  set toward brighter or longer segments, which the README discloses.

## Accepted output

- Series: `swift_xrt_pc_w3_cleaned_event_time_met_f64` (primary, float64,
  little-endian, ieee754)
- Primary samples: 3,632
- Primary values: 15,053,724
- Primary bytes: 120,429,792
- Sample size: min 1,000, p10 1,113, median 1,864, p90 7,388, max 164,332 values
- MET span: 757,383,876 .. 786,326,396 s (2025-01 .. 2025-11)
- Distinct frame times: 2,544,055, none shared between files
- Per-file zero-delta fraction: min 0.20, p10 0.37, median 0.71, p90 0.95,
  max 0.999
- Largest single-value share per file: median 0.9%, max 41.9%
- Targets: 1,323 distinct OBJECT names (NGC 4151 188 segments, Galactic Center
  176, Mrk 590 65)
- Strict v2: STRONG. Nearest family
  `noaa_hawaii2018_spl100_lidar_gps_time_f64` (fdist 0.83). Candidate
  best_bf 39.58, top operation `zl.delta_int`, gap_pct -3.62. No clones, no
  fill warnings, no interleave warnings.

## Judge checks

- I ran `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- I ran `bash staging/<id>/verify.sh`: verify ok, with totals identical to
  the manifest (3,632 samples, 15,053,724 values, 120,429,792 bytes).
- `build.sh` and `build.py` read only local `.data/downloads` files, with
  SHA-256 checks against the download plan. The self-test uses synthetic FITS
  data. There is no network code in the build path.
- Bytes, from 8 random samples decoded with struct: all values are MET in the
  2025 range, non-decreasing, with nonzero deltas about 2.5073 s × k plus
  clock jitter. 0 of 200 values per sample are float32-exact.
- Independent decode: I walked the HDUs of two raw files myself. TIME is
  TTYPE1 `'1D'` at row offset 0 of 32 bytes, and the stored samples match
  byte for byte.
- Cross-file duplication: no exact frame time appears in more than one file.
  Interval overlaps (2,026 consecutive pairs) are expected, because Swift
  interleaves targets orbit by orbit.
- Edge case: 21 files (about 0.4% of values) have 4..9 distinct values.
  They are SMC S-CUBED and GW `Tiling` snapshots of about 10..40 s
  dominated by low-energy noise; in one example PI is below 100 for every
  event. They are genuine cleaned products on the same lattice, disclosed in
  the README, and kept.
- Rights: I read the downloaded license page; the CC0 sentence for NASA-led
  mission data is present. A scan of the scripts found no credentials. No
  personal data: target names only.
- Novelty: `novelty.py --url` crashes on a malformed bracketed URL elsewhere
  in the corpus, a tool bug; I used a tolerant /tmp wrapper. It found no
  Swift or XRT recipe at any width, locally or downstream.
  `--type photon_event_times` has 4 members, all different time-tagger
  regimes. The instrument line and archive keys have no members.
