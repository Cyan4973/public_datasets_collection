# FAO WaPOR v3 L1 dekadal relative root-zone soil moisture, whole-globe COG overview, Int16

`fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16` has one primary
series, `rsm_d_ov6_i16`. It holds 216 samples, one per dekad for the six
whole years 2019-01-D1 to 2024-12-D3, with no gaps. Each sample is 1920x960
int16 in little-endian order, 3,686,400 bytes. The planned total is
796,262,400 bytes.

## What it is

The source is FAO WaPOR v3 Level-1 **relative root-zone soil moisture**
(mapset `L1-RSM-D`, dekadal, labelled "beta product" by FAO). It is stored
as **Int16 codes**: a code times 0.001 gives relative soil moisture, where
0 means wilting point and 1000 means field capacity. -9999 is nodata. A
dekad is the 1st–10th, the 11th–20th, or the 21st to the end of the month.
Each upstream dekad is a BigTIFF COG of 122880x61440 at 300 m, about
2.85 GB. That is beyond the corpus cap, so each sample is the file's own
internal reduced-resolution overview **IFD 6**: 1920x960 over the whole
globe, about 0.1875°. This is the same convention as the accepted
`fao_wapor3_l1_monthly_npp_codes_i32`.

- **Overview provenance:** FAO/GDAL built the overview with **AVERAGE**
  resampling of the 300 m codes (gismgr mapset
  `"overviewsResamplingAlgorithm": "AVERAGE"`). It is a publisher-made,
  derived product inside the official file, in the same Int16 type and
  unit. It is not the 300 m product. The recipe does no resampling, scaling
  or remapping.
- **Values:** the author-time probe decoded 2019-01-D2, 2022-06-D3 and
  2024-07-D2.
  - Each dekad uses all 1001 codes from 0 to 1000.
  - 77–83% of valid pixels are above 255, so both bytes carry information.
  - The 0 and 1000 spikes are small. Code 0 is 0.004% (June) to 0.9%
    (January) of valid pixels, and code 1000 is about 0.8% of valid pixels.
    That is about 0.2% of all pixels each.
  - The scout card reported 0 as about 12% of pixels. That figure came from
    files before FAO's 2026-12-10 reprocessing and does not hold for the
    pinned objects.
- **Nodata:** this is a near-static land mask covering ocean, Antarctica and
  the high Arctic. The probe measured 75.246–75.248% of pixels (1,386,917 to
  1,386,941 of 1,843,200), the same mask as the WaPOR NPP recipe and below
  the 80% one-value guard. The scout card's estimate of about 66% was wrong.
  The build index records per-dekad `nodata_count`, `zero_count`,
  `full_count` (code 1000) and `valid_above_255`. `verify.sh` prints the
  collection-wide nodata range and the 0 and 1000 shares.
- **Realized build (all 216 dekads):** every dekad has all 1001 distinct
  codes, min 0 or above, and max 1000. Nodata is 1,386,917–1,386,941 pixels
  (75.25%), with two distinct mask counts. Code 0 is 0–1.5% of valid pixels
  per dekad and 0.37% over the whole collection. Code 1000 is 0.78–1.20% per
  dekad and 0.86% overall. 81.5% of valid pixels are above 255.

## Scope

The scope is 216 contiguous dekads, 2019-01-D1 to 2024-12-D3. The listing
holds 322 dekads (2018-01-D1 to 2026-12-D1, complete), but all of them would
come to about 1.19 GB, over the 1 GB cap. Six whole years keep the scope
claim exact and leave room under the cap. Every selected dekad was created
at least 60 days before the pin date, so none is still inside FAO's
near-real-time revision window.

## Pipeline

- **`discover.sh` and `scripts/discover.py`** run at author time and were
  resolved on 2026-12-21. They read the paged gismgr listing (17 pages),
  require every dekad in the range to be listed, and walk each COG's IFD
  chain with small range GETs. They pin the size, GCS md5 and generation,
  the IFD-6 offset (2459632 in every file), the sha256 of the IFD-6 tile
  table, and the prefix length. The result is `sources.tsv`.
- **`download.sh`**:
  1. Checks rights in the CKAN `package_show` record: the record name and
     title must match, with `license_id CC-BY-4.0` and the CC BY 4.0
     `license_url`.
  2. Checks the mapset JSON and the full listing: every pinned dekad must
     keep its URL and size, Int16, -9999 and scale 0.001.
  3. For each dekad, requires HEAD to match the pinned Content-Length and
     `x-goog-hash` md5. FAO reprocessed 2018-01 to 2023-08 on 2026-12-10,
     and this check catches any further reprocessing.
  4. Range-GETs `[0, prefix_bytes)`, requiring HTTP 206 and the exact
     length, with stall detection through `--speed-limit`/`--speed-time` and
     no hard `--max-time`.
  5. Runs `wapor_cog.py check-prefix`, which checks the layout, the pinned
     tile table, and the GDAL block leaders and trailers, then fully decodes
     IFD 6 against the semantic guards.

  The prefixes total 764,687,204 bytes, 3.49–3.57 MB per dekad, plus about
  0.6 MB of metadata. Each prefix is retried whole, up to 5 attempts, since
  it is only about 3.5 MB. Re-runs skip prefixes that already validate.
- **`build.sh`** uses local files only. It decodes the 32 LZW tiles of IFD 6
  (256x256 Int16), crops them to 1920x960 and writes raw little-endian int16
  to `samples/<id>/rsm_d_ov6_i16/wapor3_l1_rsm_d_<YYYY-MM-Dn>_ov6.bin`, plus
  `index/<id>/samples.jsonl`.
- **`verify.sh`** re-checks the saved rights JSON and the sha256 receipts
  of the prefixes. It then re-derives every sample with
  `scripts/verify_samples.py`, which does not import the build module and
  has its own BigTIFF walker and its own prefix/suffix-table LZW decoder.
  It byte-compares the output and re-checks:
  - values in [0, 1000] apart from -9999
  - at least 15% valid pixels, which rejects an all-nodata sample
  - no single value covering 80% or more of pixels, which rejects an
    all-one-value sample
  - at least 500 distinct valid codes
  - valid codes above 255 in every sample
  - distinct content across samples
  - the index fields and the manifest totals
- **Decoder checks:** both LZW decoders pass self-tests on synthetic
  streams, covering the KwKwK case, clears and 12-bit saturation. The build
  decoder also passes on a synthetic tiled Int16 BigTIFF with GDAL leaders,
  trailers and edge padding. At author time, both decoders produced
  identical bytes on the three real probe prefixes.

## Rights

- **Licence grant:** FAO Data Catalog record
  `d9848b20-c14c-4c7f-8c2e-abdb5a817fcc` (CKAN id
  `924f5308-20a4-4234-bcb5-c9c4767016a3`), "Relative root zone soil moisture
  - beta product (Global - Dekadal - 300 m) - WaPOR v3". It gives
  `license_id` `CC-BY-4.0`, the licence title "Creative Commons Attribution
  4.0 International", and the licence URL
  https://creativecommons.org/licenses/by/4.0/. The record text says
  "Creative Commons Attribution 4.0 International licence (CC-BY-4.0)".
- **Caveat:** as with the accepted NPP record, the embedded ISO body also
  carries a stray `license_id "CC BY-SA 4.0"`. Either licence is
  permissive. The 20 m Level-3 RSM products, which are CC BY-SA, are not
  used.
- **FAO database terms of use:** WaPOR is listed in Annex 1 under CC BY 4.0.
  The terms add these conditions: do not misrepresent the data, do not imply
  FAO endorsement, and do not use the data to promote a commercial
  enterprise.

## Risks and caveats

- **Beta product and reprocessing:** FAO re-uploaded 168 of the 216 pinned
  objects on 2026-12-10, covering 2019 to mid-2023. The 2024 objects keep
  their 2024 uploads. If FAO reprocesses again, the md5 pins fail loudly and
  `discover.sh` must be re-run.
- **Overview, not full resolution:** the AVERAGE overview is smoother than
  the 300 m product.
- **Novelty:** this uses the same archive and overview convention as the
  accepted WaPOR NPP recipe (int32). Here the quantity (relative soil
  moisture), the width (16-bit) and the time step (dekadal) are different,
  but the land mask is the same. The nearest local soil-moisture family is
  `esacci_sm_combined_daily_soil_moisture_f32` (microwave volumetric,
  32-bit). Strict v2 (build phase, 2026-12-21) returned **STRONG**: no clone
  at 16 bits. The nearest neighbours are OISST v2.1 daily SST i16 (fdist 0.60,
  d_bf 0.51), the SDO/HMI dopplergram i16 (fdist 0.75) and the CTU-UHB CTG FHR
  u16 (fdist 0.75, d_bf 0.07). All MODIS i16/u16 rasters and the gNATSGO
  root-zone water storage i16 have fdist ≥ 0.80. The best depth-3 ratio is
  7.23 (top op `delta_int`), with the production gap at +1.9%. The mode share
  (nodata) is 0.66 of sampled elements, so there is no fill warning.
