# IMAP SWE L1A — CEM-3 onboard quasi-log electron count codes (uint8)

One primary series, `swe_cem3_quasilog_count_code_u8`: the native 8-bit
onboard-compressed electron count codes of channel electron multiplier (CEM)
index 3 of IMAP SWE (Solar Wind Electron analyzer, LANL), taken from the
Level-1A science product `imap_swe_l1a_sci` of the IMAP Science Data Center.
One sample per daily CDF; values written unchanged as uint8.

## Source

- Query API: `https://api.imap-mission.com/query?instrument=swe&data_level=l1a&descriptor=sci`
  (anonymous JSON). On 2026-12-22 it listed 372 released files (all v001,
  minor versions 0001..0008) over 369 UTC days 2025-10-21..2026-10-31;
  20260428, 20260430 and 20260522 are listed under two minor versions.
- Download: `https://api.imap-mission.com/download/<file_path>` → HTTP 302 to a
  presigned public S3 URL (24 h). HEAD on the target returns 403, so liveness
  is a one-byte range GET with `curl -L`. The S3 ETag is the single-part MD5
  (checked equal to `md5sum` on 4 probe files: 20251021, 20251201, 20260415,
  20261030).
- Full-day files are ~13.5-14.5 MB (~5,600-5,700 quarter-cycle records);
  partial days are smaller.

## Selection (`discover.sh`, `scripts/discover.py`, pinned in `sources.tsv`)

Released `.cdf`, major version 1, highest minor version per day, sorted by
day, every 6th day starting at index 1 → 62 days 2025-10-22..2026-10-30
(about one day in six, spread evenly over the mission's first year).
Index 0, the partial instrument turn-on day 2025-10-21, is skipped by the offset.
`sources.tsv` pins start_date, version, file_path, size, S3 ETag (MD5) and
Last-Modified; its SHA-256 is pinned in `download.sh`.

## Format facts (probed)

- CDF v3, uncompressed container, little-endian IBMPC encoding, row-major,
  per-variable GZIP CVVRs (cdf3.py, copied unchanged from the accepted GLOWS
  recipe).
- `raw_science_data`: CDF_UINT1 `[180 spin_sector, 7 cem_id]` per record,
  CATDESC 'Raw Counts stored in 8bits length', VALIDMIN 0, VALIDMAX 255,
  FILLVAL 0 (template default; see below). One record = one quarter cycle
  (~15 s, one spin), 180 measurements of ~82 ms (energy step x spin sector).
- `science_data`: CDF_INT8 'Decompressed Counts', a deterministic ground
  lookup of the codes: on 20260415 the code→count map is one-to-one, identity
  for 0..32, then 40→48, 64→131, 128→1039, 192→5247, 248→51199, 255→65535.
  This confirms the codes are the onboard quasi-log compression words. It is not emitted.
- Two in-file Acknowledgement texts exist (ground software 1.0.6 short text,
  later long text); both are pinned and accepted. Rules_of_use is identical
  in all probes.

## Record and day policy (`scripts/swe_cem3.py`, mirrored in `scripts/verify_samples.py`)

Record dropped (first matching reason, counted):

1. `esa_table_not_0`: esa_table_num != 0. Probes: 21/2,243 records on
   20251021, 25/5,685 on 20251201, 0 on 20260415 and 20261030.
2. `stim_enabled`: stim_enabled != 0. Probes: 0.
3. `cem_not_nominal`: cem_nominal_only != 1. Probes: 420 on 20251021
   (coinciding with high_count = 1), 0 elsewhere.
4. `spin_invalid`: spin_period_validity != 1, spin_phase_validity != 1, or
   spin_period_source != 0. Probes: 0.
5. `config_off_nominal`: threshold_dac != 3500, settle_duration != 3333, or
   esa_acq_cfg != 0. Probes: 0.

Records with repoint_warning = 1 (~6.5%, thruster firing) and high_count = 1
are kept and counted in the index. acq_duration (80,000 / 81,000 / 82,150 us)
is not filtered; its per-day distribution is recorded.

A day is dropped unless at least 500 records are kept and they make up at least
50% of the file's records (`too_few_records` / `low_kept_share`; never fired
on the 62 pinned days).

A day is also dropped as `cem3_degenerate` if its kept CEM-3 stream fails the
non-degeneracy floor: < 50 distinct codes, one code > 50% of values, max < 100,
or mean < 10. The floor was already in verify.sh at authoring time. The build
phase moved it into the day policy, identical in build and verify, after it
fired; see "CEM-3 response anomaly" below.

## Realized output (build 2026-12-22)

- 62 pinned days → **56 samples**, 56,624,940 uint8 values/bytes (median
  1,010,700 values per day).
- Record drops in kept days: `esa_table_not_0` 190 records (21–25 per affected
  day, on 8 of the 56 days); all other reasons 0. 314,583 of 314,773 records
  kept.
- Day drops: 6, all `cem3_degenerate`: 20260127, 20260202, 20260208, 20260214,
  20260220, 20260226. That is every pinned day from 2026-01-27 to 2026-02-26,
  with no gaps.
- Per-sample ranges: max code 114–220, 106–221 distinct codes, 0 occurrences
  of code 255, zeros 9–38% per day.

## CEM-3 response anomaly (questionable point, flagged)

From the per-day means of all 7 CEMs (scratch analysis, not emitted), CEM 3 is
the least stable detector. Its mean code relative to CEM 4 fell from 0.94
(2025-10-22) to 0.14–0.45 in Nov–Jan, collapsed to 0.02–0.10 from 2026-02-02
to 02-26 (mean code ~2, max 29–45), then recovered to 0.21–0.28 in March and
~0.40–0.52 from May onward. CEMs 4–6 stayed at mean codes ~85–125 throughout.
Every recorded configuration value (threshold_dac 3500, settle 3333,
esa_acq_cfg 0, stim_cfg_reg 79, cem_nominal_only 1, esa_table 0) is nominal on
those days. So this looks like a CEM-3 gain loss followed by recovery (perhaps
HV changes that L1A does not record), not a logged mode change. Consequences:

- The collapse window is dropped whole (6 days, above).
- The kept days still carry a slowly drifting CEM-3 gain: per-day mean code
  35–98 in late 2025, ~20–45 in March–April 2026, ~35–65 later. Values are the
  raw onboard codes; no gain correction is applied.
- CEM 4 or 5 would have been a steadier representative. The candidate (and
  dataset id) is pinned to CEM 3, so the choice was not changed.

## Conversion

For each kept record r (stored order), append bytes `r*1260 + s*7 + 3` for
s = 0..179, i.e. `raw_science_data[r, s, 3]`. Output
`samples/<id>/swe_cem3_quasilog_count_code_u8/<YYYYMMDD>.u8`.
Code 0 is data, not fill. The variable declares FILLVAL 0 (the UINT1
template default), but `science_data` decodes 0 to 0 counts, not to its fill,
and zeros form the expected runs at the high-energy steps.

## Probe statistics (4 probe days, CEM 3, after the policy)

| day | kept/records | mean | distinct | max | zeros |
|---|---|---|---|---|---|
| 20251021 | 1802/2243 | 97.6 | 215 | 214 | 17.3% |
| 20251201 | 5660/5685 | 33.0 | 145 | 169 | 24.2% |
| 20260415 | 5616/5616 | 35.0 | 156 | 162 | 25.9% |
| 20261030 | 5615/5615 | 62.7 | 178 | 177 | 22.4% |

On 20260415, lag autocorrelations are lag-1 0.66, lag-6 −0.76, lag-12 0.98
and lag-180 0.86: a 12-periodic energy-sweep oscillation.

Early Strict v2 gate (`zlsim.py gate`) on CEM-3 samples of these 4 probe
days, run from scratch: verdict **OK**, own best_bf 1.53 (`zl.field_lz`),
production gap −4.9%. The nearest family was
`ncei_digisonde_au930_16c_channel_amplitude_u8` (fdist 0.254, d_bf 0.10,
c_top3 0.22, not a clone). The FAST ESA quasi-log u8 families were not among
the nearest neighbours.

Build-phase re-run on the full 56-sample output (`zlsim.py gate`, Strict v2):
verdict **OK**, best_bf 1.51 (`zl.field_lz`), production geomean 1.45, gap
−3.05%, mode share 0.26. The nearest neighbours were
`spdf_isis2_topside_ionogram_amplitude_u8` (fdist 0.324),
`megascenes_colmap_sift_descriptors_u8` (0.325) and
`ncei_digisonde_au930_16c_channel_amplitude_u8` (0.341); none is a clone.
There were no sibling-clone, fill or interleave warnings. `gate.py`: PASS,
no warnings.

## Homogeneity and sibling choice

- One instrument, one CEM, one onboard compression law, one product (L1A sci
  v001), the nominal ESA table and the nominal CEM configuration only.
- The 7 CEMs view different polar angles. They are statistically similar
  siblings (probe CEM means 33-117 codes, H0 5.4-6.9 bits), so only one
  representative (index 3, the middle of 0..6) is emitted; the other 6 are not
  bundled.
- Not novel by tag alone: the measurement type space_plasma_particle_counts is
  shared with `nasa_spdf_fast_esa_ees_raw_counts_u8` and
  `nasa_spdf_fast_esa_ies_raw_counts_u8` (FAST EESA/IESA quasi-log codes, LEO).
  The byte regime differs (12-periodic sweep at L1 vs a 96-step monotonic
  sweep); the Strict v2 gate decides.

## Deviations from the screener notes (flagged)

- Pinning: the notes asked for per-file SHA-256. That needs the full files,
  which the builder may not download at authoring time. Files are pinned by
  size + S3 ETag (single-part MD5, verified equal to md5sum on 4 probes), and
  `download.sh` writes each accepted file's SHA-256 to
  `downloads/<id>/meta/sha256.tsv` and the log. Sample SHA-256 values are in
  the index.
- Record policy: beyond esa_table_num == 0 and stim_enabled == 0, records are
  also dropped for cem_nominal_only != 1 (observed: 420 records on the turn-on
  day), invalid spin sectoring, and off-nominal CEM threshold / settling /
  acquisition configuration. The last two never fired on the probes. They
  carry out screener point 5 (avoid or flag days whose configuration differs).
  Every drop is counted by reason.
- Scope: 62 days pinned as asked (~60); 56 emitted after the CEM-3 day rule.
  The card's estimate of 24 M values assumed the 2,243-record partial probe
  day. Full days hold ~1.01 M CEM-3 values; the realized output is 56.6 MB.

## Scripts

- `discover.sh` / `scripts/discover.py`: authoring-time metadata only;
  regenerates `sources.tsv`.
- `download.sh`: self-test, sources.tsv SHA-256, license and SPASE checks, SDC
  release check, liveness, resumable curl per file
  (`-C - --speed-limit 1024 --speed-time 120`), size + MD5 + structural CDF
  check, SHA-256 record.
- `build.sh`: `scripts/swe_cem3.py build`, local files only.
- `verify.sh`: `scripts/verify_samples.py`, an independent CDF walker. It
  re-derives the samples byte-exact and checks the index, drops,
  degeneracy, floors and manifest totals.
- `scripts/selftest.py`: synthetic CDFs, run first by all three scripts.
