# DEA Landsat Fractional Cover (ga_ls_fc_3 v2.5.1) PV/NPV/BS uint8 development

## Outcome

Accepted `dea_ls_fractional_cover_pv_npv_bs_u8` after one text-only repair
cycle. The recipe collects complete 30 m per-scene fractional-cover rasters
from Geoscience Australia's Digital Earth Australia product `ga_ls_fc_3`. Each
pixel gives a constrained linear spectral-unmixing estimate of the percent of
ground covered by green vegetation (PV), non-green vegetation (NPV) and bare
soil (BS). There are three primary series, one per published band.

The modality (a derived geo-product raster) already exists locally, for example
MODIS FPAR u8 and S2 snow probability u8. The quantity is new: sub-pixel
ground-cover end-member abundances. So is the source: no DEA or Geoscience
Australia material was anywhere in the local or downstream corpus.

Repair cycle 1 corrected the documentation only. The original text said 255
also marked fmask cloud, shadow and water pixels. The producer applies no water
masking, and the bytes show 255 only in the rotated footprint corners. The
repair also corrected the stated acquisition window and added the realized
value floors.

## Source and rights

- Source: DEA public bucket `dea-public-data` (AWS Open Data, anonymous HTTPS),
  `derivative/ga_ls_fc_3/2-5-1/<path>/<row>/<yyyy>/<mm>/<dd>/`
- Product: ga_ls_fc_3, odc:dataset_version 2.5.1 (the Landsat 8/9
  parameterisation), dea:dataset_maturity final, platform landsat-8
- Downloaded GeoTIFF bytes: 347,896,106 (15 files). Each file is pinned by size
  and SHA-1 in `sources.tsv` and cross-checked against the producer's per-dataset
  `.sha1` sidecar. STAC item metadata is checked for platform, version, maturity,
  region code and `proj:shape`.
- License: CC-BY-4.0. The DEA product page says "© Commonwealth of Australia
  (Geoscience Australia). Released under Creative Commons Attribution 4.0
  International Licence." The STAC collection `ga_ls_fc_3` declares
  `license: CC-BY-4.0`.
- Citation: Lymburner, L., 2021. Geoscience Australia Landsat Fractional Cover
  Collection 3. Landsat source data courtesy of USGS.

## Shape and conversion

Each natural record is one complete cover-component GeoTIFF of one Landsat-8
WRS-2 path/row acquisition. The full-resolution IFD0 is decoded with a
pure-stdlib reader:

- Deflate per 512x512 tile;
- horizontal predictor 2 undone as a running byte sum mod 256;
- padded edge tiles cropped;
- output written as a raw row-major (y, x) uint8 grid.

There is no rescaling or remapping. The UE (unmixing error) band is neither
downloaded nor emitted.

| region | scene | grid (h x w) | nodata share |
|---|---|---|---|
| central_arid_nt | ga_ls_fc_3_103077_2021-10-13_final | 7681 x 7591 | 0.2842 |
| pilbara_wa | ga_ls_fc_3_111076_2021-10-21_final | 7681 x 7581 | 0.2836 |
| mitchell_grass_qld | ga_ls_fc_3_098074_2021-09-24_final | 7771 x 7661 | 0.3008 |
| wheatbelt_wa | ga_ls_fc_3_112081_2021-08-25_final | 7791 x 7721 | 0.3056 |
| savanna_nt | ga_ls_fc_3_104071_2021-10-04_final | 7701 x 7581 | 0.2871 |

255 is the producer's GDAL nodata value and stays in place.

- In these cloud-free scenes it occurs only outside the rotated scene
  footprint: 2 interior pixels across all scenes, and an identical mask in all
  three bands.
- The producer applies no water masking, so salt lakes show up as the floor
  triplet PV=2/NPV=0/BS=2 (0.515% of valid pixels in the wheatbelt scene).
- Valid values above 100 come from model overshoot and are kept unchanged.

## Accepted output

- Primary samples: 15 (5 scenes x 3 series)
- Primary values = primary bytes: 883,816,065
- Per series: 294,605,355 values in 5 samples
- Sample size: 58,229,661 to 60,154,311 values, median 58,381,281
- Realized valid range: 0..127. PV and BS have a minimum of 2; NPV reaches 0.
- Over-100 share: at most 0.39% (wheatbelt PV)
- Nodata share: 0.2836 to 0.3056
- Measured breadth (zlsim): OK. Nearest families: PV to
  `noaa_asos_1min_pg1_wind_speed_u8` at 0.0863, NPV to
  `mpc_modis_mod15a2h_fpar_u8` at 0.0602, BS to `mpc_modis_mod15a2h_fpar_u8`
  at 0.0696. No fill warnings.

The sample count is bounded by the record size: one whole scene band is about
59 MB, and six scenes x three bands would exceed the 1 GB cap. Scenes are
collected whole and not tiled.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: exit 0. All 15 samples re-decode byte-exact
  with the verifier's independent decoder (it does not import `fc_cog`).
- Own tile spot check: I decoded tile (7,7) of the 098074 NPV GeoTIFF with
  separate code; 0/512 rows differ from the sample.
- Own byte inspection of all 15 grids:
  - histograms and minima match the manifest;
  - interior 255 count is 2/0/0/0/0 per scene;
  - nodata masks are identical across bands (0 mismatches over sampled pixels);
  - mean |dx|/|dy| at tile seams equals the interior, so tile assembly is
    correct;
  - PV+NPV+BS falls in 97..100 for 99.96-99.998% of jointly valid pixels in
    four scenes and 98.58% in the wheatbelt, about 99.7% pooled. The README's
    "about 99.9%" is slightly generous, but the near-complementarity claim
    holds.
- Rights: I fetched the DEA product page and the STAC collection myself. Both
  give CC-BY-4.0. The page also confirms "FC products have no water masking
  applied" and that 2-5-1 holds Landsat 8/9.
- Novelty: `novelty.py --url` (bucket prefix and product page) and `--terms`
  match only this candidate. `--type geo_product_raster` returns 16 families;
  the same instrument line and the same archive each return 0.
- Credentials: a grep of the recipe finds no tokens, keys or requester-pays.
  `build.sh` reads only local files. The discovery scripts (STAC and range GETs)
  are authoring-only.
- Repair: I checked every item of the cycle-1 instructions against the current
  `manifest.toml` and `README.md`: the missing_value_policy in all three series,
  semantic_meaning, the description window, and README items (a)-(d).
