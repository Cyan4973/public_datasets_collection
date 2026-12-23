# NOAA/NESDIS GMGSI legacy longwave-IR mosaic uint8 development

## Outcome

Accepted `noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8`. It collects complete hourly global longwave-infrared (~10.7 um) geostationary mosaics from the NESDIS Global Mosaic of Geostationary Satellite Imagery (GMGSI) legacy product `GLOBCOMPLIR_nc`. The samples are native 0-255 brightness counts stored as uint8.

How it relates to nearby families:

- It is the first 8-bit Earth geostationary IR brightness family.
- Geostationary thermal IR already exists at 16-bit (`mpc_goes18_abi_cmi_c13_fulldisk_u16`, a single-satellite full disk).
- 8-bit orbital radiance rasters also exist (`nasa_pds_themis_ir_mosaic_u8`, `mpc_landsat_c2_l1_mss_dn_u8`).
- So the novelty is `new_content_same_modality`, not a new modality.
- `ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8` is a different quantity: retrieved cloud-top pressure lookup codes, not brightness counts.

Strict v2 measured the family OK:

- best_bf 1.789, top op `zl.sparse_num`, production gap -1.95%.
- The nearest family is `local:blender_open_movies_yuv420_u8:video_luma_y_u8` at fdist 0.190, d_bf 0.589, c_top3 0.622, so it is not a clone.

## Source and rights

- Source: NOAA Open Data Dissemination bucket `noaa-gmgsi-pds`, keys `GMGSI_LW/YYYY/MM/15/HH/GLOBCOMPLIR_nc.YYYYMM15HH`, anonymous HTTPS.
- Selection: one file per calendar month, 2021-07..2025-05 (47 months), on day 15. The UTC hour is (7·i) mod 24, so all 24 hours are covered: 17z once, every other hour twice.
- The fallback rule (skip a missing, multipart-ETag or outage-sized key) was never triggered.
- Pins: size and single-part S3 ETag MD5 per file in `selection.tsv`; 339,567,675 download bytes.
- Product boundary: legacy `GLOBCOMPLIR_nc` exists 2021-07-12 00z .. 2025-06-03 20z. The later `GLOBCOMPLIR_v3r0_blend_*.nc` product, with fractional blend values, is never used. The VIS, SW and WV bands and the lat/lon variables are not emitted.
- License: the AWS Open Data registry entry `noaa-gmgsi.yaml` states "NOAA data disseminated through NODD are open to the public and can be used as desired". It requests attribution and forbids implying NOAA endorsement. The entry lists `arn:aws:s3:::noaa-gmgsi-pds` as its resource. The composite includes EUMETSAT and JMA imagery, which NOAA redistributes under this NODD statement.

## Shape and conversion

Natural record and decode:

- Natural record: one hourly NetCDF4 file, giving one 3000 x 4999 mosaic, i.e. one 14,997,000-byte sample.
- Source variable: `data`, long_name `0-255 Brightness Temperature`, units `none`, `_FillValue` -9999.
- Storage: float32 little-endian, shape (1, 3000, 4999), chunked (1, 793, 1322) as a 4x4 lattice, shuffle(4) + deflate(5), indexed by a version-1 B-tree.
- Reader: `h5lite.py`, the pure-stdlib HDF5 reader from the accepted `nsidc_g10022_poes_film_vis_brightness_counts_u8`; only its docstring differs.

Value rules:

- Every in-grid value must be an exact integer in 0..255. NaN, -9999 and fractional values are fatal.
- Edge-chunk padding outside the dataspace must equal the 9.969e36 fill, and is discarded.
- Values are re-typed to uint8 without remap or crop and written in row-major (yc, xc) order.
- The float32 storage is a widened container for 8-bit McIDAS AREA counts, so uint8 is the native width.

Degeneracy checks, fatal in check-downloads, build and verify:

- fewer than 64 distinct counts
- one count covering 80% or more of the pixels
- more than 0.5% zeros (outage)
- more than 5% of pixels in horizontal constant runs of 32 or more

Source property: 979 fixed row indices (32.6% of rows) repeat the row above. They are symmetric about the equator and denser toward the poles. This is NESDIS nearest-neighbour regridding in the distributed product, kept as-is.

## Accepted output

- Samples: 47 (one series, `lw_ir_brightness_count_u8`)
- Primary values / bytes: 704,859,000 / 704,859,000
- Sample size: 14,997,000 values each (median 14,997,000)
- Distinct counts per sample: 214..254 (median 241)
- Top-value share: 1.01%..2.41% (top values 177 ×15, 73 ×12, 71 ×7, others)
- Zero share: max 0.041%; share of 255: max 2.41%; long-run share: 0.27%..2.71%
- Pooled count quantiles (4 samples): q0.1%=15, q1%=41, q10%=74, q50=117, q90=184, q99=215
- UTC hours covered: 24
- Download: 339,567,675 bytes (47 files)

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8` PASS, no warnings.
- **Verify:** ran `bash staging/.../verify.sh` myself: exit 0. It ran the selftest, re-decoded all 47 files independently, byte-compared each sample, and confirmed the index fields, 24-hour coverage and manifest totals.
- **build.sh:** confirmed local-only, with the MD5 re-checked against `selection.tsv`. No credentials in any script.
- **Independent decode:** in two chunks of `2023111504` (interior (793,1322) and edge (2379,3966)), my own per-element `struct` un-shuffle matched the uint8 sample on 4,260 sampled pixels: 0 mismatches, 0 non-integer values, edge padding 9.969e36.
- **Plausibility:** row profiles show warm tropics at low counts and cold poles at high counts that flip with the season. The Arctic winter mode at 177-181 is a plateau spread over both polar bands, not a spike. The 255 pixels sit in the polar rows.
- **Duplicates and overlays:** no duplicate columns; 0.06% of pixels identical across 3 samples (no static overlay); 47 unique sample hashes.
- **Rights:** fetched `noaa-gmgsi.yaml` myself; the NODD statement covers the exact bucket.
- **Novelty:** `novelty.py --terms` found no GMGSI match. `--type/--instrument/--archive` gave 0/0/0. `--url` crashes on a corpus URL (Python 3.14 `urlparse`), so URL novelty was checked by grep. Relabelled `new_source` to `new_content_same_modality` because of the existing `sat_radiance_raster` families.
- **Strict v2:** driver result OK, with no redundant series, sibling clones, fill warnings or interleave warnings.
