# MMS-1 FEEPS burst L2 electron count rates (Phase 1, v7.1.1), float64

Energetic-electron count rates (counts/s) from the Fly's Eye Energetic Particle
Spectrometer (FEEPS) on NASA's Magnetospheric Multiscale spacecraft 1, from the
Level-2 burst-mode electron product. Each sample holds one burst CDF: the 18
electron eyes (top and bottom, sensors 1-5 and 9-12) × kept records (~0.302 s
accumulations) × 16 energy channels (~50-570 keV), stored as native
little-endian IEEE-754 float64, unchanged from the source.

- Source: NASA SPDF/CDAWeb,
  `https://cdaweb.gsfc.nasa.gov/pub/data/mms/mms1/feeps/brst/l2/electron/YYYY/MM/`
- License: CC0-1.0. Evidence: DataCite record
  [10.48322/9h93-nj07](https://doi.org/10.48322/9h93-nj07), whose `rightsList`
  is `cc0-1.0`, and the NASA Science Data license page
  (https://science.data.nasa.gov/about/license): "data that is provided from a
  NASA-led mission ... are licensed as Creative Commons Zero". `download.sh`
  re-fetches and checks both.
- Scope: 234 pinned files, one per UTC day: the first burst of each day whose
  only version is v7.1.1, from 2015-09-01 to 2016-04-30 (MMS Phase 1). That is
  863,952,614 bytes of download. Bursts with ≥ 80% exact zeros are skipped.
- Realized output (build of 2026-12-25): 123 samples of 234 files,
  133,933,824 bytes, 16,741,728 float64 values. Median 114,048 values per
  sample; samples range from 230,400 to 4,419,072 bytes. 111 files were
  skipped: 106 for ≥ 80% zeros and 5 for fewer than 100 records. That is 47%,
  more than the roughly 25% seen in the first 75 files, because many Mar-Apr
  2016 dayside bursts sit at 81-93% zeros. The pooled zero share of the kept
  values is 0.599. Per-sample zero fractions run from 0.09 to 0.797, and are
  listed in the index. Three records were dropped as `count_rate_invalid`
  (a negative or non-finite value), and there were no fills. 126 nonzero
  values in total are exactly representable as float32. Kept samples per
  month: 2015-09 21, 10 19, 11 18, 12 15; 2016-01 3, 02 8, 03 21, 04 18.
  January and February 2016 are thin because most of those bursts are
  zero-dominated. The per-sample smallest nonzero value is usually 3.3133 or
  3.3077 s^-1. A few bursts instead show 3.1941, 3.2799 or 3.2909 s^-1,
  presumably slightly longer accumulations.

## Why Phase 1 only

The probes found two regimes:

| period | zeros per burst | distinct values per burst | smallest level c (1/accumulation) |
|---|---|---|---|
| 2015-09 .. 2016-04 (6 probes) | 42-56% (2 of 6 ≥ 80%) | 2,800-15,500 | 3.3133 / 3.3077 s^-1 |
| 2016-06 .. 2020 (12 probes) | 71-93% (10 of 12 ≥ 80%) | 170-630 | 3.2526 / 3.2580 s^-1 |

After mid-2016 several eyes are flagged dead (quality indicator 3, all-zero
blocks), and most channels read zero in the burst intervals. Mixing the two
regimes would join two different compression regimes. It would also trip the
fill warning (one value ≥ 80%). The recipe therefore pins the Phase-1 window
and a single file version, v7.1.1.

## Value structure

Each value is the counts of one channel in one accumulation divided by the
accumulation time, with the ground pipeline's per-value corrections applied.
The smallest nonzero level is c = 1/accumulation time (3.3133 s^-1 on
2015-09-01, 3.3077 s^-1 from mid-September 2015). Higher levels are k × c
times small correction factors, for example 3.3133, 3.3189, 3.3302, 6.6266 and
9.9398. The values therefore **do not** form one clean k × c lattice, contrary
to the scouting card. In probes no nonzero value is float32-exact. Exact 0.0
means no counts. Maxima reach about 2 × 10^5 counts/s.

## Sample layout

`samples/<id>/feeps_electron_count_rate_f64/mms1_feeps_brst_l2_electron_<start>_v7.1.1_count_rate.f64le`

The layout is C order `[sensor 18][record][channel 16]`. Sensors follow the
stored variable order: top 1, 2, 3, 4, 5, 9, 10, 11, 12, then bottom 1, 2, 3,
4, 5, 9, 10, 11, 12. This is one homogeneous series: a single quantity, unit
and instrument type. The 18 eyes are not emitted as 18 sibling series. Eyes
that read zero throughout a burst stay in place, so the layout is fixed. For
example, bottom eye 1 reads zero from about 2015-11.

## Policies

- Record drop, applied identically by build and verify: a record is removed
  from all 18 blocks if its epoch is fill, if any of its 288 values is FILLVAL
  -1e31, or if any value is NaN, infinite or negative. No probe had any.
- Burst skip: fewer than 100 kept records, ≥ 80% exact zeros, or fewer than
  100 distinct values. Each skipped burst is listed with its reason in
  `filtered/<id>/ingest_stats.json`.
- Quality indicators are reported per sample (a histogram over kept records)
  but are not used for filtering.

## Integrity

`sources.tsv` (pinned by SHA-256 in `download.sh`) lists each file's start
time, mirror key, size and HelioCloud S3 ETag. The ETag is the MD5, or an
MD5-of-MD5s over 8 MiB parts, and it was confirmed equal to the CDAWeb bytes.
The CDAWeb month `SHA1SUM` files are stale (they list superseded v5.5.1 names)
and are not used. Each CDF also carries the CDF MD5 trailer, which download,
build and verify all check. `discover.sh` regenerates `sources.tsv` from the
mirror listing; it is a maintenance step only.

## Files

- `download.sh`: fetches the license evidence and the 234 CDFs. Downloads are
  resumable and use `--speed-limit`/`--speed-time` stall guards. Each file's
  size, ETag, MD5 trailer, identity and schema are validated.
- `build.sh`: runs the self-test, then `scripts/feeps.py build`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`, an
  independent CDF walk that re-derives every sample and checks the index,
  the skip list and the manifest totals.
- `scripts/cdf3.py`: the repository's pure-stdlib CDF v3 reader, copied from
  the BARREL recipe. Its one change is latin-1 attribute strings.
- `scripts/selftest.py`: synthetic FEEPS-shaped CDFs with an MD5 trailer,
  mixed VVR/CVVR leaves and a nested VXR. It checks both decode paths
  byte-exact, the drop and skip rules, rejections, and the ETag check.

## Nearest existing families

- `cdaweb_mms1_hpca_brst_hplus_flux_f64`: same spacecraft, but HPCA ion
  differential flux, a different instrument and quantity.
- `spdf_mms1_fpi_des_fast_dist_f32`: FPI electron distribution function, at
  32-bit.
- `imap_codice_l1b_lo_start_a_singles_rate_f64`,
  `cdaweb_rbspa_rbspice_tofxe_proton_flux_f64` and
  `cdaweb_reach_iridium_dosimeter_dose_rate_f64` are the other
  count-rate/flux f64 families. None is FEEPS, and similarity on the bytes is
  left to the Strict v2 gate.
