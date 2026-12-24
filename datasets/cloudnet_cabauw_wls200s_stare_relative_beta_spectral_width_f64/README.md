# Cloudnet Cabauw Vaisala WindCube WLS200S: vertical-stare relative_beta and Doppler spectrum width (float64)

Raw 10-minute vertical-stare NetCDF4/HDF5 files
(`WLS200s-218_<date>_<HH-MM-SS>_fixed_<seq>_75m_200s.nc`) of the single KNMI
Vaisala WindCube WLS200S 1.54 um pulsed coherent Doppler lidar at Cabauw/CESAR,
Netherlands (Cloudnet site `cabauw`, instrument
`dca88604-798e-4647-a44d-ec61ea412301`, serial 218), archived by ACTRIS
Cloudnet. Each file holds one sweep group `Sweep_<n>-1` with about 600
vertical rays (1 s accumulation) x 194 range gates (centres 150 m, 200 m, then
225-14,550 m in 75 m steps; scan file
`STARE_75m_1000ms_150m_including_200m_10min`, resolution file `75m_200s`).

Two primary float64 series, one sample per file each, in native ray-major
order (rays x 194 gates):

| series | source variable | content |
|---|---|---|
| `wls200s_stare_relative_beta_f64` | `Sweep_<n>-1/relative_beta` `<f8` | relative attenuated backscatter coefficient, m-1 sr-1, absolute 1e-9 decimal rounding |
| `wls200s_stare_doppler_spectrum_width_f64` | `Sweep_<n>-1/doppler_spectrum_width` `<f8` | Doppler spectrum FWHM, m/s, 0.01 lattice clipped to [0.16, 2.92] |

Scope: one file per day, 2026-07-03..2026-12-20 except 2026-12-18 (170 files), all inside one
relative_beta calibration epoch (see "Calibration epochs" below).

Not emitted: `cnr` (0.01 dB decimals; relative_beta is processed from it, so
it is a sibling of the same signal; read only for the calibration check),
`radial_wind_speed` and its confidence
index/status, `doppler_spectrum_mean_error`, the instrumental-function
scalars and all ray/gate coordinates.

## License

Cloudnet documentation (https://docs.cloudnet.fmi.fi/, section "License"):
"Cloudnet data is licensed under a Creative Commons Attribution 4.0
international licence." (re-checked 2026-12-23). This is portal-wide and is
the same basis as the accepted raw-file recipes
`cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`,
`cloudnet_lindenberg_ld40_spf_backscatter_u16` and
`cloudnet_lindenberg_chm15k_beta_raw_f32`. Attribution: ACTRIS Cloudnet,
KNMI (Cabauw/CESAR), instrument PID
https://hdl.handle.net/21.12132/3.dca88604798e4647.

## Selection (pinned in `sources.tsv`, produced by `discover.sh`)

- The raw-files API ignores HTTP Range and `limit`; an unfiltered listing is
  about 314 MB. Discovery therefore asks only for one site + instrument + date:
  `GET /api/raw-files?instrument=wls200s&site=cabauw&date=YYYY-MM-DD`
  (about 230 KB each, 171 requests, 2026-12-23).
- Era: the `fixed_*_75m_200s` stare configuration exists since 2025-03-18,
  but only the current calibration epoch is kept. Scan ids in the selection:
  99 (5 files, 2026-07-03..07), 114 (145), 120 (20, from 2026-11-30); about
  96 stare files/day plus 48 DBS.
- Slots: every day from 2026-07-03 to 2026-12-20 (171 slots; 170 pinned, see below).
- Per slot: the first file with time >= 12:00:00 UTC that matches the
  filename pattern, instrument uuid/serial, site `cabauw`, `measurementDate`
  equal to the filename date, a unique filename, and size >= 5,000,000 bytes.
  The size rule excludes stubs and interrupted files: on the slot days 3
  such files at or after 12:00 were passed over, all on 2026-11-30
  (434,296 B at 12:00:02, 1,679,196 B at 12:13:36, 2,055,586 B at 12:16:35).
- One slot is skipped: 2026-12-18. Its first eligible file
  (`WLS200s-218_2026-12-18_12-00-05_fixed_120_75m_200s.nc`, md5-correct) has
  ray index 300 NaN at all 194 gates in both relative_beta and spectral width,
  found by the download-time value check. It is listed in `EXCLUDED_FILES` in
  `scripts/wls.py`; the slot is skipped (no fall-through to a later file, so
  the selection rule stays "first file at or after 12:00"). 169 picks start
  between 12:00:01 and 12:10; one (2026-11-30) starts at 12:30:02.
- Excluded by the pattern: DBS/PPI/RHI scans, environmental CSV files, the
  2024 `_75m`/`_100m` configurations and the Payerne WLS200S-197.
- Download: 170 files, 995,814,780 bytes (5,857,734 each), plus 170 small
  per-uuid API records. Files of earlier, no longer pinned selections are
  deleted from `nc/`, `meta/` and `rejected/` at the start of each run, and
  the final count covers pinned filenames only. The endpoint ignores Range, so files are
  fetched whole. A leftover `.part` file gets one `curl -C -` try. If that is
  refused or fails, the `.part` is deleted and the fetch restarts from byte 0.

The source offers about 96 stare files a day. One file a day gives 170
samples per series, 158,304,000 bytes per series (931,200 bytes per 600-ray
sample). Build checks the manifest totals against the realized output.

## Calibration epochs (why only 2026-07-03 onwards)

relative_beta is not an independent measurement. The WindCube server
computes it from the CNR as `K(settings) x f(range) x CNR_linear`, and the
factor K depends on the instrument settings (`settings_id`). The median over
rays of `relative_beta / 10**(cnr/10)` at gate index 180 (K180) took 10
distinct values between 2025-03 and 2026-06, from 1.46e-5 to 1.98e-3 (136x).
For example, 2026-06-23 (settings_id 95) has K180 1.98e-3, and 2026-06-28
(settings_id 99) has 1.46e-5. The CNR noise floor stays at about -30 dB in
every file, and relative_beta is stored on an absolute 1e-9 lattice. So K
decides how many digits each noise-floor value carries. An earlier version of
this recipe sampled every 5th day from 2025-03-20 and mixed these epochs. Its
per-sample value entropy split into regimes that did not overlap: 4.97-7.55
bits in low-K files and 8.30-11.95 bits in high-K files, with median zlib
ratios of 5.75 and 3.16. That made several tick-lattice regimes in one
family.

The recipe therefore keeps only the current epoch. Every file from
2026-07-03 onwards that was inspected (settings_id 102-112, scan ids 99, 114
and 120) has K180 in 6.727e-5..6.734e-5 and K100 in 5.681e-5..5.690e-5. The
build and verify decoders both enforce this on every file: K180 must lie in
[6.60e-5, 6.86e-5] and K100 in [5.58e-5, 5.80e-5]. Applied to the 129 files of
the earlier selection, the check rejected all 94 files before 2026-07-03 and
accepted all 35 from 2026-07-03 onwards. Realized K180 over the 170 files:
6.7255e-5..6.7348e-5. Spectral width does not depend on K, but it is taken from the same
files so that both series cover the same records.

## Validation (download, build and verify)

- Transport: size and MD5 must equal the pin.
- Structure: every file goes through the pure-stdlib HDF5 reader
  `scripts/h5lite.py`, copied unchanged from
  `datasets/cloudnet_juelich_target_classification_u8/scripts/`. It checks
  the superblock v2 and every checksummed metadata block (lookup3).
- Header pins, checked on every file:
  - exactly one `Sweep_*` group;
  - root attributes: `instrument_name` = `WLS200s-218`, `scan_id` equal to
    the filename seq, `scan_file_name` starting with `STARE_75m`;
  - group attribute `res_file_name` = `75m_200s`;
  - `range`: int32[194], strictly increasing;
  - `range_gate_length` = 75.0 and `ray_accumulation_time` = 1000 ms;
  - every `elevation` between 89.5 and 90.5 deg.
- Primary arrays: little-endian IEEE float64, shape [rays, 194] with rays
  equal to the elevation count and >= 100, data layout v3 class 1
  (contiguous), no filter pipeline, storage size rays x 194 x 8. The ray
  count is taken from each file and is not hard-coded.
- Calibration epoch, on every file: `Sweep_*/cnr` must be contiguous,
  unfiltered, little-endian float64 of the same [rays, 194] shape. At gate
  index 180 and 100, the median over rays (beta > 0, finite cnr, at least 50
  rays) of `relative_beta / 10**(cnr/10)` must lie in [6.60e-5, 6.86e-5] and
  [5.58e-5, 5.80e-5]. K180 and K100 are recorded per file in
  `ingest_stats.json` and in every index row (`calibration_k180`,
  `calibration_k100`).
- Values, on every file (the declared `_FillValue` is NaN):
  - any NaN or inf is fatal;
  - relative_beta must be >= 0 (no negatives, no -0.0) and lie on the 1e-9
    decimal lattice. Exact +0.0 values are kept: they are the source's own
    rounding of beta < 5e-10 to the 1e-9 lattice (realized: 14 of 170 samples contain any, at most 2 values per
    sample). The share of
    zeros must stay below 5%;
  - spectral width must be in (0, 10] and lie on the 0.01 lattice.
- Degeneracy (same rules in build and verify):
  - relative_beta needs >= 40 distinct values and a mode share < 0.50
    (realized: 204-8,622 distinct, median 2,655; mode share 0.012-0.035);
  - width needs >= 50 distinct values and a mode share < 0.80;
  - samples must be non-constant and no two samples may be identical.
- `download.sh` moves a file that matches its MD5 but fails these checks
  (including the calibration-epoch check) to
  `rejected/`, keeps going, and exits non-zero at the end. The selection then
  has to be re-pinned; regimes are never mixed silently. On the next run a
  `rejected/` file that still matches its MD5 is moved back and re-checked
  instead of being fetched again.
- Verify uses a second decode path:
  - links come from the creation-order index (build uses the name index);
  - dataspace, datatype and layout are read from the raw message list;
  - values are unpacked with `struct` (build uses `array`);
  - the lattice test is integer-quantum, `round(x*q)/q == x` (build uses
    decimal formatting);
  - K uses `statistics.median` and `math.pow` (build uses its own sorted
    median and `**`), and must match the index value to 1e-9 relative.

  It compares bytes, then re-checks the policy on the stored values, the
  index rows and the manifest totals.
- `scripts/wls.py selftest` writes synthetic HDF5 files: 1 positive case and
  28 negative cases. The positive case includes ~0.1% exact zeros in beta. The negatives are wrong gate count, resolution file,
  scan id, elevation and accumulation time; a filtered, chunked or
  big-endian primary array; NaN, negative, -0.0, zero-heavy (10%) or off-lattice beta; off-lattice or
  constant width; too few rays; K above, below and just outside the epoch
  band; a missing cnr dataset; a corrupted object-header checksum; four
  verify-side value checks (off-lattice, negative, -0.0, zero-heavy beta);
  and three verify-side out-of-band K checks. The synthetic cnr is built
  from beta with a chosen K per gate.

## Conversion and width honesty

The contiguous storage of each dataset is copied byte for byte. It is
already little-endian IEEE-754 binary64 in ray-major order, so no value is
parsed, rounded or rescaled. Index min/max come from the stored values.

64 bits is the source's native storage. The values are decimals: beta on a
1e-9 absolute quantum, width on 0.01. They are not float32-exact (0 of 5,500
distinct beta values and 11 of 276 width values on the 2026-06-15 probe), so
a float32 cast would change them. The information content is a decimal
lattice inside float64, not 53-bit mantissas.

## Novelty and early Strict v2 probe

- No WindCube/Vaisala Doppler lidar recipe exists in `datasets/`,
  `staging/` or the registry. The nearest local relative is
  `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`, which comes
  from a different vendor and format and carries different quantities
  (velocity and SNR+1 from ASCII .hpl). The existing
  `atmospheric_lidar_backscatter` families (CL51, CHM15k, LD40, miniMPL)
  are all 16- or 32-bit.
- Early Strict v2 run (`zlsim.py gate`) on samples from only two probe files
  (2025-04-20 12:00 and 2026-06-15 12:00; neither is a slot date): verdict OK,
  no redundant series, no sibling clones, no fill warnings.
  - relative_beta: best_bf 8.72, gap -0.45%. The nearest family is
    `usgs_nwis_water_temperature_daily` (fdist 0.238).
  - spectral width: best_bf 10.13, gap -0.02%. The nearest family is
    `usgs_nwis_dissolved_oxygen_daily` (fdist 0.225).
  Spectral width is low-cardinality: 276 levels, with 21% and 15% of the
  values at the two clip values. If the full-build gate flags it, it should
  be dropped and relative_beta kept as the sole primary.
- Content caveat: on a clean-air day relative_beta is mostly 1-2 significant
  digits (2025-04-20: 278 distinct values, max 5.7e-7). Cloud and aerosol
  days reach 5,500 distinct values and 6 significant digits.

## Layout

- `discover.sh`: authoring-time selection (writes `sources.tsv`).
- `sources.tsv`: slot, uuid, filename, size, md5, seq. Its sha256 is pinned
  in `scripts/wls.py`.
- `download.sh`: checks the per-file API records, then fetches whole files
  with size, MD5 and decode validation into
  `$DATA_DIR/downloads/<id>/{meta,nc}/`.
- `build.sh`: writes `$DATA_DIR/samples/<id>/<series>/<file stem>.f64`, the
  index `$DATA_DIR/index/<id>/samples.jsonl` and
  `$DATA_DIR/filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation.
- Logs go to `$DATA_DIR/logs/<id>/`.
