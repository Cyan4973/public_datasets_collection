# MODIS MOD13Q1 relative azimuth angle int16 development

## Outcome

Accepted `mpc_modis_mod13q1_relative_azimuth_angle_i16`. It collects complete
Terra MOD13Q1 Collection 6.1 16-day 250 m relative-azimuth-angle grids from
the Microsoft Planetary Computer COG mirror.

Each value is the solar azimuth minus the sensor view azimuth, in signed
hundredths of a degree. It belongs to the one Terra observation that the MOD13
constrained-view maximum-value compositing chose for that pixel. The field is
a patchwork: inside each overpass-day patch the angle varies smoothly across
the swath, and it jumps or flips sign at the day boundaries. This
observation-geometry layer is not in the corpus yet. The 10 accepted Planetary
Computer MODIS recipes all collect other products (MOD09A1 state, MOD10A1/A2
snow, MOD11A2 LST, MOD13A1 NDVI, MOD14A2 fire, MOD15A2H FPAR, MOD16A3GF ET,
MOD17A2HGF GPP, MOD21A2 emissivity). None of them uses the MOD13Q1 product or
a sun/view-geometry band.

## Source and rights

- Source: Planetary Computer STAC collection `modis-13Q1-061`. The container
  is `modiseuwest/modis-061-cogs/MOD13Q1/` and the layer
  `250m_16_days_relative_azimuth_angle`.
- Scope: 18 exact item IDs with production timestamps, resolved with STAC
  search and pinned in `sources.tsv` with byte size and Azure Content-MD5.
  Terra only: the item-ID regex rejects every `MYD13Q1` granule.
- Download: 394,689,661 bytes. Access uses an anonymous short-lived SAS token
  that `download.sh` fetches at runtime; no credential is stored.
- License: CC0 1.0. NASA Earthdata Data Use Guidance (HTTP 200,
  re-fetched by the judge) says: "Unless the content is marked with a use
  restriction or license, data provided from a NASA-led mission are licensed
  as Creative Commons Zero (CC0)." The STAC entry's `proprietary` names LP DAAC
  as licensor. This is the same chain as the accepted
  `mpc_modis_mod13a1_ndvi_i16`.
- Citation: Didan, K. (2021), MOD13Q1 V061,
  https://doi.org/10.5067/MODIS/MOD13Q1.061.

## Shape and conversion

- Natural record: one complete 4800×4800 sinusoidal tile for one 16-day
  composite period.
- Tiles: h10v04, h10v05 and h11v04 (North America); h19v04 and h20v03
  (Europe); h24v05, h25v06 and h26v05 (Asia); h12v11 (South America). The
  periods are 2023 DOY 129 (05-09..05-24) and DOY 209 (07-28..08-12).
- Tile selection: the builder chose these 9 from 20 probed candidates before
  download, with an overview-estimated fill of at most 10%.
- Decode: pure-stdlib TIFF IFD0 parse. Every file must have 4800², int16
  SampleFormat 2, Deflate, Predictor 1, 512 px tiles and GDAL nodata -4000. The
  100 tiles are inflated with exact-length checks. The 4800 = 9×512+192 edge
  padding is cropped, and the grid is written row-major (y, x) little-endian
  unchanged. Overview IFDs are ignored.
- No rescaling, resampling or fill remapping.
- Embedded HDF-EOS metadata is validated: SHORTNAME MOD13Q1, VERSIONID 61,
  Terra/MODIS, granule ID, tile, dates, long_name, units, fill, valid range,
  scale 100.

Disclosed caveats:

1. The fill value -4000 lies inside the valid range, so a genuine -40.00° angle
   cannot be told apart from fill. The source has the same ambiguity, and fill
   counts are upper bounds.
2. The angle comes from the 1 km geolocation and is stored on the 250 m grid,
   so 63–76% of pixels equal their left neighbour. This is a property of the
   source, not padding.

## Accepted output

- Primary samples: 18 (9 tiles × 2 periods)
- Values per sample: 23,040,000 (4800 × 4800)
- Primary values: 414,720,000
- Primary bytes: 829,440,000
- Value range: -18000..17999 (0.01°)
- Fill -4000: 9,474,461 values (2.28%); per sample 0.06%–12.58% (max
  h19v04)
- Distinct valid values per sample: 20,090–29,467
- Negative fraction per sample: 0.348–0.548
- Equal-to-left fraction per sample: 0.632–0.758
- Pixels changed between periods, per tile: 0.875–0.9995
- Strict v2: STRONG. Nearest neighbour `tr_ood:wan22_ti2v_vae_latent_bf16` at
  fdist 0.435 (d_bf 0.60, c_top3 0.60). best_bf 5.62 with `zl.delta_int`;
  production gap -5.54%. No redundant series, sibling clones, fill warnings
  or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed in 36 s. Every sample
  sha256 matched, and the independent second TIFF reader re-decoded every
  source byte-identically. `build_samples.py` reads only `.data/downloads`,
  after checking size, MD5 and the SHA-256 receipt, and imports no network
  modules.
- **Byte inspection:** I decoded 4 samples (h10v04 d129, h20v03 d129, h12v11
  d129, h19v04 d209) with `array` and `struct`.
  - Physically plausible bimodal forward/back-scatter clusters, roughly
    -4000/+13000 in the north and -12000/+6000 in the south. This fits Terra's
    10:30 descending geometry.
  - 130–137 distinct high bytes; the top non-fill value covers at most 0.09%
    of a sample.
  - Fill is spatially contiguous. The -4000 count is inflated over its
    neighbours -4001 and -3999, which confirms the disclosed fill/-40° clash.
  - The last row and column are real data, so the edge padding was cropped
    correctly.
  - Different tiles share no values at the same position: no near-duplicates.
- **Rights:** I re-fetched the Earthdata CC0 quote (HTTP 200) and the STAC
  providers/DOI. The LP DAAC policy page returns 503, as the builder reported.
  No SAS signature or key appears in any recipe file.
- **Novelty:** `novelty.py --terms` found only this candidate. `--url` crashes
  on a malformed URL in another recipe, so I grepped by hand:
  `modis-061-cogs/MOD13Q1/` appears in no accepted recipe. `--type
  satellite_view_geometry_raster` returned 0 entries.
- **Auxiliary-band question:** RAA is a continuous physical angle with
  magnitude and sign meaning, not a flag, ID or calendar decomposition.
  Precedent accepts product-auxiliary numeric rasters as primaries
  (`pgc_arcticdem_v41_mosaic_dem_maxdate_days_i16`,
  `mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16`,
  `mpc_modis_mod09a1_sur_refl_state_500m_u16`).
- **Sample count:** 18 is below the soft ~20, but the 1 GB cap with 46 MB
  natural records allows at most 21. The output is already about 8× the
  ~100 MB downstream sub-sample, so I did not request a repair.
