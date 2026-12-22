# NOAA GEFS-Aerosols total AOD 550 nm GRIB2 codes uint16: development report

## Outcome

`noaa_gefs_chem_aod550_total_grib_codes_u16` is accepted on 2026-12-22, after one documentation and verifier-guard repair cycle.

The family holds 128 complete global analysis fields of column total aerosol optical depth (AOD) at 550 nm from NOAA's GEFSv12 aerosol component, GEFS-Aerosols (FV3 dynamics with GOCART aerosols). The fields come from the 00 UTC cycle at forecast hour 0. Each one is stored as the native GRIB2 template-5.3 integer codes on a single E=13/D=8 lattice.

No aerosol optical depth model field exists in the local or downstream corpus at any width. The 16-bit GRIB-code modality is already represented by `noaa_hrrr_conus_sfc_cape_grib_codes_u16` and `ecmwf_opendata_ifs_vo500_grib_u16`. This recipe therefore adds a new source (the GEFS-Aerosols model and the `noaa-gefs-pds` archive) and a new quantity, not a new modality.

## Source and rights

- **Source:** the NOAA NODD bucket `s3://noaa-gefs-pds` (us-east-1, anonymous HTTPS, not requester-pays). The files are `gefs.<yyyymmdd>/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2`, plus their `.idx` sidecars.
- **Access:** each message (message 5, total AOD at 550 nm) is fetched by HTTP range GET using the idx offsets, about 122 MB in all. All 128 message sha256 values are pinned in `scripts/plan.tsv`.
- **Licence:** NOAA NODD open data. The `awslabs/open-data-registry` entry `datasets/noaa-gefs.yaml` says "NOAA data disseminated through NODD are open to the public and can be used as desired". NOAA asks for attribution and forbids implying endorsement. The registry's Resources entry is the `noaa-gefs-pds` bucket itself.

## Shape and conversion

- **Natural record:** one GRIB2 message, i.e. one complete global field of 721 x 1440 = 1,038,240 points at 0.25 degree. Samples are row-major, rows running north to south and columns east from 0E.
- **Message identity:** asserted from section 4: template 4.48, category 20, number 102, aerosol type 62000, wavelength 545-565 nm, f000, entire atmosphere.
- **Layout assertions:** grid 3.0 with pinned corners and scan mode 0; data template 5.3 with order-2 differencing, 2 or 3 extra-descriptor octets, nbits at most 16, and no bitmap.
- **Conversion:** the complex packing and spatial differencing are undone to recover the exact stored integers X, which are written as little-endian uint16. AOD = (R + X * 2^13) / 10^8. R is the per-field minimum and is recorded per sample in the index. Nothing is rescaled.
- **Date rule:** the candidates are every 5th day from 2021-01-01 to 2025-12-31 (366 dates). A date is kept only if its message has E=13 and D=8, which gives 128 kept dates. The other 238 dates have E/D pairs 12/8 (113), 14/8 (63), 12/7 (24), 11/7 (18), 13/7 (11), 11/8 (5), 14/7 (3) and 11/6 (1). They are listed in `scripts/candidates_all.tsv`.
- **Selection bias:** NCEP chooses E from the field's range, so the lattice filter is not content-neutral.
  - Kept dates per year: 2021: 29, 2022: 27, 2023: 21, 2024: 26, 2025: 25.
  - Kept dates per month: Jan 12, Feb 14, Mar 15, Apr 15, May 14, Jun 14, Jul 5, Aug 8, Sep 9, Oct 7, Nov 6, Dec 9. July-November are under-represented, and both the manifest and the README say so.

## Accepted output

| Item | Value |
| --- | --- |
| Series | `aod550_total_codes_u16` (primary, native_numeric, uint16 LE) |
| Samples | 128 |
| Values | 132,894,720 (1,038,240 per sample) |
| Bytes | 265,789,440 (2,076,480 per sample) |
| E / D | 13 / 8 in every sample (code step 8.192e-5 AOD) |
| nbits | 14-16 |
| R/10^8 (field minimum) | 0.000966-0.005517 |
| Per-field max code | 27,145-63,707 (median 43,135.5) |
| Per-field max AOD | 2.226-5.222 |
| Distinct codes per field | 8,422-19,152 |
| Top-code fraction | 0.18-0.56% |
| Strict v2 | OK. best_bf 2.2964, top op `zl.delta_int`, gap -0.07%, mode share 0.0015. Nearest: idc_htan rarecyte frames, fdist 0.2105, d_bf 0.25, c_top3 0.25. No redundant, sibling-clone, fill or interleave flags. |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0 in 66 s. Its selftest passed, and it reported 128/128 fields byte-equal to the independent decoder (a separate section walker plus a per-value bit reader with two-pass integration). Its index, manifest, date-rule, per-year and candidates_all guards all passed.
- **Index statistics:** I recomputed them independently and they match every number in the manifest and README (year split, month split, median max code, R range, top-code fraction). None of the stale numbers from the previous repair remain.
- **Bytes, inspected with struct:**
  - Samples read: 2021-01-11, 2022-04-01, 2024-04-30 and 2025-12-21.
  - Pole rows are exactly constant across all 1440 longitudes. This is strong evidence that the order-2 de-differencing and the scan order are correct.
  - Code quantiles map to AOD ~0.004 / 0.05-0.07 / 0.9-1.3 at p1 / p50 / p99.9.
  - Regional means are physically plausible: in January, West Africa/Sahel dust averages 0.27 and the Indo-Gangetic haze 0.47, against 0.07 over the Southern Ocean.
  - The fields are spatially smooth: the mean adjacent difference is 48-72 codes against ~1,000 between random points.
  - There are no near-duplicates: sample pairs 5 to 1,200 days apart differ by a mean of 660-1,030 codes, with only 0.05-0.2% of values identical.
- **Licence:** I fetched `noaa-gefs.yaml` myself. Its licence text covers the `noaa-gefs-pds` bucket. No credentials appear in any script, and the material contains no personal data.
- **Novelty:**
  - `novelty.py --terms` found nothing for gefs, AOTK, aod550 or GOCART outside this recipe, and nothing downstream.
  - `--type`, `--instrument` and `--archive` each returned 0.
  - `--url` crashed on an unrelated recipe's bracketed URL (a tool bug), so I grepped `datasets/`, `staging/`, `attempts/` and `pipeline/candidates.tsv` by hand. Only this candidate references `noaa-gefs-pds`.
  - The downstream `le-u16` pool has no gridded atmospheric field.
- **Minor note, not blocking:** the manifest and README describe the E=13 band as global maximum AOD "roughly 2.7-5.4". 12 of the 128 fields actually have maxima of 2.23-2.64, so the inferred NCEP rule is only approximate. The realized range of 2.2-5.2 is stated correctly in `semantic_meaning`.
- **Housekeeping:** `scripts/__pycache__` exists in staging but is gitignored, so it will not be committed.
