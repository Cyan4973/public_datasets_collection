# RADARSAT-1 ScanSAR Wide B Arctic pack-ice amplitude uint8: development report

## Outcome

Accepted `aws_radarsat1_asf_swb_arctic_seaice_scansar_amplitude_u8`: 8 complete RADARSAT-1 (CSA) ScanSAR Wide B C-band HH scenes. The Alaska Satellite Facility processed them as Level-1 ground-range (GRF) products at 50 m, and Natural Resources Canada redistributes them as Cloud-Optimized GeoTIFFs in the AWS Open Data bucket `radarsat-r1-l1-cog`. Each sample is the native 8-bit amplitude DN of one full-resolution scene canvas.

This is the first RADARSAT-1 and the first C-band ScanSAR sea-ice SAR family in the corpus. The SAR-backscatter modality already exists at 8 bits (Umbra GEC spotlight over land, Magellan FMIDR, Cassini BIDR sigma0), so the novelty is `new_source`, not a new modality. Strict v2 measured it **STRONG**.

## Source and rights

- Bucket: `https://radarsat-r1-l1-cog.s3.amazonaws.com/` (ca-central-1, anonymous, not requester-pays).
- 8 objects are pinned in `sources.tsv` by key, exact size, S3 ETag (one plain MD5, seven 8 MiB multipart) and the sha256 of the first 64 KiB. The download totals 797,370,575 bytes.
- Licence: Open Government Licence – Canada 2.0.
  - The AWS Open Data Registry YAML (ManagedBy Natural Resources Canada, resource `arn:aws:s3:::radarsat-r1-l1-cog`) states `License: [Open Government License (OGL)](https://open.canada.ca/en/open-government-licence-canada)`.
  - The OGL page grants a worldwide, royalty-free, perpetual, non-exclusive licence to "Copy, modify, publish, translate, adapt, distribute or otherwise use the Information … for any lawful purpose", on condition of attribution.
  - Both documents are captured and phrase-checked by `download.sh` before any raster transfer, and their sha256 receipts are re-checked by `build.sh`.
- Attribution carried in the manifest and README: "Contains information licensed under the Open Government Licence – Canada", with CSA / ASF / NRCan credit.

## Shape and conversion

- **Natural record:** one SWB GRF scene, an 11000 × 11000 uint8 canvas at 50 m pixel and line spacing in radar ground-range geometry (descending passes).
- **Decode:** classic little-endian GDAL COG. Only IFD0 (full resolution) is decoded; the 5 overview IFDs are ignored. Each 512 × 512 tile is TIFF-LZW (9–12-bit codes, early change). The GDAL block leader and trailer of every tile are checked, the tiles are assembled row-major and the padding is cropped to 11000 × 11000.
- **Values:** the ASF product DN are unchanged: no calibration, resampling, despeckling or masking. They are uncalibrated amplitude DN, not sigma0, and the README says so.
- **Missing values:** 0 is the no-data border of the skewed swath and is kept in place. The central 50% × 50% box contains no zeros in any scene, and the smallest nonzero DN is at least 4.
- **Selection:** `scripts/discover.py` applies a mechanical rule, using metadata only. For each of 8 target months (two per season, 1998–2007), it keeps the ASF SWB HH GRF scene nearest the 15th whose footprint and canvas GCPs lie entirely in the Pacific-side Arctic Ocean sector (≥ 76.5 N, no land).

## Accepted output

- Series: `swb_hh_amplitude_dn_u8` (primary, native_numeric, uint8)
- Samples: 8 × 121,000,000 bytes = **968,000,000 bytes**
- Overall zero fraction: 0.2872

| scene | zero frac | DN range | distinct | mean | std | entropy (bits) | roughness |
|---|---|---|---|---|---|---|---|
| 1998-10-15 o15381 f238 | 0.2862 | 4..240 | 226 | 58.52 | 15.62 | 5.10 | 0.654 |
| 1999-01-15 o16695 f246 | 0.2869 | 5..255 | 238 | 54.35 | 18.23 | 5.25 | 0.542 |
| 2000-04-09 o23127 f246 | 0.2867 | 6..239 | 206 | 52.44 | 15.96 | 5.13 | 0.598 |
| 2001-07-14 o29716 f236 | 0.2890 | 4..203 | 168 | 32.72 | 10.33 | 4.64 | 0.572 |
| 2002-10-15 o36261 f248 | 0.2860 | 5..253 | 226 | 51.46 | 16.56 | 5.17 | 0.577 |
| 2004-01-15 o42793 f236 | 0.2883 | 5..226 | 202 | 49.42 | 14.94 | 5.06 | 0.612 |
| 2006-04-15 o54526 f238 | 0.2875 | 6..217 | 197 | 49.21 | 15.09 | 5.06 | 0.579 |
| 2007-07-15 o61043 f238 | 0.2874 | 5..205 | 148 | 33.27 | 9.22 | 4.54 | 0.624 |

Strict v2 results:
- best_bf 1.7213, top operation `zl.sparse_num`, transformer gap −4.1%.
- Nearest family: `zenodo_nakhlite_ebsd_band_contrast_slope_u8:ebsd_band_slope_u8` (fdist 0.4036, d_bf 0.081, c_top3 0.081, not a clone).
- No redundant series, no sibling clones, no fill warnings, no interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **verify.sh**, run by the judge: exit 0 in 3m22s.
  - All 8 samples were re-decoded with `rs1_independent.py` (no code shared with `rs1_cog.py`) and are byte-identical.
  - The histogram, the zero count in the central box and the offset-row roughness agree with the index.
  - `build.sh` uses only local files and the pinned receipts.
- **Independent decode check:** a third TIFF-LZW decoder written by the judge in `/tmp` decoded the GDAL 2× overview (IFD1) of two scenes. The overview matches 2×2 averages of the samples:
  - 2007-07: MAD 0.63 DN, 87% within ±1;
  - 1999-01: MAD 1.05 DN;
  - a 1-pixel-shifted baseline gives MAD 6.45 DN.

  This confirms tile placement and LZW correctness against GDAL's own resampling of the true raster.
- **Integrity:** the plain MD5 of the 1998-10 object and the 8 MiB multipart ETag of the 2007-07 object, recomputed by hand, equal their pins.
- **Bytes:**
  - Nonzero quantiles look like speckled SAR amplitude.
  - Column means fall across track (incidence trend).
  - The zero border is a clean skewed frame: about 1,355 all-zero lines, a leading run of 2–151 px, a trailing run of at least 1,829 px, and no zeros inside the swath apart from one swath-edge row.
  - DN 255 occurs only 4 times in total.
- **Near-duplicates:** in the zero-free core, after removing row and column means, pairwise scene correlation is |r| ≤ 0.08. That includes the three frame-238 scenes (1998-10, 2006-04, 2007-07), so drifting ice makes them distinct content.
- **Rights:** I read the captured registry YAML and OGL page myself. The licence statement names the exact bucket ARN. No credentials in any script; no personal data.
- **Novelty:**
  - `novelty.py --terms radarsat scansar rgps` finds only this candidate.
  - `--url` crashed on a malformed URL in another recipe (a tool bug). A manual grep of `datasets/` and `staging/` for `radarsat` and the bucket host found nothing else.
  - `--type sar_backscatter` lists 5 existing families; the instrument line and archive have no members.
- **Volume:** the 8 samples are the most whole scenes the 1 GB cap allows (no tiling). Earlier accepted rasters set the precedent: `ctrees_ca2020_naip_tree_height_u8` (7), `mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16` (8), `pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8` (7).
- **Residual caveats:**
  - The ASF 8-bit scaling is undocumented in the COG metadata (the DN are native but uncalibrated).
  - 0 is shared between the border and any true 0 DN; none were observed inside the swath core.
  - The overviews were downloaded (about 24% of the bytes) to allow the ETag check.
