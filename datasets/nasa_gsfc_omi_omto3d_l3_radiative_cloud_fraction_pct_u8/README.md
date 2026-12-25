# Aura OMI OMTO3d Collection-4 Level-3 daily radiative cloud fraction, integer percent, uint8

This recipe collects daily global grids of **radiative cloud fraction (RCF)** from the
Ozone Monitoring Instrument (OMI) on NASA's Aura satellite. The grids come from the
NASA OMTO3 total-ozone algorithm (TOMS-V8 type), run on OMI Collection-4 Level-1b
radiances. RCF is the fraction of the backscattered 331 nm radiance that comes from the
cloudy part of the scene, in the algorithm's mixed Lambertian surface/cloud model. The
values are integer percent, clipped to 0..100. The files are the Level-3 OMTO3d v004
product (header `OMI TO3 STD RCF ... Asc`), for the ascending overpass (about 13:40
local time), on a fixed 180 x 360 grid (1.0 x 1.0 deg). Each sample is one complete
daily grid, stored as uint8 in the file's own order.

## Attribution and license

Data: NASA/GSFC TOMS/OMI Ozone Processing Team, OMI/Aura OMTO3d Collection 4 (v004)
Level-3 daily 1x1 degree radiative cloud fraction. It is served by the NASA GSFC
Atmospheric Chemistry and Dynamics Laboratory anonymous archive,
https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/radiative_cloud_fraction/. NASA GES DISC
distributes the same product in HDF-EOS5 as `OMTO3d_004`.

**Licence nuance.** Aura is a NASA-led Earth Observing System mission. The OMI instrument
on board was contributed by the Netherlands (NSO, with KNMI) in cooperation with Finland
(FMI). The OMTO3 retrieval that produces this RCF, and its Level-3 gridding, are NASA
GSFC products, and NASA GSFC produces and serves these files. The CC0 basis therefore
rests on Aura being a NASA-led mission. The NASA Earthdata Data Use Guidance
(https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance)
says: "Unless the content is marked with a use restriction or license ... data
provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)". It adds that
"there are no restrictions on the use of these data". Neither the files nor the archive's
Collection-4 README carry a use restriction. This is the same basis, and the same
anonymous GSFC archive, as the accepted `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`
recipe. Please credit the NASA/GSFC TOMS/OMI Ozone Processing Team.

## Source and selection

- Files: `https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/radiative_cloud_fraction/Y<yyyy>/OMI-Aura_L3-OMTO3drcf_<yyyy>m<mmdd>_v004-<prod yyyy>m<mmdd>t<hhmmss>.txt`.
  The fixed-width format makes every file exactly 202,743 bytes. All 13 probe files from
  2004 to 2025 had that size.
- The Y2004..Y2025 listings hold 7,704 daily files. Per-year counts for 2004..2025 are
  78, 365, 361, 360, 360, 365, 363, 363, 366, 365, 365, 365, 351, 358, 365, 365, 366, 365,
  365, 364, 364, 365. The record starts on 1 Oct 2004, and outage days are simply absent.
- **Fixed end date.** The plan stops at 2025-12-31. Y2026 is still forward-processed in
  near real time; on 2026-12-24 it listed two production versions for 2026-06-09 and
  2026-06-10. It is never used. `Collection3_OLD/` (the superseded collection) and the
  OMTO3e 0.25-degree files are never listed or requested.
- `discover.sh` (run 2026-12-24) sorted the 22 yearly listings by measurement date and
  kept **every 3rd entry** (listing index 0, 3, ..., 7701). That gives 2,568 files, from
  2004-10-01 to 2025-12-29, recorded in `scripts/plan.tsv` by exact file name including
  the production timestamp.
  `download.sh` re-fetches the live listings and stops if any planned name is no longer
  listed. That would happen after an upstream reprocessing, which renames files.
- Download size: 2,568 x 202,743 = 520,644,024 bytes, plus 22 listings (about 1.5 MB) and
  the 3.3 KB README. Requests run one at a time with a short pause.
- Checksums: `download.sh` records each file's sha256 in `files.tsv`. All 2,568 values
  from the 2026-12-24 download are pinned in the plan's sha256 column; download, build
  and verify all fail on a mismatch.
- Excluded: the sibling ozone (`toz`), aerosol (`aer`) and overpass products.

## File format and decode

The file starts with 3 header lines:

```
 Day: 100 Apr 10, 2013    OMI TO3    STD RCF      GEN:24:277 Asc LECT: 01:37 pm
 Longitudes:  360 bins centered on 179.5  W  to 179.5  E   (1.00 degree steps)
 Latitudes :  180 bins centered on  89.5  S  to  89.5  N   (1.00 degree steps)
```

Then come 180 latitude bands, from 89.5 S to 89.5 N. Each band has 14 lines of 25
three-character codes (a 1-char pad and 75 chars), then a line of 10 codes followed by
`   lat =  -89.5`. That is 360 codes per band and 64,800 per file. The codes are cut as
**fixed 3-character fields** after the pad. They are never split on whitespace, because
fill codes touch (`999999...`). A field must be right-justified with a digit in its last
position.

`download.sh` (check-dir), `build.sh` and `verify.sh` apply these checks:
- The header reads `OMI TO3`, `STD RCF` and `Asc`.
- The header date equals the file-name date, and the day-of-year matches it.
- `GEN:yy:ddd` equals the production date in the file name. All 13 probes matched.
- The longitude and latitude headers match verbatim.
- The file has 2,703 lines with exact line lengths, and 180 `lat =` labels equal to
  -89.5 + band. Each file yields exactly 64,800 codes.
- Every code is 999 or lies in 0..100. Anything else is fatal.

Output: `samples/<id>/rcf_pct_u8/<yyyymmdd>.bin` holds 64,800 uint8 values, row-major
[180][360]. Rows run from south to north and columns from 179.5 W to 179.5 E, as stored.

## Missing-value policy

- `999` means no retrieval: polar night, orbit gaps, or OMI row-anomaly rows. It is kept
  in place as the uint8 sentinel **255**, so the fixed grid survives. 255 cannot collide
  with a valid code, which is at most 100.
- Days whose fill fraction is >= 0.80 are dropped. Build and verify apply the same rule.
  `filtered/<id>/day_stats.tsv` records every planned day's fill fraction, its zero and
  100 counts, and whether it was kept. The build log prints the dropped days,
  fill-fraction quantiles, and the per-year median and maximum fill.
- **Row anomaly.** From mid-2007, OMI's row anomaly blocks some cross-track rows, and
  their cells become 999 stripes. Fill fraction was about 6-18% in the 2004-2008 probes
  and about 25-35% from 2010 on. This is expected and kept. The unit, scale, lattice and
  grid do not change.
- Days missing from the archive are absent from the listing and are never substituted.

## Realized build (2026-12-24)

- Download: 2,568 files, 522,562,275 bytes on disk (with listings and README); every file
  202,743 bytes and passed the full format check.
- Kept 2,567 daily samples x 64,800 uint8 = 166,341,600 bytes. Dropped 1 day for fill
  >= 0.80: 2004-11-15 (81.5%).
- Per-day fill fraction over the 2,568 planned days: min 0.058, p10 0.134, p50 0.277,
  p90 0.347, p99 0.661, max 0.815. Per-year median fill is 0.125-0.141 for 2004-2008 and
  0.268-0.329 from 2009 on (row anomaly). Days with 60-73% fill occur in every year up to
  2019 (polar night plus orbit gaps); 2020-2025 maxima are 0.35-0.49.
- Over all kept samples: fill 27.1%, zero 23.3%, value 100 0.9%. Per-year kept counts are
  in the build log; every year 2004..2025 is present (2004 has 25 days, others 117-122).
- Strict v2 (`zlsim.py gate`): verdict OK, no redundant series. best_bf 2.18 (top op
  `zl.delta_int`). The nearest neighbour is `nasa_pds_mgs_mola_aedr_shot_energy_u8` at
  fdist 0.338 (threshold 0.15); the TOMS reflectivity family is not among the 5 nearest.

## Probe observations (authoring, 13 days across 2004..2025)

- Every day held all 101 valid codes 0..100.
- Zeros (clipped clear scenes) made up 19-34% of all cells. The value 100 made up 0.5-1.2%.
- Fill fraction ranged from 6.0% (2004-10-02) to 34.7% (2024-01-01).
- Over the 13 probe grids combined: fill 22.4%, zero 24.5%, 100 0.9%.
- Scout measurements: order-0 entropy 4.7-5.3 bits and xz ratio 2.0-2.4x. The TOMS
  Nimbus-7 reflectivity day 1985-06-09 measured 5.9 bits and 2.2x.

## Novelty and nearest families

- No OMI, OMTO3 or Aura recipe is in `datasets/`, `staging/`,
  `attempts/dataset_status.tsv` or `pipeline/candidates.tsv`.
- The closest family is `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`: same archive,
  same ASCII I3 grid convention. It measures a different quantity: unclipped 360 nm
  Lambert-equivalent reflectivity (-99..127, peak at 5-9%), from a different instrument
  and era (Nimbus-7 TOMS, 1978-1993), on a 1.25-degree grid with a different fill pattern.
  RCF is a clipped 0..100 fraction with a large mass at 0, a spike at 100, and row-anomaly
  stripes. It may still sit close to the TOMS family under Strict v2, because single-grid
  xz ratios are similar.
- Other cloud families: `ncei_patmosx_v05r03_noaa19_asc_bayesian_cloud_probability_i8`
  (AVHRR Bayesian cloud-mask probability, 0.1-degree L2b), ISCCP cloud-top pressure codes,
  NSRDB cloud-type codes, and station okta reports. These are different quantities,
  instruments and grids.

## Scripts

- `discover.sh`: resolves the plan from the live listings (authoring only).
- `download.sh` runs, in order:
  1. the parser selftest
  2. a liveness check
  3. the listing-vs-plan check
  4. the README check
  5. sequential fetches, with retries and stall-based aborts
  6. a full semantic check of every file, writing each file's sha256, fill and range to
     `files.tsv`
- `build.sh`: `scripts/omi_rcf.py build` writes the samples, `samples.jsonl` and
  `day_stats.tsv`.
- `verify.sh`: `scripts/verify_omi.py` is an independent decoder. It cuts a
  1,080-character strip per band and decodes I3 fields digit by digit, under the same
  policy. It checks:
  - every sample byte-for-byte
  - the index fields
  - the manifest totals
  - that every year 2004..2025 is present
  - non-degeneracy: at least 20 distinct valid codes per day, and no single code covering
    50% or more of all values
  - that no stored value lies outside 0..100 or 255
  - that at most 100 days are dropped
