# Sentinel-2 C1 L2A Sen2Cor water vapour (WVP, 20 m) uint16 development

## Outcome

Accepted `earthsearch_s2c1_l2a_wvp_water_vapour_u16`: 16 complete Sen2Cor water-vapour grids from Sentinel-2 Collection-1 Level-2A products, as published by Element84 Earth Search.

The quantity is the per-pixel total-column atmospheric water vapour (precipitable water) that Sen2Cor retrieves from the B8A/B9 band ratio. It is stored as native uint16 counts of 0.001 cm.

No local or downstream family carries a water-vapour column raster at any width, so this is a new quantity. Two accepted recipes come from the same archive, and both hold different asset files and quantities:
- `earthsearch_s2c1_l2a_snow_probability_u8`: snow probability, same collection.
- `sentinel2_l2a_reflectance_cogs_u16`: surface reflectance from the v1 sentinel-cogs bucket.

## Source and rights

- **Collection:** Earth Search `sentinel-2-c1-l2a`, processing baseline 05.11 only. Acquisitions run from 2024-08-02 to 2025-04-06.
- **Asset:** `wvp` (`WVP.tif`, ESA product file WVP_20m). raster:bands: uint16, unit cm, scale 0.001, offset 0, nodata 0, 20 m.
- **Bucket:** `e84-earth-search-sentinel-data` (us-west-2), anonymous HTTPS, not requester-pays.
- **Pinning:** 16 objects, 756,505,542 bytes in total. Item ID, URL, size, SHA-256 (from the STAC `file:checksum`) and the producer's GDAL header statistics are pinned in `sources.tsv`, so there is no live STAC dependency at download time.
- **License:** the legal notice on the use of Copernicus Sentinel Data and Service Information, which the STAC collection links as `rel=license`. EU law grants reproduction, distribution, communication to the public, and adaptation/modification, with attribution.
- **Attribution:** "Contains modified Copernicus Sentinel data 2024-2025".

## Shape and conversion

Each natural record is one complete WVP raster of one MGRS tile acquisition: 5490x5490 = 30,140,100 uint16 values.

A pure-stdlib reader (`scripts/wvp_cog.py`) does the decode:
1. Parse the classic TIFF IFD0. The exact layout is enforced: 16-bit unsigned, Deflate, predictor 2, 512x512 tiles, GDAL_NODATA "0".
2. Inflate the 121 tiles.
3. Undo predictor 2 as a running sum modulo 2^16 along each tile row.
4. Crop the padded edge tiles.
5. Write row-major little-endian uint16.

Counts are not rescaled, resampled or remapped. Overview IFDs are ignored.

Site selection, done once at authoring time and documented in `scripts/discover.py` and `scripts/select_plan.py`:
- 16 fixed climate-regime points.
- Per point, the lowest-cloud item with cloud cover < 10%, nodata 0% and water < 5%.
- Header VALID_PERCENT must be 100 and mean must be >= 100 counts.

The v1 collection's 10980x10980 WVP is a 2x2 copy of the same field and is not used.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 16 (one per MGRS tile and site) |
| Values per sample | 30,140,100 (60,280,200 bytes) |
| Primary values | 482,241,600 |
| Primary bytes | 964,483,200 |
| Nonzero range across grids | 17 to 5012 counts |
| Scene means | 283.8 (Komi taiga, October) to 2823.2 (Thailand, March) counts |
| Distinct values per grid | 934 to 3691 |
| Nodata (0) share | 0 in every grid |
| Retrieval-default mode share | 0.29% to 4.76% (Patagonia highest) |
| Strict v2 | verdict OK; best depth-3 ratio 2.29 (`zl.delta_int`); gap_pct +0.11; nearest family `sentinel1_grd_hh_dn_u16` at fdist 0.203 |

Strict v2 reported no redundant series, sibling clones, fill warnings or interleave warnings.

Caveats:
- The description's "16 climate zones" means 16 climate-regime sites. Köppen labels repeat (Aw x3, BWh/BSh/BSk x2 each).
- Compression is nearly identical to `darpa_ih_bbswir_ingaas_frames_u16` (d_bf 0.0008), but the features differ (fdist 0.208 > 0.15).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself; PASS in 80 s. It re-decodes all 16 COGs independently, and they match byte-for-byte. Index, manifest totals and ingest_stats agree.
- **Bytes (stdlib array):**
  - On 4 samples, full-grid histograms are unimodal around the scene mean, with one retrieval-default spike and sparse tails. Levels are physically plausible.
  - The decoded nonzero min, max, mean and stddev of every grid equal the producer's GDAL STATISTICS (mean within 1e-6).
  - Tile seams are continuous: seam vs inner mean absolute difference was 40.7 vs 39.8, 39.6 vs 40.0, and 18.2 vs 18.2. Tile order and cropping are therefore correct, which a histogram check alone could not show.
  - There is no 2x2 or 3x3 nearest-neighbour replication: equal-neighbour fractions are flat across phases 2, 3 and 6.
  - Zero-delta share is 17-25%, and the mean absolute neighbour difference is 18-40 counts. This is a genuine 20 m retrieval.
  - Width is honest: maxima of 1318-5012 use the high byte.
- **Rights:**
  - The STAC collection JSON, fetched 2026-12-21, links the Copernicus legal notice as `rel=license`.
  - I read the PDF from the sentinels.copernicus.eu mirror, because the esa.int host did not resolve through the proxy. It grants (a)-(d) with the attribution notice.
  - The AWS registry lists RequesterPays False and links the same terms.
  - The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --url/--terms` shows only the archive siblings (different assets) and unrelated vapour terms (VPD, emissivity, ATMS, CrIS). I ran it through a /tmp wrapper because the tool crashes on a malformed URL in another recipe.
  - `--type/--instrument/--archive` return 0.
  - Downstream family names contain humidity profiles and RH at 32/64-bit only.
- **Volume:** 16 full tiles is the most that fits under the 1 GB cap without sharding natural records. Every downloaded pixel is kept.
