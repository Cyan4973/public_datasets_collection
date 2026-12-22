# HLS S30 view azimuth angle (VAA) uint16 development

## Outcome

Accepted `mpc_hls2_s30_view_azimuth_vaa_centideg_u16`. It collects complete VAA (sensor view azimuth angle) grids from NASA Harmonized Landsat Sentinel-2 v2.0 S30 granules, via the Microsoft Planetary Computer `hls2-s30` COG mirror. The values are native uint16 hundredths of a degree, with fill 40000.

Each value is the direction from a 30 m ground pixel to the Sentinel-2 MSI, clockwise from north. HLS derives it from the L1C per-detector viewing-angle grids. The field is therefore a staircase of smooth linear ramps, one per detector footprint (about 25 km wide), with abrupt jumps where the staggered odd and even detectors meet. Tiles on one side of the ground track sit in one azimuth half-plane; tiles that straddle nadir span both.

The only other view-geometry raster in the corpus is `mpc_modis_mod13q1_relative_azimuth_angle_i16`. It differs in instrument (Terra MODIS), in quantity (signed relative sun-view azimuth) and in structure (a 16-day compositing patchwork). No recipe, registry row or downstream family uses HLS.

## Source and rights

- **Source:** Planetary Computer STAC collection `hls2-s30`, container `hls2euwest.blob.core.windows.net/hls2/S30/`, asset `<item>.VAA.tif`.
- **Pinning:** 32 exact item IDs are pinned in `sources.tsv`, with byte size and Azure Content-MD5. `download.sh` also writes SHA-256 receipts.
- **Access:** an anonymous short-lived SAS token, fetched at runtime and refreshed every 20 minutes. It is never logged or stored in the recipe.
- **Download:** 32 COGs, 40,808,170 bytes.
- **License: CC0 1.0.**
  - NASA CMR `C2021957295-LPCLOUD` (HLSS30 v2.0) sets UseConstraints to the Earthdata Data Use Policy.
  - The Earthdata Data Use Guidance page says: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)."
  - HLS is processed by NASA/IMPACT and distributed by LP DAAC.
  - The Sentinel-2 L1C input is covered by the Copernicus Sentinel data legal notice: free, full and open access, including reproduction, distribution and adaptation.
- **Attribution:** "Contains modified Copernicus Sentinel data 2024".
- **Citation:** DOI 10.5067/HLS/HLSS30.002.

## Shape and conversion

- **Natural record:** one HLS S30 granule's VAA band, i.e. the complete 3660×3660 UTM 30 m MGRS tile (13,395,600 values, 26,791,200 bytes).
- **Selection:** fixed before download.
  - 52 land points were probed by STAC search. For each point the builder kept the MGRS tile with the most granules and grouped its granules by datatake time of day, as a proxy for relative orbit.
  - The lowest-fill orbit was chosen from a 64 KiB header read that includes the 229×229 overview.
  - 5 tiles were dropped for fill, and 15 passing tiles were left out to balance continents and stay under 1 GB.
- **Decode:** pure-stdlib TIFF IFD0 parse.
  - The decoder requires 3660², uint16, Deflate, Predictor 2, 256 px tiles, GDAL nodata 40000, scale 0.01 / offset 0 / `_FillValue` 40000, 30 m pixels, and a UTM zone/hemisphere matching the tile.
  - It inflates the 225 tiles with exact-length checks and undoes Predictor 2 as a running sum mod 65536.
  - It crops the 180 px edge padding and writes the grid row-major (y, x) little-endian.
- **No transformation:** no rescaling, unwrapping or fill remapping.
- **Fill:** 40000 lies outside the valid 0..36000 range, so it is unambiguous.

## Accepted output

- **Primary samples:** 32, one per distinct MGRS tile.
  - By continent: north_america 6, south_america 6, europe 6, africa 5, asia 6, oceania 3.
  - By satellite: Sentinel-2A 19, Sentinel-2B 13.
  - Acquired 2024-08-22..2024-08-31; probe latitudes -45 to 64.5.
- **Values per sample:** 13,395,600
- **Primary values:** 428,659,200
- **Primary bytes:** 857,318,400
- **Non-fill range:** 1000..32671 (10.00°..326.71°)
  - No pixel lies within 10° of north.
  - The 32,282 horizontal neighbour jumps above 180° are crossings between the two half-planes at nadir, not wraps at the 0/360° seam.
- **Fill 40000:** 62,168 values in total.
  - T31RDK 0.44% (a contiguous swath-edge wedge), T50SLF 0.03%, all others 0.
- **Distinct valid values per sample:** 3,326–15,415
- **Equal-to-left fraction:** 0.132–0.595
- **Jumps above 10° per neighbour pair:** 0.113–0.123% (about 4–5 detector boundaries per row)
- **Max mode fraction:** 0.44%
- **Strict v2: STRONG.**
  - Nearest neighbour is `local:edinburgh_ideal_household_mains_apparent_power_1hz_u16` at fdist 0.62 (d_bf 1.98, c_top3 2.17).
  - best_bf 32.3 with `zl.delta_int`; production gap -13.44%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

Disclosed caveat: T21LXF (Mato Grosso, S2A) and T35JMK (Free State, S2B) lie at a similar position relative to the ground track. 98% of co-located pixels agree within 1° (mean |diff| 0.59°), but only 0.23% are exactly equal, and the difference stream still compresses only 13.7× under zlib. They are structurally similar, not byte duplicates. All other pairs agree within 1° at no more than 52% of co-located points.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings. `check_repo_hygiene.py` passes, and `scripts/__pycache__` is gitignored.
- **Verify:** I ran `verify.sh` myself and it passed in 58 s. It recomputes statistics and re-applies Predictor 2 forward against the source tiles, without importing the build decoder. `build_samples.py` reads only `.data/downloads`, after size, MD5 and SHA-256-receipt checks, and makes no network calls. The download log shows 32 files fetched and 32 `header_ok`.
- **Independent decode:** my own struct/zlib reader decoded tiles 0, 13, 14, 112, 210 and 224 (corners, edges, interior) of T31RDK and T06WVS. All match the stored samples byte for byte, which confirms the edge cropping and the predictor handling.
- **Byte inspection:** four samples (T15TVF, T30TVK, T35LNE, T19GDL).
  - Detector jumps every ~825–830 px; ramps within each footprint.
  - Values physically consistent with descending sun-synchronous viewing geometry: west-of-track tiles near 65–137°, east-of-track tiles near 210–320°.
  - Vertical diffs mostly 0/±1/±2.
  - 34–63 distinct high bytes, and the full low-byte range is used.
  - The width is honest: native uint16, not widened.
- **Near-duplicate scan:** all 496 pairs, co-located and with horizontal shifts on a row. One structurally similar pair, disclosed above. No sha256 duplicates.
- **Rights:** I re-fetched the CMR UseConstraints, DataCenters and DOI, and the Earthdata CC0 sentence (HTTP 200 with a browser UA; plain curl gets 403). The Copernicus legal notice PDF returns HTTP 200. No SAS signature appears in recipe files or logs.
- **Novelty:** `novelty.py --terms` matched only this candidate and the MOD13Q1 RAA recipe, with no downstream matches. `--url` crashes on a malformed URL in another recipe, so I grepped by hand: no HLS host or product anywhere in `datasets/`, `attempts/dataset_status.tsv` or the ledger. `--type satellite_view_geometry_raster` returned one member, MOD13Q1 RAA; no family shares the instrument line or archive.
- **Is an angle band auxiliary metadata?** VAA is a continuous physical angle with magnitude meaning, a published band of the product, and not a flag, ID or calendar decomposition. The MOD13Q1 RAA acceptance is the direct precedent.
- **Sample count:** 32 of a possible 37 under the 1 GB cap with 26.8 MB natural records, so no repair was requested. The 10-day window has little effect on VAA, which depends on orbit and tile geometry rather than season.
