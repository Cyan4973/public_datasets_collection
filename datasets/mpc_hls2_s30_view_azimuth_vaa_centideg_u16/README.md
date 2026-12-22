# NASA HLS S30 v2.0 Sentinel-2 MSI view azimuth angle (VAA), uint16 centidegrees

Draft recipe that collects complete, source-native `uint16` grids of the
**sensor view azimuth angle** band (`VAA`) of NASA Harmonized Landsat
Sentinel-2 v2.0 S30 granules (Sentinel-2A/2B MSI), through the Microsoft
Planetary Computer `hls2-s30` COG mirror.

- **Quantity:** direction from each 30 m ground pixel to the Sentinel-2 MSI,
  clockwise from north, in hundredths of a degree (`scale_factor 0.01`,
  `add_offset 0`), unsigned, valid `0..36000`, `_FillValue 40000`.
- **Natural record:** one HLS S30 granule = one complete 3660 × 3660 MGRS tile
  acquisition (UTM, 30 m) of the VAA band: 13,395,600 values, 26,791,200 bytes.
- **Scope:** 32 granules, one per distinct MGRS tile, Sentinel-2A (19) and
  Sentinel-2B (13), acquired 2024-08-22..2024-08-31, latitudes −45° to 64.5°:
  north_america 6, south_america 6, europe 6, africa 5, asia 6, oceania 3.
  Primary output 857,318,400 bytes.
- **Download:** 32 COGs, 40,808,170 bytes, sizes and Azure Content-MD5 pinned in
  `sources.tsv`.

## Why this material

Sentinel-2 MSI is a push-broom imager with 12 detector modules per band,
arranged in two staggered rows (odd/even) that look slightly forward and
backward along track. HLS derives per-pixel view angles from the L1C
per-detector viewing-angle grids, so a VAA tile is a **staircase of smooth
linear ramps (one per detector footprint) with abrupt jumps at detector
boundaries**, e.g. along a row of T15TVF:
`11393 11399 11405 … 11692 11701 11707 11707 11707 | 9043 9043 9035 9027 …`.
Tiles on one side of the ground track stay in one azimuth half-plane (probe
overviews: T30TVK 1829..14137, T35LNE 21114..32009), while near-nadir tiles
span both (≈1000..32500). The published COG compresses ~19× (Deflate +
predictor), which is the intended structured, low-entropy regime.

**Novelty.** The only other view-geometry raster in the corpus is
`mpc_modis_mod13q1_relative_azimuth_angle_i16`: a different instrument
(Terra MODIS), a different quantity (signed *relative* sun–view azimuth), and a
different structure (16-day compositing patchwork of daily swaths, replicated
4 × 4 from 1 km geolocation). Sentinel-2 recipes in the corpus
(`sentinel2_l2a_reflectance_cogs_u16`, `earthsearch_s2c1_l2a_wvp_water_vapour_u16`,
`sentinel2_l2a_scene_classification_u8`, `earthsearch_s2c1_l2a_snow_probability_u8`)
carry no angle band. No recipe, registry row or ledger row used HLS before
this candidate. Only VAA is emitted: SAA/SZA are smooth solar fields, and VZA
is an ultra-smooth sibling of the same detector geometry (one representative
per regime).

## Granule selection (fixed before download)

`scripts/probe.py` (documentation only) queried STAC `/search` for 52 land
points spread over six continents (June–August 2024). For each point it kept
the MGRS tile with most granules, grouped that tile's granules by datatake
time-of-day (a relative-orbit proxy), read only the first 64 KiB of the VAA
COG of the newest granule per group (header + 229 × 229 NEAREST overview),
and kept the orbit with the lowest overview fill. Result:
`scripts/probe_candidates_20261221.tsv`.

- 47 of 52 tiles had a full-coverage orbit (overview fill ≤ 2%). Dropped for
  fill: Mexican plateau T13QGE 3.2%, Amazon T20MMV 2.9%, Congo T34MGC 52%,
  Saudi Najd T38RMN 25%, NSW T55HDD 5.8%. Swath-edge orbits over the same
  tiles are typically 20–93% fill and were never selected.
- 32 were kept to balance continents and stay well under 1 GB (each sample is
  26.8 MB, so the cap allows at most 37). All kept granules have overview
  fill ≤ 0.49%.
- One granule per tile, so no two samples repeat the same tile/orbit angle
  map. Sentinel-2A and 2B share the same MSI design, product lattice, scale
  and fill, so mixing them keeps the family homogeneous.

## Values and missing data

`40000` is the product `_FillValue` and GDAL nodata (outside the swath). It is
kept in place, and it is unambiguous because it lies outside `0..36000`. Build
and verify reject:

- any non-fill value outside `0..36000`
- a `40000` fraction above 5%
- fewer than 1000 distinct non-fill values
- a single value covering 80% or more of a sample
- duplicate grids

**Azimuth wrap.** Values are not unwrapped. Pixels within 10° of north
(`< 1000` or `> 35000`) and horizontal neighbour jumps greater than 180°
(`wrap_jump_pairs`) are counted per sample in `samples.jsonl` and summed in
`filtered/<id>/ingest_stats.json`. Realized build: `wrap_low_count` and
`wrap_high_count` are 0 in all 32 samples (non-fill values span 10.00°..326.71°),
so no pixel lies near the 0/360° seam. `wrap_jump_pairs` sums to 32,282 neighbour
pairs (of ~428 M): these are not seam wraps but the expected jumps between the
two azimuth half-planes where a tile straddles the ground track (nadir), e.g.
~20° on one side and ~200° on the other.

Index `min`/`max` are computed from the stored `uint16` values (`max` is
40000 when any fill pixel is present); `valid_min`/`valid_max` exclude fill.

## Decode

Pure standard-library Python (`scripts/hls_cog.py`): parse the little-endian
classic TIFF IFD0 (3660 × 3660, 16-bit unsigned, Deflate, Predictor 2,
256 × 256 tiles), check GDAL metadata (scale 0.01, offset 0.0, fill 40000),
pixel size 30 m, the four NEAREST overviews (1830/915/458/229) and the UTM
zone/hemisphere implied by the MGRS tile. Each tile is inflated with
exact-length checks, Predictor 2 is undone as a running sum mod 65536 along
each tile row, and the 180-pixel edge padding (3660 = 14 × 256 + 76) is
cropped. Self-tested on a synthetic 3660 × 3660 COG with the exact layout
(values including 0, 35999, 36000 and fill) and on a real 229 × 229 overview.

`scripts/verify_samples.py` does not import the decoder. It reads IFD0
independently, inflates each tile, re-applies Predictor 2 **forward** to the
stored sample (first value, then successive differences mod 2¹⁶) and requires
an exact match with the inflated tile bytes over the cropped grid. It also
recomputes all statistics and checks scope against `manifest.toml` and
`sources.tsv`.

## Access and license

- Anonymous SAS signature from
  `https://planetarycomputer.microsoft.com/api/sas/v1/token/hls2-s30`, fetched
  by `download.sh` right before the transfers and refreshed every 20 minutes.
  It is never logged.
- License: NASA CMR collection `C2021957295-LPCLOUD` (HLSS30 v2.0) points to
  the Earthdata data-use policy: *"Unless the content is marked with a use
  restriction or license, data provided from a NASA-led mission are licensed
  as Creative Commons Zero (CC0)."* The Sentinel-2 input is covered by the
  Copernicus Sentinel data legal notice (free, full and open; reproduction,
  distribution, adaptation). Cite DOI 10.5067/HLS/HLSS30.002 and include
  "Contains modified Copernicus Sentinel data 2024".

## Files

- `sources.tsv`: the 32 pinned granules (continent, area, probe point, tile,
  platform, datetime, item id, size, Content-MD5, overview fill, URL)
- `scripts/probe.py`, `scripts/probe_candidates_20261221.tsv`: selection record
- `scripts/hls_cog.py`: decoder and header check
- `scripts/build_samples.py`, `scripts/verify_samples.py`
