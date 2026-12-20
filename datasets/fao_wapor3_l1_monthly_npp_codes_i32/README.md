# FAO WaPOR v3 L1 monthly Net Primary Production, whole-globe COG overview, Int32

`fao_wapor3_l1_monthly_npp_codes_i32`: one primary series, `npp_m_ov6_i32`.
It holds 105 samples, one per month from 2018-01 to 2026-09. Each sample is
1920x960 int32 in little-endian order, 7,372,800 bytes. The total is
774,144,000 bytes.

## What it is

FAO WaPOR v3 Level-1 **Net Primary Production** (mapset `L1-NPP-M`), stored
in the source as **Int32 codes**. A code times 0.001 gives gC/m²/month, and
-9999 is nodata. Each upstream month is a BigTIFF COG of 122880x61440 at
300 m, 3.4 to 5.9 GB. That is beyond the corpus cap, so each sample is the
file's own internal reduced-resolution overview **IFD 6**: 1920x960 over the
whole globe, about 0.1875°.

- **Overview provenance (honest framing):** FAO/GDAL built this overview
  with **AVERAGE** resampling of the 300 m codes. The gismgr mapset and
  raster JSON state `"overviewsResamplingAlgorithm": "AVERAGE"`; the TIFF
  itself records only SCALE/OFFSET in GDAL_METADATA. The overview is
  therefore a derived product, but it is made by the publisher and stored in
  the official file in the same unit and Int32 type. It is **not** the 300 m
  product, and this recipe does no resampling itself.
- **Width:** across the 105 built months, the per-month maximum code runs
  from 181,083 to 286,396. Between 14.3% and 42.3% of valid pixels exceed
  65535, so the upper bytes are used. Each month has 89,566 to 157,439
  distinct valid codes.
- **Nodata:** a nearly static land mask that covers ocean, Antarctica and
  latitudes north of about 80.8°N. It has 6 variants across the 105 months:
  1,386,929 to 1,387,018 of 1,843,200 pixels (75.246% to 75.251%). 1,386,971
  pixels is the most common count, in 67 months. Every month is below the
  80% one-value guard. Boreal winter shows up as exact zeros (8.5% to 36.2%
  of valid pixels), not as extra nodata, so no month was skipped. Edge-tile
  padding is cropped and never counts as fill.

## Realized build (2026-12-20)

- `build.sh` and `verify.sh` pass: 105 samples, 774,144,000 bytes. The
  independent decoder in `verify.sh` re-derives every sample byte-identically.
- `tools/autocollect/gate.py` passes with no warnings.
- `strict_v2.py gate` gives verdict STRONG with no clones. The nearest
  neighbour is `noaa_psl_cpc_conus_unified_daily_precip_f32` (fdist 0.906,
  d_bf 0.153, c_top3 0.260). The best depth-3 ratio is 7.63, with top
  operation `zl.tokenize_numeric_sorted`, and the production gap is -4.9%.
  The sampled mode share is 0.663 (the nodata value), below the 0.80 fill
  warning.

## Pipeline

- `discover.sh` and `scripts/discover.py` ran at author time, on
  2026-12-20. They read the paged gismgr listing (107 rasters, 2018-01 to
  2026-11) and keep months whose catalog `created` date is at least 60 days
  before the pin date. FAO revises near-real-time months for about 2 months,
  so 2026-10 and 2026-11 are excluded. For each kept month they then walk the
  COG IFD chain with small range GETs to pin the object size, GCS md5 and
  generation, the IFD-6 offset (2459632 in every file), the sha256 of the
  IFD-6 tile table, and the prefix length. The output is `sources.tsv`.
- `download.sh` checks rights first: the CKAN record must still say
  `license_id CC-BY-4.0`. It then checks the mapset JSON and the full
  listing: every pinned month must keep its URL and size. For each month,
  HEAD must match the pinned Content-Length and `x-goog-hash` md5. The script
  then range-GETs `[0, prefix_bytes)`, requires HTTP 206 and the exact
  length, and runs `wapor_cog.py check-prefix`, which validates the layout
  and fully decodes IFD 6 against the semantic guards. The total is
  427,548,608 bytes, 3.70 to 4.40 MB per month. It works because the GDAL
  COG layout (`IFDS_BEFORE_DATA`, smallest overview first) puts the IFDs,
  tile tables and the IFD 9..6 tiles at the head of the file.
- `build.sh` uses local files only. It decodes the 32 LZW tiles of IFD 6
  (256x256), crops to 1920x960 and writes raw little-endian int32 to
  `samples/<id>/npp_m_ov6_i32/wapor3_l1_npp_m_<YYYY-MM>_ov6.bin`, plus
  `index/<id>/samples.jsonl`. The index records per-sample nodata, zero,
  distinct, min, max, >65535 counts and sha256.
- `verify.sh` re-checks the saved rights JSON and the prefix sha256
  receipts. It then re-derives every sample with `scripts/verify_samples.py`,
  which does not import the build module and has its own BigTIFF walker and
  its own prefix/suffix-table LZW decoder. It byte-compares the result and
  re-checks the guards, the index fields and the manifest totals.
- Both LZW decoders are self-tested on synthetic streams: the KwKwK case,
  clears and 12-bit saturation, plus a synthetic tiled BigTIFF with GDAL
  leaders/trailers and edge padding. They were cross-checked to give
  identical bytes on real 2018-01 and 2020-07 prefixes.

## Rights

- **License grant:** the FAO Data Catalog record
  `bf0ced30-742b-43a6-8756-6b21f6f78788` (CKAN id
  `08019774-6e4b-4a03-97d1-b14c479f82eb`) gives `license_id` `CC-BY-4.0` and
  the ISO constraint "This work is made available under the Creative Commons
  Attribution 4.0 International licence (CC-BY-4.0)".
- **Caveat:** the embedded ISO body also has a stray
  `resourceConstraints.license_id: "CC BY-SA 4.0"`. Either licence is
  permissive.
- **FAO database terms of use** add four clauses: do not falsify or
  misrepresent the data; do not imply FAO participation or endorsement; do
  not use the data for, or in conjunction with, promoting a commercial
  enterprise; and check the metadata for third-party restrictions (none are
  stated here).
- **Citation:** "FAO WaPOR database … Licence: CC-BY-4.0" (see
  `manifest.toml`).

## Risks and caveats

- **Upstream reprocessing:** FAO re-uploaded 2018-01 through 2023-08 on
  2026-12-11; 2018-10 was updated again on 2026-12-15. 2023-09 onward kept
  their earlier uploads. If FAO re-uploads more months, the md5 pins fail
  loudly and `discover.sh` must be re-run. The pinned set may mix two upload
  batches of the same v3 product; the catalog exposes no per-file processing
  version.
- **Overview, not full resolution:** each sample is FAO's AVERAGE overview,
  which is smoother than the 300 m product. It does stay native Int32 codes.
