# NOAA HRRR CONUS surface CAPE GRIB2 codes uint16 development

## Outcome

`noaa_hrrr_conus_sfc_cape_grib_codes_u16` is accepted. It holds the NOAA High-Resolution Rapid Refresh (HRRR v4, 3 km convection-allowing model) surface-based convective available potential energy analysis: every day from 2024-06-01 to 2024-08-31, 21 UTC cycle, forecast hour 0. It is stored as the native GRIB2 integer codes.

This is the first HRRR and the first CAPE family in the corpus. The one other 16-bit `sim_atmos_field` member is `ecmwf_opendata_ifs_vo500_grib_u16`. That recipe is a global medium-range forecast of 500 hPa vorticity, stored with simple packing (template 5.0). This recipe is a regional convection-allowing analysis of a thermodynamic instability field, stored with complex packing and order-2 spatial differencing (template 5.3). Strict v2 measured them as distinct.

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-hrrr-bdp-pds` (us-east-1, anonymous HTTPS, not requester-pays), objects `hrrr.<yyyymmdd>/conus/hrrr.t21z.wrfsfcf00.grib2`.
- Selection: only the `CAPE:surface:anl` message (message 105 of 170) of each file is range-fetched, using the offsets in the `.idx` sidecar.
- Fetched message bytes: 93,514,080 in total, 758,031 to 1,262,567 per message.
- The sha256 of all 92 messages is pinned in `scripts/plan.tsv`. The two values from authoring probes (2024-06-01 and 2024-07-15) were reproduced exactly by the full download.
- License: NOAA NODD open data. The AWS open-data-registry entry `noaa-hrrr-pds.yaml` names `arn:aws:s3:::noaa-hrrr-bdp-pds` as a resource and states "NOAA data disseminated through NODD are open to the public and can be used as desired". It requests attribution and forbids implying NOAA endorsement or presenting modified data as original.

## Shape and conversion

Each natural record is one complete GRIB2 message: one 1799 x 1059 Lambert-conformal CONUS field with 1,905,141 points.

Download, build and verify all assert the same layout on every message:
- edition 2, centre 7, reference time `<date>` 21:00
- grid template 3.30 with the pinned projection constants, scan mode 0x40
- product 4.0, parameter 7/6, surface type 1, forecast time 0
- data template 5.3 with R=0, E=0, D=-1, group splitting 1, missing management 0, order-2 differencing, 2 extra-descriptor octets
- no bitmap

The decoder reverses the packing in four steps:
1. Read the sign-magnitude h1, h2 and hmin.
2. Read the group references, widths and lengths, each byte-aligned.
3. Unpack the values MSB-first.
4. Integrate the second differences.

The emitted values are the stored integers X, with CAPE = 10·X J/kg. They are written as little-endian uint16 in GRIB scan order (rows south to north). Nothing is rescaled or requantized.

The group-reference width nbits is 10 on 80 days and 11 on 12 days (for example 0706, 0714, 0804, 0819). nbits sizes the packed second-difference references, not the code lattice, so it is recorded per sample rather than asserted. CIN, mixed-layer and most-unstable CAPE, REFC and GUST from the same files are excluded.

## Accepted output

- Primary series: `cape_sfc_codes_u16` (uint16 LE, native_numeric)
- Primary samples: 92 (all days 2024-06-01..2024-08-31, none missing or substituted)
- Values per sample: 1,905,141 (min, median and max)
- Primary values: 175,272,972
- Primary bytes: 350,545,944
- Per-field code range: min 0; max 491–714 (4,910–7,140 J/kg)
- Distinct codes per field: 484–690
- Zero fraction per field: 0.107–0.434. Zeros are physical: stable surface layer over the cool Pacific, the West Coast and high terrain.
- Aggregate decoded SHA-256, over sample files in date order: `fbb87400dfe49cae4ea1ffab517db53945119ba189eaa7599dc62c775227edd8`
- Strict v2: STRONG. best_bf 4.35, top op `zl.sparse_num`, gap_pct 5.96. The nearest family is `tr_train:gamma_plan_physical_dose_grid_u16` (fdist 0.459, d_bf 2.67, c_top3 0.069), not a clone. No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/noaa_hrrr_conus_sfc_cape_grib_codes_u16` passed with no warnings.
- **verify.sh:** I ran `bash staging/.../verify.sh` myself. It exited 0 in 72 s and reported "verify ok: 92 samples, 350545944 bytes". Its independent decoder (separate section walker, per-value bit reader, two-pass integration) reproduced every sample byte for byte. It also checked the index fields, the manifest totals, the 92-day scope, duplicates and non-degeneracy.
- **Local-only build:** `build.sh` and `verify.sh` make no network calls. `download.sh` uses curl only, with stall-based range GETs, pinned offset, length and sha256, `.idx` re-validation and a full semantic decode. `plan.tsv` has 0 unpinned rows. No credentials appear in any script.
- **Bytes:** I inspected six samples with struct.
  - Neighbour differences are 2.7–7.1 codes, against 94–157 for random pairs. Horizontal and vertical differences are equal, which confirms the 1799 stride and a correct decode.
  - The Gulf of Mexico block averages 254–362 codes and the Pacific blocks 0–16, which matches summer climatology.
  - The lattice is dense: distinct codes ≈ max, odd/even ratio about 0.52.
  - Consecutive days differ by a mean |diff| of 34–59 codes, with only 2–8% of nonzero pixels equal, so there are no stale or duplicated analyses.
- **External decoder:** none is available (no eccodes, pygrib, wgrib2 or numpy). Correctness rests on:
  - the two independently written decoders agreeing byte for byte
  - synthetic round-trip selftests
  - the scout's separate probe decoder matching 2024-07-15 (max 700, 690 distinct, 13.2% zeros)
  - the spatial and geographic plausibility above
- **Rights:** I fetched `noaa-hrrr-pds.yaml` myself. Its License text and its Resources entry `arn:aws:s3:::noaa-hrrr-bdp-pds` cover the exact objects.
- **Novelty:** `novelty.py --url noaa-hrrr-bdp-pds` (and `noaa-hrrr-pds`) with the terms hrrr, "convective available" and "rapid refresh" matched only this candidate. `--type sim_atmos_field` has 5 members, the only 16-bit one being ECMWF vo500. There are no same-instrument or same-archive members. The downstream 16-bit family list has no NWP gridded field.
- **Minor documentation imprecision (not blocking):**
  - README line 21 says "The GRIB group-reference width is 10 bits", but 12 days use 11. The README's selection section and the manifest describe the variation correctly.
  - The builder summary gave the max range as 540–700; the realized range is 491–714.
