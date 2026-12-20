# USGS NWIS annual peak streamflow float32 development

## Outcome

Accepted `usgs_nwis_annual_peak_streamflow_cfs_f32`. It collects every published USGS annual instantaneous peak discharge (NWIS peak-flow file field `peak_va`, cubic feet per second) for every streamgage in each of the 50 states, DC and Puerto Rico. Each sample is one state retrieval, stored as little-endian IEEE-754 float32.

This is the corpus's first annual-maximum streamflow family and its first observed-discharge family at 32 bits. The streamflow material already present measures other things:
- daily-mean discharge at 64 bits: `usgs_nwis_streamflow_daily` and `usgs_daily_values_large` locally, `usgs_streamflow_cfs_f64` downstream;
- 15-minute and daily gage height: `usgs_waterdata_iv_gage_height_centift_i16`, `usgs_nwis_gage_height_daily`;
- simulated NWM reach flow: `noaa_nwm_v3_retro_chrtout_streamflow_i32`.

Novelty is labelled `new_content_same_modality`, because streamflow discharge in cfs exists at other widths. The source product (the peak file, not dv/iv) and the statistic (one annual extreme per gage-year) are both different.

## Source and rights

- Source: USGS NWIS "Peak Streamflow for the Nation", `https://nwis.waterdata.usgs.gov/nwis/peak?state_cd=<st>&group_key=NONE&format=rdb`, one anonymous GET per jurisdiction in `states.tsv`.
- Retrieval: 2026-12-20. All 52 states were fetched with no skips. The RDB files total 42,059,590 bytes. Each state is pinned in `download_inventory.json` by its `# Retrieved:` stamp, raw SHA-256, data-line SHA-256 and row and value counts.
- Upstream values can be provisional. A rebuild needs a fresh download and may differ slightly. `build.sh` refuses any RDB whose hash differs from the inventory.
- The legacy nwis/peak service is being retired. `download.sh` fails on redirects, non-text/plain responses and HTML rather than substituting another API.
- License: U.S. public domain. The saved USGS copyright page states "USGS-authored or produced data and information are considered to be in the U.S. Public Domain" (`rights_validation=ok`). Only `agency_cd = USGS` rows are emitted.

## Shape and conversion

- Natural record: one state retrieval.
  - Each RDB has one `#` comment block, one header row, one width row, and then a single table of annual-peak rows ordered by site_no and then peak_dt.
  - A gage's series (median 19 peaks, at most 188) is a row group inside that published table, not a separately framed record.
  - This follows the per-state precedents `fhwa_hpms2023_road_section_aadt_u32` and `cfpb_hmda2023_lar_closing_costs_f64` and the row-group precedent `rijdendetreinen_nl_train_departure_delay_minutes_u8`.
- Primary series: `peak_va_cfs_f32`. Each value is `float()` of the stripped `peak_va` text packed with `struct '<f'`, in published row order, with no re-sorting, dedupe or fill.
- Missing values:
  - Blank `peak_va` rows (gage-height-only peaks) are skipped and counted: 41,135 rows, 17,605 of them in LA.
  - Non-USGS rows are skipped and counted: 268 rows (TX USARS 206, CA 56, AZ 6).
  - A non-numeric value or a value above 1e7 is fatal.
  - Zero peaks are kept.
- Every qualification code is kept, because the codes are part of the publisher's annual-peak series: 6 regulated, 5, 2 estimated, 1 max daily average (3%), C urbanized, 4 less-than, 7 historic, 8 greater-than, and so on.
- `gage_ht` and the `ag_*` fields are never emitted.
- Width: every source token has at most 3 significant digits and reconverts exactly from float32. Values above 65,504 (24,271 of them) rule out binary16, and decimal tokens rule out u32.

## Accepted output

- Samples: 52 (50 states, DC, PR)
- Gages with values: 28,588
- Primary values: 828,032
- Primary bytes: 3,312,128
- Median sample: 14,825.5 values
- Smallest samples: DC 199 (6 gages, 164 distinct values; the only state under 1,000), RI 1,808, DE 1,878
- Largest samples: CA 58,009, TX 37,191, CO 32,032
- Values: min 0, median 1,900, max 2,470,000 (AR 07265450, Mississippi River 1927, codes 2,6,Bd)
- Zeros: 6,529 (0.79%)
- Distinct values: 5,348
- Strict v2: OK. The nearest family is local `nasa_firms_modis_c61_country_fire_radiative_power_f32` (fdist 0.2312, d_bf 9.7%, c_top3 18.8%); best_bf 2.87, top op `zl.tokenize_numeric_sorted`, gap_pct -2.24.

## Judge checks

- `python3 tools/autocollect/gate.py staging/usgs_nwis_annual_peak_streamflow_cfs_f32`: PASS, no warnings.
- `bash staging/usgs_nwis_annual_peak_streamflow_cfs_f32/verify.sh`: exit 0. The independent csv/Decimal re-derivation matched all 52 samples byte for byte, and the skip and gage counts, min/max, floors and manifest totals all checked.
- Raw RDB (CO): a single header and width row followed by one table, with the site list only in the comment block. This confirms the row-group shape.
- Bytes (all samples, `struct '<f'`):
  - no NaN and no negatives;
  - plausible per-state ranges;
  - 52 unique sample SHA-256 values;
  - 0 gages shared between state files;
  - 0 float32 reconversion failures against the source decimal tokens.
- Rights: opened the saved usgs.gov page and found the public-domain sentence verbatim. No credentials appear in any script.
- Novelty:
  - `novelty.py --url` crashes with the known Invalid IPv6 URL tool bug, so I grepped `datasets/` by hand: no `nwis/peak` or `peak_va` recipe.
  - `--terms` matched nothing in recipes, registry or downstream.
  - `--type/--instrument/--archive` returned 0/0/0.
  - The vocabulary shows `streamflow_stage` only at 16 and 64 bits.
- Minor text notes, not blocking:
  - The manifest `representation_notes` says "roughly 0 to 2.3 million"; the realized maximum is 2.47M.
  - The README's sentence about border gages appearing in two state files is hypothetical; 0 occur in this retrieval.
