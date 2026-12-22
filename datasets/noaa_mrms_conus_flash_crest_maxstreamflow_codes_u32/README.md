# NOAA MRMS FLASH CREST CONUS maximum streamflow, 24-bit codes as uint32

This recipe collects nine complete CONUS fields of the operational NOAA MRMS
FLASH product `FLASH_CREST_MAXSTREAMFLOW` from the public NODD bucket
`s3://noaa-mrms-pds`. FLASH (Flooded Locations And Simulated Hydrographs) runs
the CREST distributed hydrologic model in the EF5 framework, forced by MRMS
radar-only QPE, on a 0.01° grid (7000 × 3500, about 1 km). The model is issued
every 10 minutes.

**What "maximum" means.** The NWS WDTD MRMS product guide
(<https://vlab.noaa.gov/web/wdtd/-/maximum-streamflow>) says: "The maximum
water flow that occurs at any time in each grid point during the model run
from a period of 30 minutes prior to model runtime through 12 hours after
model runtime is assigned to each grid point." Each field is therefore a
per-cell peak over a 12.5-hour window around one issuance. Rainfall forcing
stops at initialization, snowmelt is largely ignored, and the model is not
calibrated in real time against gauges.

## Material and semantics

The GRIB2 message uses data template 5.41: values are scaled to integers with
fixed R, E and D, then packed losslessly as an 8-bit RGB PNG, so each code is 24
bits. Every object must match the pinned values: R = -999900.0, E = 0, D = 2,
nbits = 24.

- physical value = `(X - 999900) / 100` m³/s
- `X = 0` is the -9999 missing / no-coverage value of the NSSL table (row
  `209,12,1,FLASH_CREST_MAXSTREAMFLOW,10-min,m^3/s,-9999,...`). These cells lie
  outside the model domain (oceans, Gulf, Canada, Mexico). The footprint is
  static: exactly 15,684,594 cells (64.02 %) in all 9 built fields.
- `X = 999900` is 0.00 m³/s: in-domain cells with no simulated flow (21.8-23.3 %
  across the 9 fields).
- Flowing cells (12.7-14.2 %, 3.11-3.48 million per field) take codes 999910
  and above, in 10-code steps (0.1 m³/s), with a heavy river-network tail.
  Field maxima range from 1,949,220 (9,493 m³/s, 2022-10-20 drought) to
  10,850,830 (98,509 m³/s, 2025-04-06 Ohio/Mississippi flood). That last value
  exceeds any observed Mississippi discharge: it is uncalibrated CREST model
  output, stored as NOAA disseminated it. The largest code is above 2^23, so
  the codes use all 24 packed bits. Distinct codes per field: 12,097-21,412.
- No code falls in (0, 999900), i.e. there are no negative flows. Verify fails
  if one appears.

The fill and zero-flow codes stay where they are, as stored. The codes are not
converted to m³/s or to floats. The only change is the container: the 3-byte
big-endian pixel becomes a 4-byte little-endian uint32. That is the narrowest
standard width that holds 24 bits, so this is the native width rather than a
widening mirror.

## Scope and selection

One object per selected day, at the 12:00:00 UTC issuance. The days mix six
major flood regimes with three low-flow or routine days:

| day | regime |
|---|---|
| 2021-09-02 | Ida remnants, Northeast flash flood |
| 2022-07-28 | eastern Kentucky flash flood |
| 2022-10-20 | autumn drought, low flow |
| 2023-01-09 | California atmospheric river |
| 2024-06-15 | routine summer |
| 2024-09-27 | Hurricane Helene, southern Appalachians |
| 2025-01-21 | arctic outbreak, low flow |
| 2025-04-06 | Ohio / Mississippi Valley April flood |
| 2025-07-04 | Texas Hill Country flash flood |

Each field holds 24,500,000 values (98,000,000 bytes), so the 9 samples total
882,000,000 bytes, under the 1 GB cap. The source has more than 300,000
objects, and only the cap limits the sample count. Large natural records are
not tiled. Download is 42,146,969 bytes in total.

This recipe uses one model only (CREST). It excludes:

- the SAC-SMA and hydrophobic (HP) maximum-streamflow siblings: same quantity
  from other models, so they would be clone siblings;
- maximum unit streamflow (only about 27 distinct codes);
- soil saturation (percent);
- the QPE ARI and FFG ratio products.

## Files

- `discover.sh` lists the day prefixes and picks the first key at or after
  12:00:00 UTC. It is documentation only, and it wrote `scripts/plan.tsv` (key,
  size, MD5 = single-part S3 ETag) on 2026-12-21.
- `download.sh` fetches the 9 pinned objects with resumable curl and checks
  each one's size, MD5, `gzip -t` and full semantic decode
  (`scripts/mrms_flash.py check`). It writes `objects/SHA256SUMS`.
- `build.sh` runs `scripts/mrms_flash.py build`. It walks the GRIB2 sections,
  asserts the layout, checks PNG CRCs and zlib adler32, undoes the PNG filters
  with fast big-integer lanes for Sub and Up, converts the 24-bit big-endian
  codes to uint32 little-endian, and writes the index and
  `filtered/.../field_stats.tsv`.
- `verify.sh` runs `scripts/verify_flash.py`, an independent section walker
  with a naive per-byte unfilter. It requires byte equality and checks the
  semantics, the static fill mask, non-degeneracy, the index, and the manifest
  totals.

The parsers are self-tested on synthetic RGB PNGs that exercise all five
filter types. The fast decoder and the naive decoder were also checked to agree
byte for byte on a real field (2024-09-27).

```bash
bash staging/noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32/download.sh
bash staging/noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32/build.sh
bash staging/noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32/verify.sh
```

## License

The AWS Open Data Registry entry `noaa-mrms-pds.yaml` says: "NOAA data
disseminated through NODD are open to the public and can be used as desired.
... NOAA requests attribution for the use or dissemination of unaltered NOAA
data. However, it is not permissible to state or imply endorsement by or
affiliation with NOAA." The accepted recipes `noaa_mrms_conus_echotop18_codes_u16`
and `noaa_mrms_conus_precipflag_codes_u8` rest on the same basis.

## Novelty and breadth

None of the committed layers (datasets, registry, ledger) uses any MRMS FLASH
product. The accepted MRMS recipes are EchoTop_18 (u16) and PrecipFlag (u8).

An early Strict v2 run used two decoded fields (2025-01-21 and 2024-09-27)
through a throwaway manifest in /tmp. The verdict was **STRONG**:

- nearest family: `noaa_nwm_v3_retro_chrtout_streamflow_i32` (NWM reach-vector
  streamflow), at fdist 0.898;
- best depth-3 ratio 18.0, with top operation `zl.divide_by_gcd`, which picks
  up the 10-code lattice;
- production gap -1.66 %;
- no fill warning: the largest single-value share is 64 %.

Strict v2 on the full built output (9 fields, `strict_v2.py gate`,
2026-12-21) also gave **STRONG**:

- nearest family: `noaa_nwm_v3_retro_chrtout_streamflow_i32`, local recipe and
  TR OOD copy, at fdist 0.905 / 0.906, d_bf 0.78 (best ratio 16.7 here vs 7.6
  there);
- best depth-3 ratio 16.7 (`zl.divide_by_gcd`), production gap +0.29 %;
- no redundant series, sibling clones, fill warnings or interleave warnings
  (reported mode share 0.67).

## Realized build (2026-12-21)

| sample | distinct codes | max code (m³/s) | fill | zero flow | flowing cells |
|---|---|---|---|---|---|
| 20210902-120000 | 18,812 | 4,242,100 (32,422) | 0.6402 | 0.2192 | 3,445,644 |
| 20220728-120000 | 15,852 | 3,639,370 (26,395) | 0.6402 | 0.2177 | 3,480,818 |
| 20221020-120000 | 12,671 | 1,949,220 (9,493) | 0.6402 | 0.2287 | 3,212,958 |
| 20230109-120000 | 17,345 | 7,300,390 (63,005) | 0.6402 | 0.2210 | 3,401,501 |
| 20240615-120000 | 12,877 | 3,603,660 (26,038) | 0.6402 | 0.2288 | 3,209,443 |
| 20240927-120000 | 21,412 | 3,838,770 (28,389) | 0.6402 | 0.2260 | 3,278,915 |
| 20250121-120000 | 12,097 | 2,979,250 (19,794) | 0.6402 | 0.2328 | 3,112,132 |
| 20250406-120000 | 19,100 | 10,850,830 (98,509) | 0.6402 | 0.2180 | 3,474,132 |
| 20250704-120000 | 15,208 | 7,430,100 (64,302) | 0.6402 | 0.2180 | 3,474,522 |

Build and verify agree byte for byte on all 9 fields. No code is off the
10-code lattice, and none falls in (0, 999900).
