# KGS 2021-2025 LAS archives: wireline natural gamma-ray curves, float32

This recipe collects natural gamma-ray (GR) borehole log curves from the
Kansas Geological Survey (KGS) yearly archives of digital well logs received
in 2021, 2022, 2023, 2024 and 2025 (every complete flat yearly archive).
Each sample is the GR curve of one LAS 2.0 file, which is one logging run of
one well. The values are in API gamma-ray units, sampled every 0.5 ft of
measured depth, and stored as little-endian IEEE-754 float32.

Only the GR column is emitted. The other curves in the same files
(resistivity, neutron and density porosity, SP, caliper, depth) are separate
quantities and would be separate families.

## Source

- Index page: <https://www.kgs.ku.edu/PRS/Scans/Log_Summary/index.html>
- Archives: `https://www.kgs.ku.edu/PRS/Scans/Log_Summary/<year>.zip`, one
  per year of receipt. All five are flat ZIPs of `.las` members (no nested
  ZIPs):

| year | bytes | Last-Modified (HTTP) | members | uncompressed bytes | CD offset | non-LAS members |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 2021 | 339,071,464 | 2022-01-03 16:53:17 GMT | 592 | 1,411,981,555 | 339,021,714 | 5 |
| 2022 | 151,953,616 | 2022-12-29 22:49:42 GMT | 264 | 606,020,948 | 151,931,418 | 1 |
| 2023 | 339,959,999 | 2024-01-08 18:28:52 GMT | 708 | 1,409,895,691 | 339,900,505 | 22 |
| 2024 | 852,819,087 | 2025-01-03 20:45:49 GMT | 3,810 | 5,221,929,708 | 852,499,025 | 2 |
| 2025 | 638,335,984 | 2026-10-01 16:47:44 GMT | 2,715 | 3,666,170,190 | 638,107,902 | 2 |

  Total download: 2,322,140,150 bytes.
- KGS publishes no checksum. Before download, this recipe pins, for each
  archive, the exact size, the member count and the SHA-256 of the bytes from
  the central-directory (CD) offset to EOF, read by range request
  (`scripts/probe_archives.py`). These bytes fix every member name, size and
  CRC-32. `download.sh` then decompresses every member and checks its CRC-32
  and size, so the content is pinned member by member. The whole-file
  SHA-256 of 2024 (`5b85331e0fbf3ce8621cee95a08eeb9f3df93527de0eb37949a234015efaf4b2`,
  recorded from its first complete download) is also checked. The whole-file SHA-256 of
  the other years was recorded from the 2026-11-30 download, after its CD-tail
  and per-member CRC checks passed, and is pinned too (`download.sh` and the
  manifest `sha256` fields). The CD pins are repeated in
  `manifest.toml` (`central_directory_offset`, `central_directory_sha256`),
  and `verify.sh` re-checks size and CD hash before reading each archive.
- Source quirk: some members carry a `.las` name but are not LAS text as
  published (their CRC-32 is valid). They are KGS `lib.blobber3.download():`
  86-byte error stubs (2 in 2021, 21 in 2023), HTML error pages (2022, 2023),
  three PDFs (2021), an all-zero file and a macOS AppleDouble file (2024), a
  quoted-CSV export and a binary blob (2025). `scripts/probe_archives.py`
  found them by inflating the first bytes of every member through
  multi-range requests (on 2024 it reproduced the two known members exactly).
  `download.sh` tolerates exactly these members by name per archive (any
  other member without a `~V` section in its first 4 KiB is fatal), and the
  build rejects them.
- Not used: `2026.zip` (partial, still growing), the pre-2021 yearly archives
  (nested per-well ZIPs), and `ks_las_files.zip` (multi-year bundle).

## License

KGS Terms of Use, <https://www.kgs.ku.edu/General/copyright.html> (page
dated "Updated July 2002"). Verbatim:

> Information presented on this website has been developed for public use and
> may be distributed or copied.
>
> The user is granted the right, without any fee or cost, to access, link to
> and use, publish, distribute, disseminate, transfer, or in any manner alter,
> modify, revise, copy, edit, or digitize this information. It is unlawful to
> falsely claim copyright or other rights in KGS material. The user must
> include an appropriate citation crediting the source of all or any portion
> of this website and its contents as follows:
>
> "The source of this material is the Kansas Geological Survey website at
> http://www.kgs.ku.edu/. All Rights Reserved."

Required citation: *The source of this material is the Kansas Geological
Survey website at http://www.kgs.ku.edu/. All Rights Reserved.*

The page also states that the name KGS may not be used to endorse products,
and that KGS keeps a non-exclusive right to use redistributed material.

The LAS files were acquired by wireline service companies for well operators
and submitted to KGS, which republishes them under the terms above. The
"All Rights Reserved" wording is part of the required citation string. The
grant just before it explicitly allows redistribution and modification.
`download.sh` fetches the terms page and fails if the grant sentence or the
citation is missing.

## Selection rules (homogeneity)

Header sampling of 200 random members of the 2024 archive (range requests,
recorded during authoring) showed three populations; the acceptance judge's
sampling of 160 headers from 2021-2023 and 2025 found the same populations in
different proportions:

| population | depth step | GR curve | typical service company | share |
| --- | --- | --- | --- | --- |
| shallow-well logs | 0.1 ft | `GAMMA.API-GR` | blank / R. Cornell | ~40% |
| cased-hole logs | 0.05 ft | `GR.` (no unit) or `GR.CPS` | Cornish Wireline | ~35% |
| open-hole wireline logs | 0.5 ft | `GR.GAPI` / `GR.API` | ELI, Gemini, Tucker, Midwest, Pioneer, Halliburton | ~25% |

Only the third population is kept. Within it, two groups write values on a
coarser lattice than the 0.0001 API of the other files, and both are excluded:

- Tucker Wireline writes GR with 2 decimals (0.01 API lattice). Only
  4-decimal files are kept. The build records the precision-by-service-company
  table of every file that passes the curve and step rules in
  `ingest_stats.json`, so the size of the excluded 2-decimal group is visible.
- Halliburton writes 4 decimals, but its GR values are integer counts times a
  per-file calibration factor. The sorted distinct values of each Halliburton
  curve are spaced by multiples of 0.0035-0.047 API (for example 1051725791:
  2,995 of 4,047 gaps are 0.0222-0.0223 API; 1051725854: gaps are multiples
  of 0.0035 API). Only 37-90% of their values are distinct (one 1,003-value curve:
  97.5%), against a median of 99.6% for the other companies. In the 2021-2025 build before this rule,
  all 70 curves whose most common gap (±0.0001) made up ≥ 13% of all gaps
  were Halliburton. The rule is on the `~W SRVC` name.

One more group was found only in the multi-year build: a 2025 batch
(members 1055936286-1055936369, plus 1055385237 in 2024) of historic logs
whose `DATE` field reads 1966-1998 (WELEX, Atlas, Schlumberger or blank
company, often a "COMPLETION DATE" template). These logs reached KGS decades
after logging, so they are retroactive digitizations of paper logs without a
NeuraLog/digitized marker. Their values show it, e.g. runs like 12.45, 12.45,
12.3, 12.3, 13.65 and fractions in 1/17ths (30.4706, 33.2941). They are excluded
by a log-date rule. No kept file has a parsed date before 2000.

Archives are processed in year order and members in name order within each
year. The rules are the same for every year. A file is kept only if all of
these hold (`scripts/kgs_las_gr.py`):

1. `~V VERS` is 2.x and `WRAP` is `NO` (LAS 3.0 and wrapped files are excluded).
2. The header text (everything before `~A`) has no `NeuraLog`, `digitiz*`
   or `raster` marker. Such files are curves digitized from raster images
   rather than native digital recordings.
3. `~W STEP` is ±0.5 with unit `F` or `FT`, and `~W NULL` is numeric.
4. Exactly one `~C` curve has the mnemonic `GR`, and its unit is `GAPI` or
   `API` (case-insensitive).
4a. `~W SRVC` does not contain `Halliburton` (case-insensitive): per-file
   count lattice, see above.
4b. No `~W` or `~P` line with mnemonic `DATE`, `DATE<n>`, `LDAT` or `LOGDATE`
   carries a year before 2000 (a 4-digit 19xx/20xx year, or else the
   two-digit year of an m/d/yy or m-d-yy date, read as 19yy when yy ≥ 30).
   Files without a parseable date are kept. Only 3 kept files have none
   (Osage, dated "6.13-21"). The other 1,564 kept files have dates from
   2004 to 2026: 73 from 2004-2009 (mostly a 2024 batch, 1055298xxx, of
   short Scientific Data Systems/blank logs with time-stamped acquisition
   dates such as "Wed Apr 21 17:42:20 2004") and 1,491 from 2010 or later.
5. Every `~A` row has one token per curve, and the first (depth) column
   advances by exactly STEP on every row.
6. Every non-NULL GR token is a fixed-point decimal with exactly 4 fraction
   digits.
7. No GR token is non-finite or a foreign sentinel (≤ -999 or ≥ 9999 other
   than the declared NULL).
8. After trimming the leading and trailing NULL runs, no NULL remains inside
   the curve. Files with interior gaps are excluded, not split.
9. At least 1,000 values remain, the curve is not constant, and no single
   value covers more than half of the samples (flat-lined curves).
10. The float32 array is not byte-identical to an array already kept from an
    earlier year, or from an earlier member name in the same year (duplicate
    submissions, also across years).
11. Near-duplicate pass over the survivors of rules 1-10 of all years:
    curves are taken longest first (ties: earlier year, then earlier member
    name), and a curve is dropped if it shares any non-constant run of 64
    identical consecutive float32 values with a curve already kept. On the
    2024 archive alone this removed 9 curves. Each was the same log
    resubmitted with a slightly different depth range, with 93-99% of the
    shorter curve's 64-value windows shared and no partial matches between
    different wells. Over 2021-2025 it removes 17 curves; no exact or near
    duplicate crosses years.

## Conversion

Each member is decoded as latin-1. Each `~A` row is split on whitespace, and
the GR token is converted with `float()` and packed as `'<f'`. Each output
file `samples/kgs_las_gamma_ray_f32/gr_gapi_f32/<year>_<kgs_las_id>.bin`
holds one curve in source row order (the year prefix keeps paths unique even
if a member name recurs in another archive). Index rows also record the
source archive year, the source member, the service company, the
NULL value, the trimmed counts, the start and end depth, min/max (from the
float32 round-trip) and SHA-256. Depth is kept only as metadata in the
index; there is no depth sample series.

## Verification

`verify.sh` does not import the build module. It reads the archive list and
pins from `manifest.toml`, checks each archive's size and CD SHA-256, then
re-implements the rules above with its own LAS reader and re-derives every
expected sample from the archives in year order, with union-wide exact and
near-duplicate rules. It requires the exact same (year, member) set, order,
sample paths and SHA-256 hashes. It
also checks every output file: size, finite values, no NULL value left,
≥ 1,000 values, not constant, no dominant value, unique arrays, no two
samples sharing a non-constant 64-value run (it re-derives rule 11 with its
own 64-bit MD5-prefix window sets, where the build uses 64-bit BLAKE2b),
min/max from the float32
round-trip, no stray files, and the manifest `sample_count` and
`total_size_bytes`.

Build-phase self-test of rules 4a/4b (under `/tmp`): 12 synthetic LAS files
(modern date, no date, "6.13-21", "6/8/22", time-stamped 2004 date, Halliburton,
1971 / 12/12/67 / LDAT 5/15/86 dates, a 1999 date in `~P`, a second `DATE`
line with 1985, and a 1971 year under a non-date mnemonic). The build module
and the independent verifier agreed with the intended outcome on all 12.

Repair-phase multi-archive test (scratch `DATA_DIR`): with a synthetic
`2023.zip` holding an exact copy of one kept 2024 member and a copy of
another with its last 300 rows removed, the build kept the 2023 exact copy
(earlier year) and dropped the 2024 one, dropped the truncated 2023 copy as a
near-duplicate of the longer 2024 curve, and the verifier re-derived the same
result. On the real 2024 archive alone the multi-archive code reproduces the
previous single-archive output byte for byte (470 samples, aggregate SHA-256
`d39adb07...`).

Build-phase tamper test (scratch `DATA_DIR`): appending a 1,500-value slice
of a kept curve as an extra indexed sample made the verifier fail with
"shares a 64-value run".

Self-tests (authoring, under `/tmp`): a synthetic ZIP with 21 crafted LAS
files was built, one for each rejection path plus valid, lower-case `api`,
`F` step unit, negative-step and alternate-NULL cases, together with 14 real
2024 members fetched by range request. The build rejected each crafted case
for the intended reason and kept all 12 four-decimal real files. It excluded
the 2 Tucker files as 2-decimal. The emitted bytes matched a direct
`struct.pack('<f')` of the source tokens, and the verifier passed. A
tampered sample and a missing index row each made the verifier fail.

## Realized scope (2021-2025 build, 2026-11-30)

- 1,567 curves, 12,171,095 float32 values, 48,684,380 bytes
  (aggregate SHA-256 `f3e6c3b4...`).
- Per archive: 2021 251, 2022 113, 2023 413, 2024 460, 2025 330 curves.
  The 2024 count dropped from 470 to 460 with rules 4a/4b (9 Halliburton,
  1 dated 1980).
- Values per curve: min 1,001, 10th percentile 5,441, median 8,070,
  90th percentile 9,826, max 14,073.
- Of the 8,089 members:
  - 5,280 fail the 0.5 ft step rule.
  - 368 are byte-identical duplicates.
  - 160 are not 4-decimal (132 Tucker 2-decimal, 1 Archer 2-decimal, the
    rest blank-company mixed precision, 5 Gemini 3+4-decimal).
  - 146 have no GR curve or several.
  - 134 carry a digitized marker (128 in 2025).
  - 117 are Halliburton.
  - 59 have a GR unit that is not API, and 54 a step unit that is not feet.
  - 51 are shorter than 1,000 values.
  - 41 are dated before 2000.
  - 31 have no single `~A` section (including the non-LAS members).
  - 30 are not LAS 2, and 18 are WRAP YES.
  - 17 are near-duplicates.
  - 6 have interior NULLs and 6 have ragged rows.
  - 4 fail other rules (2 foreign sentinels, 1 unparsable depth, 1 constant).

  Per-year tables are in `filtered/kgs_las_gamma_ray_f32/ingest_stats.json`.
- Kept by service company: ELI Wireline 560, Pioneer Energy Services 353,
  blank 322, Midwest Wireline (two spellings) 163, Gemini Wireline 91, Osage 34,
  Superior Well Services 16, Scientific Data Systems 10, Wireline Logging
  Solutions 7, 7 others ≤ 3 each. Units: GAPI 1,564, gAPI 3.
- Homogeneity across years: the median per-curve GR level is 68.8 / 71.6 /
  70.4 / 72.1 / 71.5 API for 2021-2025, and the median fraction of distinct
  values per curve is 0.996 in every year. After rules 4a/4b, the largest
  share of any single gap (±0.0001) among the sorted distinct values of a
  curve is 8.5%, at a gap of 0.0001 API, so no coarse lattice is left.
- Value range: 84% of curve minima are 0-13 API. 27 curves dip negative,
  mostly to -5 or above; one Osage curve reaches -60.7 on 10 samples. Curve
  maxima have a median of 479 API and exceed 1,000 API in 207 curves (up to
  4,622). These spikes are recorded as published and are not clipped. They
  are typical raw-log artifacts, for example near casing shoes or at the
  start of the run.

## Run

```bash
bash staging/kgs_las_gamma_ray_f32/download.sh
bash staging/kgs_las_gamma_ray_f32/build.sh
bash staging/kgs_las_gamma_ray_f32/verify.sh
```

Logs go to `.data/logs/kgs_las_gamma_ray_f32/`.
