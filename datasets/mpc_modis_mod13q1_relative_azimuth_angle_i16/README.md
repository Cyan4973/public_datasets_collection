# Terra MODIS MOD13Q1 v061 16-day 250 m relative azimuth angle (i16)

Draft recipe that collects complete, source-native `int16` grids of the
**relative azimuth angle of the VI pixel** (layer
`250m_16_days_relative_azimuth_angle`) from the Terra MODIS MOD13Q1
Collection 6.1 vegetation-index product, through the Microsoft Planetary
Computer COG mirror.

- **Quantity:** solar azimuth minus sensor view azimuth of the one Terra
  overpass that the MOD13 constrained-view-angle maximum-value compositing
  picked for each 250 m pixel of a 16-day period. Units are hundredths of a
  degree (`scale_factor 100` in the HDF divide-by convention, i.e. 0.01°),
  signed, valid `-18000..18000`.
- **Natural record:** one complete 4800 × 4800 MODIS sinusoidal tile for one
  16-day composite period (231.66 m cells).
- **Scope:** 9 land-dominant cropland tiles × two 2023 composite periods
  (DOY 129 = 2023-05-09..05-24, early season; DOY 209 = 2023-07-28..08-12,
  peak season). That gives 18 samples of 23,040,000 values each, 829,440,000
  bytes in total. The count is set by the 1 GB primary cap, because each
  natural record is 46 MB.
- **Download:** 18 COGs, 394,689,661 bytes, with sizes and Azure MD5s pinned in
  `sources.tsv`.

| continent | tiles (area) |
|---|---|
| north_america | h10v04 (northern Great Plains), h10v05 (southern Plains / mid-Mississippi), h11v04 (Corn Belt / Upper Midwest) |
| europe | h19v04 (Pannonian basin / Balkans), h20v03 (European Russia chernozem belt) |
| asia | h24v05 (Punjab / western Indo-Gangetic plain), h25v06 (Gangetic plain), h26v05 (Loess plateau / Sichuan) |
| south_america | h12v11 (Gran Chaco / Paraguay soy) |

The tiles were chosen before download from 20 probed candidates
(`scripts/probe.py`, output in `scripts/probe_candidates_20261221.tsv`). The
selection rule was an overview-estimated fill of at most 10%. Coastal or
ocean-heavy cropland tiles were rejected: North China Plain h27v05 had 18.7%
fill, h11v05 38%, h18v04 25%, h13v11 20% and h13v12 51%. The overview
estimates for the kept tiles are 0–9.75%, and h19v04 (Adriatic) is the
highest.

## Why this is a measured quantity, not padding or a proxy

RAA is a physical observation-geometry angle with full magnitude and sign
meaning. The sign separates forward scatter from back scatter, and the
magnitude is the angular distance from the solar principal plane. It is the
geometry under which the NDVI/EVI value of that same pixel was measured, and
BRDF-aware users of MOD13 consume it for that purpose. The field has a
distinctive structure:

- Every pixel inherits the geometry of whichever of the roughly 16 candidate
  days won the compositing. The grid is therefore a patchwork. Within each
  day's patch the angle varies smoothly across the swath, and it jumps at day
  boundaries and often flips sign.
- MODAPS computes the angle from the 1 km MODIS geolocation and stores it on
  the 250 m grid. It is therefore constant over 4 × 4-pixel blocks within a
  patch: on the probed h10v05 tile, about 70% of pixels equal their left
  neighbour. This replication is how the source SDS stores the field. The
  recipe does not resample or pad anything.

Probe of h10v05 DOY 209 (full file, by the scout): 25,713 distinct values,
range -18000..17999, 45.6% negative, 140 distinct high bytes, zlib-9 ratio
4.94×.

## Values and missing data

`-4000` is the product `_FillValue` and the GDAL nodata. It marks ocean,
water outside the land mask, and pixels with no retrieval, and it is kept in
place without remapping. **Caveat:** `-4000` lies inside the valid range
`-18000..18000`, so a genuine -40.00° angle cannot be told apart from fill.
Reported fill counts are an upper bound on true fill, and the source has the
same ambiguity. Build and verify reject:

- any value outside `-18000..18000`
- a `-4000` fraction above 15%
- fewer than 1000 distinct non-fill values
- a single value covering 80% or more of a sample
- duplicate grids

Verify also requires that at least 5% of pixels change between the two
periods of each tile. Per-sample fill fraction, negative fraction and
equal-to-left fraction are recorded in `samples.jsonl` and
`filtered/<id>/ingest_stats.json`.

## Homogeneity

The recipe keeps to one product (MOD13Q1 C6.1), one platform (Terra, about
10:30 descending node), one layer, one unit and scale, one fill code and one
grid. Aqua MYD13Q1 granules are rejected by name, because their afternoon
geometry is a different regime. The sibling geometry bands
(`view_zenith_angle`, `sun_zenith_angle`) and the composite-day,
VI, reflectance and QA layers are deliberately excluded.

## Pipeline

1. `download.sh` validates the pinned plan offline. It then fetches the
   anonymous container SAS token
   (`/api/sas/v1/token/modiseuwest/modis-061-cogs`) right before the
   transfers and refreshes it every 20 minutes. It downloads each COG with
   `curl -C -` resume and a stall limit (no `--max-time`) and checks size, MD5
   and TIFF magic. It then validates every file's TIFF structure and the
   embedded HDF-EOS metadata (`SHORTNAME MOD13Q1`, `VERSIONID 61`, platform
   `Terra`, sensor `MODIS`, granule ID, tile numbers, range dates, layer
   `long_name`, `units`, `_FillValue`, `valid_range`, `scale_factor`) and
   writes SHA-256 receipts.
2. `build.sh` (`scripts/build_samples.py` + `scripts/mod13q1_cog.py`) parses
   IFD0 with `struct`. It requires 4800 × 4800, BitsPerSample 16,
   SampleFormat 2, Deflate, Predictor 1, 512 px tiles and nodata -4000 on
   every file. It inflates the 100 tiles with exact-length checks and crops
   the edge-tile padding (4800 = 9 × 512 + 192). It writes
   `samples/<id>/modis_mod13q1_16day_relative_azimuth_angle_i16/<tile>_A2023<doy>_<area>_4800x4800.i16le.bin`
   and the index. Overview IFDs are ignored; they hold resampled values
   outside the valid range.
3. `verify.sh` (`scripts/verify_samples.py`) re-decodes every source with an
   independent minimal TIFF reader and requires byte-identical grids. It
   re-checks the HDF-EOS identity with a byte search, recomputes statistics
   under the same missing-value policy, and checks scope, sizes and totals
   against `manifest.toml`.

The parsers were self-tested on 18 synthetic COGs with the real IFD layout,
real metadata XML, garbage-filled edge padding and a fill band. Build and
verify agreed, and the decoded pixels matched the generator formula in the
edge tiles.

## License

NASA Earthdata *Data Use Guidance*: "Unless the content is marked with a use
restriction or license, data provided from a NASA-led mission are licensed as
Creative Commons Zero (CC0). While there are no restrictions on the use of
these data, data users are very strongly urged to cite the data used in their
work products." The STAC collection's `license` field says `proprietary`, but
it only points to the LP DAAC data-citation-and-policies page, which redirects
to that guidance. This is the same chain as the accepted
`mpc_modis_mod13a1_ndvi_i16`. Cite: Didan, K. (2021). MOD13Q1 V061.
https://doi.org/10.5067/MODIS/MOD13Q1.061

## Novelty

No local or registry recipe collects MOD13Q1, and none collects a sun/view
geometry raster. The nearest local families are the MODIS science-quantity
tiles: MOD13A1 NDVI i16 (a different product, 500 m, a different layer and
quantity), MOD11A2 LST u16, MOD16A3GF ET u16, MOD17A2HGF GPP i16 and MOD09A1
state u16. Those are smooth surface-property rasters. The RAA field is a
piecewise-smooth patchwork with 4 × 4 replication and sign flips. Strict v2
has not been run yet; the gate will decide whether its bytes are distinct.
