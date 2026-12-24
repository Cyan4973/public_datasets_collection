# PROBA2/LYRA Level-2 solar irradiance: CHANNEL2 Herzberg and CHANNEL4 Zirconium, float64

Calibrated solar spectral-band irradiance (W/m**2) from LYRA, the Large-Yield
RAdiometer on ESA's PROBA2 (a Sun-synchronous LEO platform). LYRA is a joint
CSL / PMOD-WRC / ROB instrument with diamond MSM and Si detectors. The data is
the ROB PROBA2 Science Center's Level-2 standard product at 50 ms cadence,
calibration software `ALGOR_V = 'EDG=2.1  BSDG=1.0'`.

- **Natural record:** one UTC-day file `lyra_YYYYMMDD-000000_lev2_std.fits`.
  It has an empty primary HDU and one BINTABLE, `IRRAD LEVEL 2`, with 45-byte
  rows: `TIME 1D` (s of day), `CHANNEL1..4 1D` (W/m**2) and `WARNING 5A`.
  A day holds about 1.72M rows. One sample is the full column of one channel
  for one day, in row (time) order.
- **Series** (two separate single-quantity streams, never interleaved or
  concatenated):
  - `lyra_ch2_herzberg_irradiance_f64`: CHANNEL2, Herzberg continuum
    (~190-222 nm). Smooth, near-constant (~0.69-0.71 W/m**2) with small
    wiggles. In probes, every value was distinct and none was
    float32-representable. 1.8 MB probe ratios: zlib 2.5-2.6x, xz 3.2-3.3x.
  - `lyra_ch4_zirconium_irradiance_f64`: CHANNEL4, Zirconium filter (6-20 nm
    EUV plus <2 nm SXR). Flare-sensitive and noisy (zlib 1.3-1.7x). This is a
    different passband and statistical regime, not a symmetric sibling.
    The scout expected Strict v2 might flag it as `redundant_series` against
    existing noisy f64 families. It did not (see "Realized build").
- **Not emitted:** TIME, CHANNEL1 (Lyman-alpha, heavily degraded in flight),
  CHANNEL3 (Aluminium), WARNING, and the lev3 one-minute products.
- **Selection** (fixed rule, resolved by `discover.sh` on 2026-12-24): the 15th
  of every 7th month from 2011-01 to 2026-10, 28 days. A 7-month step visits
  every calendar month, so both occultation and non-occultation seasons are
  sampled. One fallback was needed: 2025-01-15 has only 1,321,741 rows
  (outage), so 2025-01-16 is used.
- **Expected output:** 2 series x 28 samples, 48,034,428 values per series,
  384,275,424 bytes per series, 768,550,848 bytes total. That is under the
  1 GB cap. If CHANNEL4 is dropped, the total is 384 MB.
- **Download:** 28 files, 2,161,756,800 bytes. Files are kept after the build;
  downloads plus samples come to about 2.9 GB, under the 5 GB driver cap.

## Homogeneity and scope

The recipe covers one instrument, one product (lev2 `std`, nominal unit), one
unit, one 50 ms cadence, and one calibration software version on every
selected file.

- **10 ms era excluded:** 2010 commissioning days run at 10 ms
  (2010-03-15 has about 8.6M rows), so selection starts in 2011.
- **Row bounds:** the 50 ms lattice allows at most 86400/0.05 = 1,728,000 rows
  per day. Each file must have 1,500,000 to 1,728,000 rows, and 90% or more of
  its TIME steps must be 50 ms.
- **Recent files excluded:** 2026-12-20 (written 2026-12-24) has 1,965,701
  rows, which this bound rejects. Selection also ends at 2026-10 to avoid
  files that are still being rewritten.
- **Calibration generations:** files up to 2020-07 were reprocessed in July
  2020 (FITS `DATE` 2020-07-05..23). Later files were written once, about two
  days after observation. Both carry the same `ALGOR_V`. None has
  HISTORY/COMMENT/CALVER cards (the index records the `history_cards` list,
  empty, plus `algor_v` and `fits_date` per sample). The decoder rejects any
  other `ALGOR_V`. A remaining caveat: the post-2020 files are the operational
  processing of that same software version, not a later bulk reprocessing.

## Conversion

1. Locate both headers by scanning 80-byte cards for `END` within 2880-byte
   blocks. The offset is never hardcoded. The self-test uses a two-block
   primary header so the table starts at byte 8640.
2. Assert the file identity:
   - primary header: `TELESCOP PROBA2`, `INSTRUME LYRA`, `LEVEL 2`,
     `OBS_MODE standard`, `ALGOR_V`, `FILENAME`, `DATE-OBS`;
   - BINTABLE: `EXTNAME 'IRRAD LEVEL 2'`, `NAXIS1 45`, `TFIELDS 6`, no
     TSCAL/TZERO;
   - every column's TTYPE, TFORM, TUNIT and derived byte offset;
   - exact file length (a single table, zero-padded).
3. Gather the 8-byte big-endian cell of each row (CHANNEL2 at byte 16,
   CHANNEL4 at byte 32) and reverse its bytes. This is a pure byte operation
   with no float re-rounding, so NaN payloads would survive.
4. Write `samples/<id>/<series>/YYYYMMDD.f64`.

## Missing values

Every row is kept with its native bits, so a sample has exactly `NAXIS2`
values. Occultation and outage periods are absent rows in the product, not
fill values, so time gaps are not padded. In a 100,000-row probe of
2011-01-15 every TIME step was 50 ms and no value was NaN.

- **Counting:** any NaN/Inf is preserved and counted in the index
  (`nan_count`, `inf_count`, `nonfinite_count`). `min`/`max` cover finite
  stored float64 values only.
- **Sample policy**, applied identically by build and verify, per channel:
  drop a (day, channel) sample if more than 20% of its values are non-finite,
  if it has fewer than 1,000 distinct finite values, or if one 64-bit pattern
  holds 80% or more of its rows. Drops are listed in
  `filtered/<id>/ingest_stats.json`.
- **WARNING column:** its codes are summarized per day in the index
  (`warning_code_counts`, top 10) as auxiliary metadata only.

## Scripts

- `discover.sh` resolves the selection and writes `files.tsv`. It is metadata
  only: HEAD plus an 8,640-byte header range per candidate. For each file it
  records size, Last-Modified, NAXIS2, ALGOR_V and FITS DATE.
- `download.sh` runs the self-test, a one-byte liveness GET, and serial
  resumable curl into `.part` files (`-C -`, `--speed-limit 1024
  --speed-time 120`, `--retry 10`, no `--max-time`). A file is promoted only
  at its pinned size. Every file is then fully validated, and observed
  SHA-256 values go to `downloads/<id>/observed_sha256.tsv`. The hashes from
  the first full fetch (2026-12-24) are pinned in the `sha256` column of
  `files.tsv`, so later re-runs and builds reject a changed file.
- `build.sh` runs `scripts/lyra.py build` and writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_lyra.py`, which does not import `lyra.py`.
  It re-decodes every file with its own block scanner, TFORM offset
  derivation and per-row `struct '>Q' -> '<Q'` swap, then:
  - byte-compares every sample;
  - re-applies the sample policy;
  - checks index fields, the SHA-256 of each sample, duplicate and constant
    samples, manifest counts and the 1 GB cap.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/<id>/`.

## Realized build (2026-12-24)

- Download: 28 files, 2,161,756,800 bytes, every size and layout check passed.
  The SHA-256 hashes are now pinned in `files.tsv`.
- Output: 2 series x 28 samples, 48,034,428 values per series,
  768,550,848 bytes total. No sample was dropped, and there were 0 NaN/Inf.
- Per-day stats:
  - TIME steps of exactly 50 ms: 99.89-99.98% of steps.
  - CH2 distinct finite values: 99.3-100% of rows; CH2 range 0.6877-0.7239 W/m**2.
  - CH4 range 6.7e-4 to 1.6e-3 W/m**2, almost every value distinct.
  - Mode share at most 6e-6 in both series.
- WARNING column (auxiliary, not emitted): on 27 of the 28 days, about 99.5% of
  rows carry code `30000` and about 0.5% carry `40000`. On 2020-05-15, 99.9%
  carry `10000` instead. The values that day lie in the same range and have the
  same statistics as the neighbouring days, so the day is kept. The recipe does
  not interpret the codes.
- `tools/autocollect/strict_v2.py gate`:
  - Verdict STRONG: no `redundant_series`, no sibling clones, no fill or
    interleave warnings.
  - CH2: best_bf 3.18; the nearest family by fdist is
    `llnl_last_lassen_job_node_infiniband_traffic_u64:ib_rx_u64`.
  - CH4: best_bf 1.73; the nearest family by fdist is
    `tr_ood:mdpl2_dm_particle_x_f64`.
  - Production gaps: CH2 -14.9%, CH4 -11.35%. All four clone criteria fail
    against every reference.

## License and attribution

PROBA2 SWAP/LYRA open data policy
(<https://proba2.sidc.be/data/termsOfUse>, fetched 2026-12-24): "The SWAP and
LYRA instruments follow an open data policy which means that you can freely use
the SWAP and LYRA data." The LYRA team asks external users to cite the
instrument papers, state the calibration software version, and include the
following acknowledgement:

> LYRA is a project of the Centre Spatial de Liege, the
> Physikalisch-Meteorologisches Observatorium Davos and the Royal Observatory of
> Belgium funded by the Belgian Federal Science Policy Office (BELSPO) and by the
> Swiss Bundesamt für Bildung und Wissenschaft.

This is a policy grant with attribution requests, not a named CC license.

- Hochedez, J.-F. et al. 2006, *Advances in Space Research* 37(2), 303-312.
- Dominique, M. et al. 2013, "The LYRA Instrument Onboard PROBA2: Description
  and In-Flight Performance", *Solar Physics* 286(1), 21-42.
- Calibration software: LYRA `ALGOR_V = 'EDG=2.1  BSDG=1.0'`, Level-2 standard.

## Novelty

The scout's `novelty.py --terms lyra proba2` found no recipe, registry,
ledger or downstream match. The only `sidc.be` recipe is
`silso_sunspot_activity_indices_f32`, a different SIDC product (sunspot
indices). The closest measurement type, `solar_euv_irradiance`, exists only at
32 bits (`sdo_eve_esp_l1_ch30_heii_irradiance_f32`: a different instrument,
band and width, and a quantized float32 lattice). This recipe is a new source
at 64 bits. Breadth is still to be decided on bytes by the Strict v2 gate.
