# Aura OMI OMTO3d Collection-4 Level-3 daily UV absorbing-aerosol index, AI x 10, uint8

This recipe collects daily global grids of the **UV absorbing-aerosol index (AI)** from
the Ozone Monitoring Instrument (OMI) on NASA's Aura satellite. AI is the TOMS-type
residue of the 331/360 nm backscattered radiance pair. Positive values flag UV-absorbing
aerosol: biomass-burning smoke, desert dust and volcanic ash. The magnitude grows with
optical depth and plume height. The NASA OMTO3 total-ozone algorithm (TOMS-V8 type),
run on OMI Collection-4 Level-1b radiances, produces it as a by-product. The files are
the Level-3 OMTO3d v004 aerosol grids (header `OMI TO3 ADJSTD 360 RES ... Asc`), for the
ascending overpass (about 13:40 local time), on a fixed 180 x 360 grid (1.0 x 1.0 deg).
Each sample is one complete daily grid, stored as uint8 in the file's own order.

## Attribution and license

Data: NASA/GSFC TOMS/OMI Ozone Processing Team, OMI/Aura OMTO3d Collection 4 (v004)
Level-3 daily 1x1 degree UV aerosol index. It is served by the NASA GSFC Atmospheric
Chemistry and Dynamics Laboratory anonymous archive,
https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/aerosol/. NASA GES DISC distributes
the same product in HDF-EOS5 as `OMTO3d_004`.

**Licence nuance.** Aura is a NASA-led Earth Observing System mission. The OMI instrument
on board was contributed by the Netherlands (NSO, with KNMI) in cooperation with Finland
(FMI). The OMTO3 retrieval and its Level-3 gridding are NASA GSFC products, and NASA GSFC
produces and serves these files. The CC0 basis rests on Aura being a NASA-led mission. The
NASA Earthdata Data Use Guidance
(https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance)
says: "Unless the content is marked with a use restriction or license ... data provided
from a NASA-led mission are licensed as Creative Commons Zero (CC0)". It adds that "there
are no restrictions on the use of these data". Neither the files nor the archive's
Collection-4 README carry a use restriction. This is the same basis, and the same
anonymous GSFC archive, as the accepted `nasa_gsfc_omi_omto3d_l3_radiative_cloud_fraction_pct_u8`
and `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8` recipes. Please credit the NASA/GSFC
TOMS/OMI Ozone Processing Team.

## Source and selection

- Files: `https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/aerosol/Y<yyyy>/OMI-Aura_L3-OMTO3daer_<yyyy>m<mmdd>_v004-<prod yyyy>m<mmdd>t<hhmmss>.txt`.
  The fixed-width format makes every file exactly 202,743 bytes. I checked this with HEAD
  on 8 files across 2004..2025 and on 25 fully downloaded probe files.
- The Y2004..Y2025 listings hold 7,704 daily files, with the same per-year counts and the
  same dates as the RCF archive: 78, 365, 361, 360, 360, 365, 363, 363, 366, 365, 365, 365,
  351, 358, 365, 365, 366, 365, 365, 364, 364, 365.
- `discover.sh` (run 2026-12-25) sorted the 22 yearly listings by measurement date and
  kept **every 3rd entry starting at index 1** (1, 4, ..., 7702). That gives 2,568 files,
  from 2004-10-02 to 2025-12-30, recorded in `scripts/plan.tsv` by exact file name
  including the production timestamp. The sibling RCF recipe uses indices 0, 3, 6, ...,
  so **none** of the 2,568 dates overlaps the RCF day set.
- **Fixed end date.** Y2026 is still forward-processed in near real time and is never
  used. The RCF sibling found duplicate dates there. `Collection3_OLD/` and the OMTO3e
  0.25-degree files are never listed or requested.
- `download.sh` re-fetches the live listings and stops if any planned name is no longer
  listed, which would happen after an upstream reprocessing. Then it fetches each file
  sequentially with `curl -C -`, `--speed-limit/--speed-time` and a `.part` rename.
  Each file must be 202,743 bytes and pass a full parse, otherwise it is deleted and the
  run fails. Re-running resumes. Each file's sha256 is written to `files.tsv`. The
  `sha256` column of `plan.tsv` can be pinned from it after the first download; build and
  verify enforce it once it is pinned.
- Download size: 2,568 x 202,743 = 520,644,024 bytes, plus 22 listings (about 1.5 MB) and
  two small READMEs.

## File format and decode

The file starts with 3 header lines:

```
 Day: 227 Aug 15, 2019    OMI TO3 ADJSTD 360 RES  GEN:24:283 Asc LECT: 01:49 pm
 Longitudes:  360 bins centered on 179.5  W  to 179.5  E   (1.00 degree steps)
 Latitudes :  180 bins centered on  89.5  S  to  89.5  N   (1.00 degree steps)
```

Then come 180 latitude bands, from 89.5 S to 89.5 N. Each band has 14 lines of 25
three-character codes (a 1-char pad and 75 chars), then a line of 10 codes followed by
`   lat =  -89.5`. That is 360 codes per band and 64,800 per file. The codes are cut as
**fixed 3-character fields** after the pad. They are never split on whitespace, because
sentinel codes touch (`999888888  5 10`).

Code policy:

| source code | meaning | stored uint8 |
|---|---|---|
| 5..183 realized (allowed 1..254) | AI x 10, reported where AI >= 0.5 | same value |
| 888 | retrieval present, AI < 0.5 (below the producer's reporting threshold) | 0 |
| 999 | no retrieval | 255 |
| anything else, including raw 0 | format error | build fails |

The producer README for the TOMS aerosol ASCII grids
(`eptoms/data/1_README_Aerosols.txt`, also downloaded) states the scaling: "Aerosol
values are given as the aerosol index X 10", and "999" is used for missing or flagged
data. Neither that README nor the OMI Collection-4 README defines **888**. Its meaning
is inferred from these cross-checks:

- **Same-day RCF cross-check.** I took 24 probe days spread over 2004..2025 and compared
  them with the same-day OMTO3drcf grids (RCF comes from the same retrieval). On every
  day the RCF fill mask is a **strict subset** of the AI 999 mask: 0 cells are fill in
  RCF but not in AI. No cell coded 888 or carrying a reported AI falls on RCF fill. So
  888 occurs only where the retrieval ran.
- **Mask agreement.** Cell-wise agreement between the AI 999 mask and RCF fill is
  0.774-0.922 (median about 0.87). The extra AI 999 cells (8-23% of the grid) sit at high
  solar zenith angle. Near the equinoxes they lie poleward of 60 deg in both hemispheres.
  Near the solstices they lie at 30-60 deg in the winter hemisphere, whose polar cap is
  already polar-night fill in both products. AI is withheld there even though ozone/RCF
  are retrieved.
- **No low codes.** Codes 1..4 never occur (0 of about 260,000 reported cells in the
  probes), which is consistent with an AI >= 0.5 reporting threshold and 888 standing in
  for everything below it.

Mapping 888 to 0 therefore keeps the ordering (below 0.5 < 0.5) and is unreachable by a
reported code. Negative AI (non-absorbing aerosol and clouds) is not available in this
ASCII product, so the series is a **thresholded** AI field, not the full residue.

`download.sh` (check-dir), `build.sh` and `verify.sh` all check:
- the header reads `OMI TO3 ADJSTD 360 RES` and `Asc`
- the header date equals the file-name date, and the day-of-year is consistent
- `GEN:yy:ddd` equals the production date in the file name (true for all probes)
- the grid headers match verbatim
- the file has 2,703 lines with exact line lengths, and 180 `lat =` labels equal to -89.5 + band
- exactly 64,800 codes per file under the code policy above

Output: `samples/<id>/uv_aerosol_index_x10_u8/<yyyymmdd>.bin` holds 64,800 uint8 values,
row-major [180][360]. Rows run from south to north and columns from 179.5 W to 179.5 E, as
stored.

## Missing-value policy

- `999` (no retrieval) is kept in place as the uint8 sentinel **255**, so the fixed grid
  survives. `888` is a valid below-threshold retrieval and maps to **0**, not to a missing
  value.
- Days whose 999 fraction is >= 0.80 are dropped. Build and verify apply the same rule.
  `filtered/<id>/day_stats.tsv` records each planned day's 999, 888 and AI counts and
  fractions, the AI min/max, the count of codes 1..4 and whether the day was kept. The
  build log prints dropped days, quantiles of the three fractions, the number of kept days
  whose 888 share is >= 0.80, the overall stored-value shares, and per-year medians.
- The 999 fraction is higher than RCF fill: 25-70% on the probe days (median about 0.44)
  against 6-60% for RCF. From mid-2007 the OMI row anomaly adds 999 stripes, as in RCF.
  These days are kept. The unit, scale, lattice and grid do not change.
- Days missing from the archive are absent from the listing and are never substituted.

## Realized build (2026-12-29)

- Downloaded 2,568 of 2,568 planned files (522,623,038 bytes including listings and
  READMEs). Two days were dropped by the 999 >= 0.80 rule: 2004-11-16 (0.899) and
  2016-06-13 (0.954). That leaves **2,566 samples x 64,800 B = 166,276,800 bytes**, with
  all 22 years 2004..2025 present (25 samples in 2004, 116-122 in other years).
- Stored shares: 255 (no retrieval) 41.3%, 0 (888, AI < 0.5) 42.2%, reported AI
  16.6%. Codes 1..4 never occur. The realized maximum code is 183 (AI 18.3, 2017).
- Per kept day: the 999 fraction runs 0.23-0.79 (median 0.43), the 888 fraction
  0.13-0.59 (median 0.43) and the reported AI fraction 0.034-0.33 (median 0.16). No kept
  day has a 999 or 888 share of 0.80 or more.
- The 999 share jumps from about 0.26 (2004-2008) to about 0.44 (2009 onward) as the
  OMI row anomaly spread. That is a change in coverage only; unit, scale and grid are
  unchanged.
- Strict v2 on the full build (`tools/autocollect/strict_v2.py gate`): **STRONG**,
  best_bf 5.876 (`zl.field_lz`), production gap +0.43%, mode share 0.51. Nearest:
  `ices_datras_ca_otolith_age_rings_i8` at fdist 0.506, then
  `dwd_cdc_hourly_cloud_layer1_genus_code_u8` at 0.532 and MODIS MOD10A1 NDSI snow
  (tr_ood) at 0.542. No clone, no fill, sibling or interleave warning.

## Authoring probe statistics (24 plan-spaced days, 2004-2025)

- Overall stored shares: 255 (no retrieval) 42.6%, 0 (AI < 0.5) 40.8%, reported AI
  16.7%. No single value reaches 80% on any probe day. The largest 888 share on a day was
  57%, and the largest 999 share was 70% (2005-09-02).
- Reported AI codes follow a geometric-like tail: 6 3.1%, 7 2.5%, 8 2.0%, 5 1.8%, 9 1.6%,
  10 1.2%, ... The per-day maximum is 29-140 (AI 14.0 on 2021-08-08, a pyroCb-season day).
  Each day has 23-88 distinct AI codes.
- Strict v2 pre-gate (`zlsim.py gate` on these 24 grids): verdict **STRONG**, no fill
  warning, no redundant series. best_bf 5.88 (top op `zl.field_lz`), production gap
  +1.0%. The nearest family is `radarplatte_impact_echo_adc_codes_i8` at fdist 0.472
  (threshold 0.15). Neither the RCF nor the Nimbus-7 reflectivity sibling is among the
  8 nearest.

## Novelty and nearest families

- No aerosol-index recipe exists in `datasets/`, in `attempts/dataset_status.tsv`, or in
  other staging manifests. The RCF manifest explicitly excludes the aerosol product.
- Same archive and ASCII layout as `nasa_gsfc_omi_omto3d_l3_radiative_cloud_fraction_pct_u8`
  (same retrieval, different output quantity, disjoint days) and
  `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`. The value distribution is very
  different: a sentinel-dominated sparse field with spatially coherent plumes and a
  heavy tail, against the dense 0..100 percent lattices of those two.
- Other aerosol families: `ebas_actris_aethalometer_aerosol_absorption_coefficient_f64`
  (in-situ absorption, f64), GEFS aerosol optical depth (model, u16). These are different
  quantities, widths and generation processes.

## Scripts

- `discover.sh`: resolves the plan from the live listings (authoring only).
- `download.sh` runs, in order:
  1. the parser selftest
  2. a liveness check (one-byte range GET)
  3. the listing-vs-plan check
  4. the two README checks
  5. sequential resumable fetches
  6. a full semantic check of every file, writing `files.tsv`
- `build.sh`: `scripts/omi_aer.py build` writes the samples, `samples.jsonl` and
  `day_stats.tsv`.
- `verify.sh`: `scripts/verify_aer.py` is an independent decoder. It cuts a
  1,080-character strip per band and decodes I3 fields digit by digit, under the same
  policy. It checks:
  - every sample byte-for-byte
  - the index fields (counts, min/max, sha256)
  - the manifest totals
  - that every year 2004..2025 is present
  - per-day non-degeneracy: at least one reported AI value and at least 5 distinct stored
    values
  - that no stored value covers 80% or more of all values
  - that reported AI is at least 5% overall
  - that at least 50 distinct AI codes appear overall
  - that at most 100 days are dropped
