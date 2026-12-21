# FAO WaPOR v3 L1 dekadal relative soil moisture int16 development

## Outcome

Accepted `fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16` from the
official FAO WaPOR v3 Level-1 mapset `L1-RSM-D`: dekadal relative root-zone
soil moisture, labelled a "beta product" by FAO.

This family is distinct from the accepted `fao_wapor3_l1_monthly_npp_codes_i32`.
The two share the FAO GCS bucket and the COG-overview convention, but this
recipe reads different files (mapset L1-RSM-D, not L1-NPP-M). It also differs
in quantity (relative soil moisture, not net primary production), cadence
(dekadal, not monthly) and width (native Int16, not Int32). No relative or
root-zone soil-moisture family exists locally or downstream at any width. At
16 bits the corpus had no gridded soil moisture. The only soil-moisture grid
is ESA CCI volumetric microwave at float32.

## Source and rights

- Source: FAO public GCS bucket `fao-gismgr-wapor-3-data`, objects
  `DATA/WAPOR-3/MAPSET/L1-RSM-D/WAPOR-3.L1-RSM-D.<YYYY-MM-Dn>.tif`. These are
  BigTIFF COGs of 122880x61440 at 300 m, about 2.85 GB each, resolved
  through the FAO gismgr catalog API.
- Pinning: each of the 216 objects is pinned by Content-Length, GCS md5,
  generation, IFD-6 offset, IFD-6 tile-table sha256 and prefix length
  (`sources.tsv`, resolved 2026-12-21). HEAD must match before each range GET.
- Downloaded: 764,687,204 prefix bytes (3,490,238 to 3,566,375 per dekad),
  plus about 0.6 MB of catalog metadata.
- License: CC BY 4.0. The FAO Data Catalog (CKAN) record
  `d9848b20-c14c-4c7f-8c2e-abdb5a817fcc`, "Relative root zone soil moisture -
  beta product (Global - Dekadal - 300 m) - WaPOR v3", gives
  `license_id CC-BY-4.0` and
  `license_url https://creativecommons.org/licenses/by/4.0/`, and its
  citation text says "Licence: CC-BY-4.0".
- FAO database terms of use list WaPOR in Annex 1 under the default CC BY
  4.0. They add: no misrepresentation, no implied FAO endorsement, and no use
  for promoting a commercial enterprise.
- Caveat: the embedded ISO body carries a stray `CC BY-SA 4.0` string. The
  accepted NPP record has the same caveat. Both licences are permissive.

## Shape and conversion

Each natural record is one global dekadal RSM raster. The full 300 m grid
exceeds the corpus cap, so each sample is the COG's own internal
reduced-resolution overview IFD 6: 1920x960, about 0.1875°, built by FAO/GDAL
with AVERAGE resampling. It is stored in the file as Int16 (SampleFormat 2),
LZW, with no predictor, GDAL SCALE 0.001 and OFFSET 0, and NODATA -9999.

The recipe parses the BigTIFF IFD chain and LZW-decodes the 32 tiles of
256x256. It crops the right and bottom edge-tile padding and writes raw
little-endian int16, north row first. It does no rescaling, no resampling
and no nodata remap; -9999 stays in place. Codes are permille of available
water: 0 = wilting point, 1000 = field capacity.

## Accepted output

- Samples: 216, one per dekad, 2019-01-D1 to 2024-12-D3, contiguous
- Sample shape: 960 x 1920 int16, 3,686,400 bytes each
- Primary values: 398,131,200
- Primary bytes: 796,262,400
- Median sample: 1,843,200 values
- Distinct valid codes: 1001 (0..1000) in every dekad
- Nodata (-9999): 1,386,917 or 1,386,941 pixels per dekad (75.25%), the
  same land mask as the NPP recipe, with two distinct counts
- Code 0: 0.37% of valid pixels overall (0–1.5% per dekad)
- Code 1000: 0.86% of valid pixels overall (0.78–1.20% per dekad)
- Valid pixels above 255: 81.5%
- Strict v2: STRONG
  - nearest family: `tr_ood:oisst_v21_sst_daily_i16`, fdist 0.60, d_bf 0.51
  - best depth-3 ratio 7.23, top op `delta_int`, production gap +1.9%
  - no redundant series, no sibling clones, no fill or interleave warnings

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, re-run by the judge: passes. The rights JSON and the 216
  prefix sha256 receipts check out. The independent decoder
  (`verify_samples.py`, its own BigTIFF walker and prefix/suffix-table LZW)
  re-derives all 216 samples byte for byte, and the value guards, index
  fields and manifest totals all match.
- `build.sh` reads local files only; no network code in build or verify.
- Bytes, inspected with stdlib `struct` and `array` on 4 dekads:
  - The value range, quantiles (median about 540–600) and high-byte usage
    match the claims.
  - A coarse map of one dekad looks physically right: Sahara and Arabia
    dry, boreal belt and Amazon wet, oceans and Antarctica nodata.
  - Consecutive dekads have only 2–5% identical pixels, with mean |Δ| of
    33–46 permille, so they are not near-duplicates.
- TIFF header, parsed directly: SampleFormat 2, 16 bits, LZW, Predictor 1,
  scale 0.001, IFD 6 is 1920x960 with NewSubfileType 1.
- Homogeneity, checked by tabulating per-dekad mean and zero share by year:
  - The seasonal cycle is coherent across 2019–2024.
  - 2023-08-D2 to 2023-10-D3 sits 70–90 permille below other years. The
    pattern is broad (Siberia, Canada, southern Africa, Australia), not
    tile-shaped, and does not line up with the reprocessing boundary. It is
    a content anomaly in the published product.
  - The 48 objects FAO did not re-upload (2023-09 onward) show slightly
    lower winter zero shares, and the mask differs by 24 pixels. Unit,
    scale and product are the same, so this is acceptable.
- Rights: the live CKAN record was re-fetched (CC-BY-4.0) and the FAO DB
  terms page checked (WaPOR is in Annex 1 under CC BY 4.0). A live HEAD of
  2022-06-D3 matches its pinned size, md5 and generation.
- Novelty: `novelty.py` crashes with "Invalid IPv6 URL" because of a
  malformed URL in another recipe, so it was run through a wrapper in
  `/tmp/autocollect/` that tolerates it.
  - The only same-path match is the 32-bit WaPOR NPP recipe, with a
    different mapset, files and quantity.
  - There is no RSM anywhere, and no downstream term match.
  - `soil_moisture_grid` otherwise exists only at 32 bits.
