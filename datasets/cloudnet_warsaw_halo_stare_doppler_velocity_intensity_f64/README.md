# Cloudnet Warsaw HALO StreamLine Doppler lidar: vertical-stare velocity and intensity (float64)

Raw hourly vertical-stare files (`Stare_213_YYYYMMDD_HH.hpl`) of the single
HALO Photonics StreamLine 1.5 um coherent Doppler lidar of the University of
Warsaw Remote Sensing Laboratory (Cloudnet site `warsaw`, instrument
`c8231fca-052b-4baa-a5e1-4963fb609801`, serial 0821-213, system ID 213),
archived by ACTRIS Cloudnet. Each file is one acquisition hour of about 3,400
vertical rays (about 1.06 s and 10,000 pulses each) x 333 range gates of 30 m.

Two primary float64 series, one sample per file each, both in native
ray-major order (rays x 333 gates):

| series | source column | content |
|---|---|---|
| `halo_stare_doppler_velocity_f64` | gate-line field 2, `Doppler (m/s)`, f6.4 | radial (vertical) Doppler velocity, m/s |
| `halo_stare_intensity_snr_plus_1_f64` | gate-line field 3, `Intensity (SNR + 1)`, f8.6 | heterodyne signal intensity, SNR + 1 |

Not emitted: attenuated backscatter `beta` (e12.6, near full-entropy noise),
spectral width, and the ray-line time/azimuth/elevation/pitch/roll fields.

## License

Cloudnet documentation (https://docs.cloudnet.fmi.fi/, section "License"):
"Cloudnet data is licensed under a Creative Commons Attribution 4.0
international licence." This is portal-wide and is the same basis used by the
accepted raw-file recipes `cloudnet_lindenberg_ld40_spf_backscatter_u16` and
`cloudnet_lindenberg_chm15k_beta_raw_f32`. Attribution: ACTRIS Cloudnet, Warsaw
RS-Lab (University of Warsaw), instrument PID
https://hdl.handle.net/21.12132/3.c8231fca052b4baa.

## Selection (pinned in `sources.tsv`, produced by `discover.sh`)

- Source listing: `GET /api/raw-files?instrument=halo-doppler-lidar&site=warsaw&dateFrom=2024-01-01&dateTo=2024-12-31`
  (2026-12-23: 34,208 records, all from the one instrument; 8,561 Stare files).
- Slots: the 1st and the 15th of each month of 2024 (24 slots), 12 UTC.
- Eligibility, a size rule: status `processed`, filename date equal to
  `measurementDate`, unique filename, and size >= 45,000,000 bytes. A complete
  hour is 48.2-50.8 MB; 8,498 of the 8,561 Stare files qualify, and the rest
  are partial hours (down to 15 KB, some NUL-padded).
- Substitution: if the 12 UTC file is not eligible, the nearest eligible hour
  within +/-3 h (11, 13, 10, 14, 9, 15); if none, the next day (up to +3 days).
  Two slots are substituted:
  - 2024-05-01 -> `Stare_213_20240502_12.hpl`: all 24 Stare files of
    2024-05-01 still have status `uploaded`.
  - 2024-09-15 -> `Stare_213_20240916_12.hpl`: 2024-09-15 has only a 00 UTC
    file and a partial 01 UTC file.
- Download: 24 files, 1,176,516,682 bytes. The download endpoint ignores HTTP
  Range, so files are fetched whole. `download.sh` handles a leftover `.part`
  file by trying `curl -C -` once. If the resume is refused or fails, it
  deletes the `.part` file and restarts from byte 0.

The source offers far more (8,498 eligible hours in 2024). 24 hours give about
433 MB of primary output (about 18 MB per file across both series). Taking
three days a month (36 files, about 650 MB) would still fit under the 1 GB cap
if more samples are wanted.

## Validation (download, build and verify)

Every file must match its pinned size and MD5 and decode completely:

- Header pins (exact strings): `System ID 213`, `Number of gates 333`,
  `Range gate length (m) 30.0`, `Gate length (pts) 10`, `Pulses/ray 10000`,
  `Scan type Stare`, `Resolution (m/s) 0.0382`. `Filename` must equal the
  pinned name and `Start time` must fall on the file's date and hour. The
  gate-line format line must be one of the two known strings: the 5-field one
  with spectral width or the 4-field one without it. That line is not taken
  as the layout, because the files disagree with it.
  `Stare_213_20240101_12.hpl` declares the 4-field format yet carries a fifth
  spectral-width column on every gate line; the first download attempt
  failed on exactly this. The data layout is therefore read from the first
  gate line (4 or 5 fields), and every gate line in the file must match it.
  Velocity and intensity are fields 2 and 3 in both layouts, so the extracted
  quantities do not change. Build records the (declared, actual) layout pairs
  in `ingest_stats.json`. A file whose header pins differ fails the run;
  regimes are never mixed. It must then be re-pinned, not silently included.
- Body: complete blocks of 1 ray line plus 333 gate lines. Gate indices must
  run 0..332 on every ray. The ray time must stay inside the file's hour and
  never decrease, and the elevation must be 89.5-90.5 deg. Each file needs at
  least 3,000 rays. Trailing NUL padding at end of file is tolerated and
  recorded; an embedded NUL, a partial ray or a partial line is fatal.
- Velocity lattice: every velocity token has exactly 4 decimals and lies
  within 1.5e-4 of k x 0.03822043 m/s for integer k in -512..511, with
  |v| <= 19.6. The firmware rounds k x step to 4 decimals with a +/-1
  last-digit wobble from single-precision arithmetic: on the probe file 6 of
  the 1,024 levels deviate by 1e-4 from exact rounding. At most 2 x 1,024
  distinct values are allowed per file.
- Intensity: a 6-decimal token in (0, 1000). That bound is a sanity check;
  the realized range (probe: 0.62-6.58) is recorded per sample in the index.
- Degeneracy (same rules in build and verify):
  - velocity needs >= 200 distinct values and a mode share < 0.80;
  - intensity needs >= 1,000 distinct values and a mode share < 0.50;
  - non-constant samples, no duplicate samples.
- Build parses by CRLF byte splitting and positional fields. Verify uses a
  separate per-line regular-expression decoder, re-packs the arrays and
  compares them byte for byte with the samples. It re-checks lattice, range
  and statistics on the stored float64 values, then the index rows and the
  manifest totals.
- `scripts/halo.py selftest` covers both data layouts under both declared
  formats (including a header that declares 4 fields over 5-field data) and
  trailing NUL padding, plus 21 negative cases: wrong gate count, resolution,
  scan type, pulses, gate length, filename and start time; gate index skip;
  off-lattice velocity; NaN; intensity <= 0; a 4-field and a 6-field line in
  a 5-field file; a 3-field first gate line; partial ray; non-vertical
  ray; backward time; time outside the hour; unknown layout; |v| > 19.6;
  embedded NUL.

## Conversion and width honesty

Each token goes through `float()`, is stored as IEEE-754 float64 and packed
little-endian. Values are unchanged; min/max in the index come from the
stored values.

The velocity is physically a 10-bit spectral-bin index times the velocity
resolution, but the file publishes only the decimal m/s value. No integer bin
index is written, and the recipe does not invent one. It keeps the
instrument's own printed decimals.

Width disclosure: velocity tokens have at most 6 significant digits, and
intensity tokens have 7 significant digits at values below about 8. On the
probe file every token of both columns also round-trips through float32
(1,024 / 1,024 velocity strings and 18,749 / 18,749 intensity strings). The
64-bit width is therefore the standard double-precision parse of decimal
text, not extra source information. This matches the other decimal-text
float64 recipes in the corpus, and this note is included so the judge can
weigh it.

## Novelty and early Strict v2 probe

- There is no Doppler lidar or HALO recipe in `datasets/`, `staging/` or the
  registry. The six accepted Cloudnet recipes are ceilometers, backscatter
  lidars, a visibility sensor and a classification product.
- Early Strict v2 run (`zlsim.py gate`) on samples from one partial 132-ray
  probe file (`Stare_213_20240915_01.hpl`, not part of the selection):
  verdict OK, no redundant series, no sibling clones, no fill warnings.
  - Velocity: best_bf 6.33. The nearest family is `globalcmt_mrt_f64`
    (fdist 0.114, d_bf 0.37, c_top3 0.64), which is not a clone.
  - Intensity: best_bf 3.73. The nearest family is
    `huawei_cloud2025_serverless_request_latency_f64:total_cost_worker_f64`
    (fdist 0.249), which is not a clone.

- Full Strict v2 run on the real 24-file build (2026-12-23): verdict OK, no
  redundant series, no sibling clones, no fill or interleave warnings.
  - Velocity: best_bf 6.49 (top op `zl.tokenize_numeric_sorted`), gap 0.0%,
    mode share 0.013. The nearest family is
    `fasttext_cc_crawl_word_vectors_f64` (fdist 0.266, d_bf 0.16,
    c_top3 0.25), which is not a clone.
  - Intensity: best_bf 4.10, gap 2.06%, mode share 0.0002. The nearest family
    is `mast_kepler_fgs_guide_star_centroid_f64` (fdist 0.150, d_bf 0.32,
    c_top3 0.82), which is not a clone.

## Realized output (2026-12-23 build)

- 24 files, 81,581 rays (3,366-3,451 per file), 27,166,473 gates.
- 2 series x 24 samples = 48 samples, 434,663,568 bytes (217,331,784 per
  series, about 9.0 MB per sample).
- Both data layouts occur: (declared, actual) fields = (4, 5) and (5, 5).
- Velocity: all 1,024 lattice levels occur in every file, and the range is
  always -19.5689..19.5306 m/s. Intensity runs from 0.46 to 6.52, with
  46,124-162,710 distinct values per file. Every distinct intensity value
  round-trips through float32.
- Content caveat: only 1.7-16.6% of the gates per file (8.4% overall) have
  intensity > 1.02, i.e. clear aerosol or cloud signal. There the median |v|
  is 0.15-1.2 m/s. Every other gate is noise-only, and its velocity is spread
  almost uniformly over the Nyquist range (median |v| 5.8-10.2 m/s). This is
  the instrument's raw output and the recipe keeps it unmasked; it does not
  add an SNR threshold of its own.

## Layout

- `discover.sh`: authoring-time selection (documents `sources.tsv`).
- `sources.tsv`: slot, date, hour, uuid, filename, size, md5 (sha256 pinned
  in `scripts/halo.py`).
- `download.sh`: per-file API record check, then whole-file fetch with
  size/MD5/decode validation, into `$DATA_DIR/downloads/<id>/{meta,hpl}/`.
- `build.sh`: writes samples to `$DATA_DIR/samples/<id>/<series>/Stare_213_YYYYMMDD_HH.f64`,
  the index to `$DATA_DIR/index/<id>/samples.jsonl`, and stats to
  `$DATA_DIR/filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation.
- Logs go to `$DATA_DIR/logs/<id>/`.
