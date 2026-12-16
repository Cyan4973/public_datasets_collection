# Cloudnet Jülich target classification, uint8

Daily time × height atmospheric target-classification matrices from the
ACTRIS Cloudnet data portal, for the Jülich Observatory for Cloud Evolution
(JOYCE, Germany). Each sample is the full `target_classification`
variable of one daily Cloudnet `classification` product file. It is the
CloudnetPy synergy classification of each 30 s × ~36 m pixel, given as one of
11 documented codes:

| code | meaning |
| --- | --- |
| 0 | clear sky |
| 1 | cloud liquid droplets only |
| 2 | drizzle or rain |
| 3 | drizzle or rain with cloud liquid droplets |
| 4 | ice particles |
| 5 | ice with supercooled liquid droplets |
| 6 | melting ice particles |
| 7 | melting ice with cloud liquid droplets |
| 8 | aerosol particles (no cloud or precipitation) |
| 9 | insects (no cloud or precipitation) |
| 10 | aerosol with insects |

CloudnetPy writes the codes as little-endian int32. The recipe emits them
as uint8 with no other change, after checking that every value is 0..10.

- **Inputs, identical on every kept day:** METEK MIRA-35 cloud radar,
  Lufft CHM15k ceilometer, RPG HATPRO radiometer, OTT Parsivel2 disdrometer
  and ECMWF IFS model. The instrument PIDs are pinned from each file's
  `source_instrument_pids`.
- **Software:** CloudnetPy 1.96.5 and cloudnet-processing 2.65.8 on every
  kept file (reprocessed on 2026-09-25).
- **Scope:** every day from 2021-01-01 to 2021-11-16 (318 days). There are
  363 classification files for 2021; 2021-06-03 and 2021-06-15 have none
  upstream. The 43 files from 2021-11-17 to 2021-12-31 are excluded because
  the configuration changed:
  - From 2021-11-17 the MIRA-35 range was extended to 445 gates (up to
    16,228 m). The first 413 gates match the pinned grid byte for byte, but
    the grid is different. This was found when the first download attempt
    rejected 2021-11-17. December files on the new grid also have only
    0.18-0.27 coverage.
  - 2021-11-19..22 were also processed with the co-located RPG-FMCW-94
    radar, which has its own grid (1055 gates of ~6 m up to 12.1 km) and
    processing path.
- **Grid:** 413 height gates from 254.9 m to 15,077 m above mean sea level,
  ~35.98 m apart. The height axis is byte-identical in every file; its
  SHA-256 is pinned. Profiles are on a 30 s grid. Slots without data are
  left out by CloudnetPy, so the number of rows N equals
  round(coverage × 2880), where coverage is the value from the files API.
  N ranges from 357 (2021-02-11) to 2825 rows (of at most 2880).
- **Expected volume:** 70,746,559 download bytes. The output is 318
  samples, 805,329 profiles, 332,600,877 uint8 values (= bytes); the median
  sample is about 1.16 M values.
- **License:** CC BY 4.0. docs.cloudnet.fmi.fi, section "License":
  "Cloudnet data is licensed under a Creative Commons Attribution 4.0
  international licence." Keep the Cloudnet/ACTRIS/JOYCE attribution and the
  per-file PIDs.

## Files

| file | role |
| --- | --- |
| `sources.tsv` | the 318 pinned files: date, uuid, filename, size, sha256, coverage, categorize uuid, radar-file uuid (itself pinned by SHA-256 in `scripts/classif.py`) |
| `discover.sh` | documents how `sources.tsv` was selected: classification listing → per-file record → categorize record → radar instrument (authoring only) |
| `download.sh` | files-API listing check, then whole-file fetch with size, SHA-256 and decode validation |
| `build.sh` | decodes `target_classification` and writes samples + `samples.jsonl` (local files only) |
| `verify.sh` | independent re-decode with different chunk-walk, inflate and extraction code, then byte comparison and code-count, index and manifest checks |
| `scripts/h5lite.py` | pure-stdlib HDF5 reader, copied unchanged from the accepted `cloudnet_lindenberg_chm15k_beta_raw_f32` recipe |
| `scripts/classif.py` | product validation, decode, build, verify |
| `scripts/selftest_classif.py` | synthetic HDF5 round trip and negative cases |

## Download notes

The Cloudnet download endpoint ignores HTTP `Range`, so files are fetched
whole into a fresh `.part` file. A `.part` file is kept only if its size,
SHA-256 and full decode all pass, and each file gets up to 4 tries. Files
that already passed validation are kept on re-runs. A single files-API
listing request checks every pin and serves as the liveness check. If
Cloudnet reprocesses a day, the new version gets a new uuid and the old
record disappears from the listing, so `check-listing` fails loudly. The
files are small (78 KB to 0.3 MB).

## Material and homogeneity

The family covers one site, 2021-01-01..2021-11-16, one instrument set,
one CloudnetPy version and one height grid. Two co-located radars ran at
Jülich in 2021. Cloudnet used the MIRA-35 for every day except 2021-11-19..22,
which used the RPG-FMCW-94. `discover.sh` traces each classification file
to its categorize file and from there to the radar file, keeping only the
MIRA-35 days. It then applies the 2021-11-17 grid-change cutoff. At build time, each file's `source`, `source_instrument_pids`
and `source_file_uuids` global attributes and its height grid are checked
against the pins.

Clear sky (code 0) dominates: 80.49% of all realized pixels (per day
41.1%..95.0%, median 82.6%; no day reaches 99%). This
is the true state of a 15 km column, not fill or padding. Every day of the
single-grid period is taken, with no selection by weather or coverage. The remaining pixels are
ice (4) 9.77%, aerosol with insects (10) 3.08%, aerosol (8) 2.83%,
drizzle or rain (2) 1.55%, insects (9) 0.85%, drizzle with liquid (3) 0.53%,
supercooled liquid with ice (5) 0.35%, liquid droplets (1) 0.34%, melting
ice (6) 0.18% and melting ice with liquid (7) 0.02%.

## Missing values

- **Missing profiles:** these are absent from the source time axis, and no
  rows are synthesized. The row count must equal round(coverage × 2880), and
  the largest gap is recorded per sample.
- **Fill and invalid values:** the variable's `_FillValue` (-2147483647) and
  any value outside 0..10 are fatal. They are never remapped to a code. None
  occurred in the probed files.
- **Degenerate samples:** a sample with fewer than two distinct codes is
  rejected, and duplicate samples are rejected. At family level, verify
  requires at least 6 distinct codes and no code at or above 99.9%.

## Checks

- Every chunk must be present exactly once, aligned, with filter mask 0,
  and must inflate to the full chunk size. The probed files store each
  variable as a single chunk.
- Build unshuffles the bytes and narrows int32 to uint8. Verify reads
  byte-lane 0 of the shuffled chunk and requires lanes 1..3 to be all zero,
  which proves every value is in 0..255. It then checks max ≤ 10 and
  compares the bytes with the build output.
