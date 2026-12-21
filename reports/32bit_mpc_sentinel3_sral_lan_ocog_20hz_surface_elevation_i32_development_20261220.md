# Sentinel-3 SRAL SR_2_LAN OCOG 20 Hz surface elevation int32 development

## Outcome

Accepted `mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32`.

It collects the Sentinel-3A/3B SRAL Ku-band SAR-mode 20 Hz corrected surface elevation from the OCOG (ice-1) retracker. The source variable is `elevation_ocog_20_ku` in the Level-2 land product SR_2_LAN, and the output is the product's native packed int32 in units of 1e-4 m.

This family is distinct from the accepted `mpc_sentinel3_sral_sar_ku_waveform_u16`. That recipe comes from the marine product (SR_2_WAT, enhanced file) and holds per-waveform-scaled echo power matrices. This recipe holds retracked, geophysically corrected surface heights from the land product. It is also distinct from `ncei_jason2_gdr_d_ku_20hz_altimeter_range_i32`, which is a satellite-to-surface range above a 1,300 km offset over the ocean.

## Source and rights

- Source: Microsoft Planetary Computer collection `sentinel-3-sral-lan-l2-netcdf`, mirrored unchanged from the Copernicus product. The blobs live under `https://sentinel3euwest.blob.core.windows.net/sentinel-3/SRAL/SR_2_LAN___/<yyyy>/<mm>/<dd>/<product>_O_NT_004.SEN3/standard_measurement.nc`.
- Access is anonymous: a short-lived SAS from the public MPC token endpoint, refreshed every 30 minutes and on retry. It is never stored in the recipe.
- Pins (`sources.tsv`): 240 files, each with STAC item id, URL, exact size and MD5. The MD5 equals the STAC `file:checksum`, which equals the Azure `Content-MD5`.
- Total download is 2,740,687,285 bytes. Files range from 5.07 to 17.34 MB, median 11.08 MB.
- License: Copernicus Sentinel Data Legal Notice, under Regulation (EU) No 377/2014 and Delegated Regulation (EU) No 1159/2013. It grants free, full and open access for:
  - reproduction
  - distribution
  - communication to the public
  - adaptation, modification and combination

  The only condition is the notice "Contains modified Copernicus Sentinel data [Year]". The STAC license field says `proprietary`, and the recipe does not rely on it.

## Shape and conversion

- Natural record: one SR_2_LAN NT half-orbit granule. It holds the land, continental-ice and adjacent-sea segments of a roughly 50-minute pass, in along-track order. One granule is one sample.
- Selection (`discover.sh`, `scripts/select_granules.py`):
  - one STAC search per month over days 1-10, filtered on `s3:continental_ice >= 30` and NT
  - a page carrying a next link is refused
  - keep `s3:sar_mode == 100` and baseline `_O_NT_004`
  - drop repeat processings of the same half-orbit
  - take 5 S3A and 5 S3B granules evenly spaced in start time, for each month from 2021-07 to 2023-06
- Decode is a pure-stdlib HDF5 reader. `h5lite.py` is copied from the accepted waveform recipe and changed only in its docstring. Each 20-record chunk is zlib-inflated and un-shuffled (4 bytes), then the chunks are placed in C order and the padded last chunk is cropped.
- Fill: records equal to `_FillValue` 2147483647 are dropped and counted per sample (`fill_count`, `fill_by_surf_type`). They are never remapped.
- Output: the stored integers are written little-endian, with no scaling, remapping or reordering.
- Download and build both reject a file unless all of these hold:
  - scale_factor 1e-4 and add_offset 0
  - fill value 2147483647
  - units `m` and the exact long_name
  - little-endian signed int32
  - shuffle+deflate filters
  - product_name ending `_O_NT_004.SEN3` and equal to the `.SEN3` directory
- Excluded:
  - `elevation_ice_sheet_20_ku`, a near-clone over ice
  - the other retrackers
  - the `range_*` and 1 Hz variables
  - the enhanced and reduced files

## Accepted output

- Primary samples: 240 (120 S3A, 120 S3B; 132 descending, 108 ascending)
- Source records: 5,341,575; fill records dropped: 230,953 (0.14-12.3% per granule)
- Primary values: 5,110,622
- Primary bytes: 20,442,488
- Values per sample: minimum 7,702, median 20,871, maximum 32,664 (30,808 to 130,656 bytes)
- Stored range: -1,569,228 to 56,757,075 counts (-156.9 m to 5,675.7 m; the extremes are OCOG outliers, kept as stored)
- Fraction of values above 1,000 m: 0.185-0.519 per granule, so no `low_ice_flag`
- IPF sources: IPF-SM-2 06.19 at LN3 (89 granules), IPF-SM-2 06.20 at PS1/PS2 (151)
- Granules with non-increasing `time_20_ku` steps: 8 (up to 16 steps each, kept in file order as stored)
- Aggregate decoded SHA-256 (samples concatenated in index order): `8c251d5cc70db79d7bb38aaf1bacb0c6367d8e3909b8f2df73289724179ec63b`
- Strict v2: OK. Nearest family is `era5_geopotential_pressure_levels_f32` (fdist 0.232, d_bf 0.21, c_top3 0.21). Own best_bf is 2.17 (`zl.sparse_num`), gap -1.6%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **gate.py**: PASS with no warnings.
- **verify.sh**: I re-ran it and it passed. The log has 240 `ok item=` lines and the final line `verify ok samples=240 bytes=20442488 values=5110622 dropped_fill=230953 low_ice_flagged=0`. verify_lan.py decodes on a second path: the creation-order link index, a streaming inflate and a lane-wise un-shuffle. It shares only the h5lite metadata walk with the build.
- **build.sh**: reads only the local `.data/downloads/<id>/nc/*.nc` files and `sources.tsv`.
- **Bytes**:
  - On 4 granules (2021-07, 2021-12, 2022-08, 2023-06), a fresh decode with fill dropped equals the emitted sample exactly.
  - Paired with `lat_20_ku` and `surf_type_20_ku`, the values make physical sense. Continental ice has a median of 2.5-3.1 km and a p95 up to 3.98 km, at 68°S to 81.4°S (Sentinel-3's coverage limit) plus Greenland. Ocean has a median between -6 and +20 m.
  - Over ice, consecutive values change smoothly from one 20 Hz record to the next.
  - About 29% of values are at or above 2^24, so the upper bytes are in use. The values have gcd 1, an LSB parity of 0.50 and a 0.10 share of multiples of 10: full 1e-4 m resolution, not widened.
  - There are no repeated 64-byte blocks across samples. Repeat ground tracks (93 distinct tracks, up to 7 cycles each) do not line up index by index.
- **Homogeneity across IPF 06.19 and 06.20**: per-sample statistics (lattice, parity, ice median, step distribution) are indistinguishable, and the attributes are identical.
- **Rights**: I opened the Copernicus legal notice PDF myself and confirmed the reproduction, distribution and adaptation grant and the attribution notice. grep finds no stored SAS signatures or keys in any script, `sources.tsv` or the manifest.
- **Novelty**: `novelty.py --terms` and `--type/--instrument/--archive` find no other use of SR_2_LAN or elevation_ocog, and no family with the same measurement type or instrument line. `--url` crashes on any URL ("Invalid IPv6 URL", a tool bug), so I grepped the manifests for the host and product path instead. The label is `new_content_same_modality`, because along-track altimetric surface height already exists as the LOLA lunar per-spot radius (i32).
- **Notes**:
  - The extraction ratio is 0.75%. That is tolerable: the kept material is raw per-record measurements, and the 1 Hz reduced file is not an alternative.
  - The README has a few stale approximate sizes ("roughly 40-140 KB", a median of 20,875). They do not affect the scope.
