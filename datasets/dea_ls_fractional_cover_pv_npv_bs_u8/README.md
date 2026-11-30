# DEA Landsat Fractional Cover (ga_ls_fc_3 v2.5.1, Landsat-8): PV / NPV / BS percent scene rasters, uint8

Complete 30 m fractional-cover rasters from Geoscience Australia's Digital
Earth Australia (DEA) product **ga_ls_fc_3** (Landsat Fractional Cover
Collection 3). Each pixel gives the percent of ground covered by:

| series | DEA band | meaning |
|---|---|---|
| `dea_ls_fc_pv_green_vegetation_percent_u8` | `pv` | photosynthetic (green) vegetation |
| `dea_ls_fc_npv_non_green_vegetation_percent_u8` | `npv` | non-photosynthetic vegetation (litter, dry grass, dead leaves, branches) |
| `dea_ls_fc_bs_bare_soil_percent_u8` | `bs` | bare soil, rock, disturbed soil |

The values come from constrained linear spectral unmixing (JRSRP / Scarth
end-member model) of each Landsat-8 OLI NBART surface-reflectance scene.
They are native uint8 percent, nominally 0–100, occasionally a little over
100 because of model uncertainty. **255 = nodata**: in these five cloud-free
scenes it occurs only outside the rotated WRS-2 scene footprint (the corners
of the north-up UTM grid), with 2 interior 255 pixels over all scenes, and the
mask is identical across pv/npv/bs. The producer applies no water masking
("FC products have no water masking applied"), so water and other
out-of-model dark pixels carry ordinary unmixing outputs, mostly the floor
triplet PV=2, NPV=0, BS=2 (about 0.5% of valid pixels in the wheatbelt scene,
salt lakes). They are kept unchanged and not counted as missing. The fourth band, `ue` (unmixing error, a different quantity), is
neither downloaded nor emitted.

## Scope

There are five scenes, one per Australian biome, and one per WRS-2
path/row. All are Landsat-8, dataset version 2.5.1, maturity `final`,
August–October 2021 (search window June–October). Each scene gives three samples (pv, npv, bs), so there are
15 samples in total.

| region (regions.tsv) | scene | grid (h x w) | overview nodata share |
|---|---|---|---|
| central_arid_nt | ga_ls_fc_3_103077_2021-10-13_final | 7681 x 7591 | 0.282 |
| pilbara_wa | ga_ls_fc_3_111076_2021-10-21_final | 7681 x 7581 | 0.282 |
| mitchell_grass_qld | ga_ls_fc_3_098074_2021-09-24_final | 7771 x 7661 | 0.299 |
| wheatbelt_wa | ga_ls_fc_3_112081_2021-08-25_final | 7791 x 7721 | 0.304 |
| savanna_nt | ga_ls_fc_3_104071_2021-10-04_final | 7701 x 7581 | 0.285 |

- Primary output: 883,816,065 bytes, which is 294,605,355 values per series.
  Samples hold 58.2–60.2 M values each.
- Download: 347,896,106 bytes of GeoTIFFs, plus 5 `.sha1` sidecars and 5
  `stac-item.json` files of a few kB each.
- **Why only 5 scenes:** one natural record (a whole scene band) is about
  59 MB. Three bands of six scenes would exceed the 1 GB primary cap, and the
  recipe does not tile or crop scenes. Five biomes x three components is the
  largest whole-scene set under the cap.

## Homogeneity

The recipe covers one product (ga_ls_fc_3), one algorithm parameterisation
(dataset version 2.5.1), one sensor (Landsat-8 OLI), one unit (percent cover
with nodata 255) and one 30 m UTM grid convention. The three series share the
unmixing process and the unit, but each cover component is its own series.

The screener asked for "2-5-0 only" and also for "Landsat 8/9 OLI only". These
two requests conflict. DEA's product page says Landsat 5/7 are published as
2.5.0 and Landsat 8/9 as 2.5.1 ("different algorithm parameters were used"),
and the bucket folders match. The recipe therefore pins **2.5.1 and Landsat-8
only**, which keeps both intents: one version and one sensor family. Landsat-9
is excluded too, to stay on a single instrument.

## Pipeline

1. `scripts/discover.sh OUT_DIR` (authoring only, run 2026-11-30) selects the
   scenes and writes the pinned `sources.tsv`:
   - Runs a DEA Explorer STAC search per region box (`regions.tsv`):
     `platform='landsat-8' AND eo:cloud_cover<2`, one query per month,
     June–October 2021.
   - Filters client-side (`scripts/select_plan.py`): version 2.5.1, maturity
     final, `fmask:water < 1`, scene centre inside the box. Keeps the four
     distinct path/rows with the lowest cloud + water + cloud-shadow.
   - Probes each candidate with a range GET of its PV COG header and overview
     tiles only, decodes the first overview (about 960x970), and keeps the
     candidate with the lowest 255 share.
2. `download.sh` makes no live STAC call. It first validates the plan offline.
   It then curls each scene's `.sha1` sidecar and `stac-item.json`, and the
   pv/npv/bs GeoTIFFs with resumable transfers (`-C -`, stall-based abort).
   It checks:
   - each file's exact size and SHA-1 against `sources.tsv`;
   - that the producer's sidecar lists the same digest;
   - the TIFF magic and the full IFD0 layout;
   - the STAC item's platform, version, maturity, region code and
     `proj:shape`.
3. `build.sh` runs the decoder self-test (`scripts/selftest_decoder.py`:
   synthetic Deflate + predictor-2 TIFFs with partial last tile row and column,
   SHORT and LONG dimension tags, and rejection of truncated files, wrong
   predictors and wrong nodata). It then runs `scripts/build_samples.py`:
   - parses the classic TIFF IFD0 (BitsPerSample 8, SampleFormat 1,
     Compression 8, Predictor 2, 512x512 tiles, GDAL_NODATA "255");
   - zlib-inflates each tile and undoes predictor 2 (running byte sum mod 256
     per tile row);
   - crops the padded edge tiles to ImageWidth x ImageLength;
   - writes `samples/<id>/<series>/<scene>_<band>.u8` (raw uint8, row-major
     y, x) and the index `index/<id>/samples.jsonl`.
4. `verify.sh` (`scripts/verify_samples.py`) re-decodes every GeoTIFF with an
   independent decoder and requires byte equality with the sample. It
   re-checks the SHA-1, the sidecar listing, the shape, the value policy, the
   index fields, the duplicates, and the manifest per-series counts and bytes.

## Missing values and value policy (same in build and verify)

- 255 is kept in place as the missing-value sentinel. Each sample is the
  complete raster. The per-sample `nodata_share` is in the index and printed
  by verify, and any sample above 0.50 is fatal. The overview probe gave
  0.28–0.30; the realized share is 0.284–0.306, only the rotated footprint
  corners (2 interior 255 pixels over all scenes), so no sample comes close
  to the 0.8 fill flag.
- Valid values above 100 are kept unchanged. Any value from 201 to 254 is
  fatal.
- A sample needs at least 20 distinct valid values and a valid mode share of
  at most 0.50, and no grid may duplicate another.
- Build also checks that, every 97th pixel, the median of PV + NPV + BS over
  jointly valid pixels lies in 85..115 (the fractions come from one
  unmixing). It records how often the three nodata masks disagree.

## License

The license is CC BY 4.0. The DEA product page says: "© Commonwealth of
Australia (Geoscience Australia). Released under Creative Commons Attribution
4.0 International Licence." The STAC collection `ga_ls_fc_3` on
explorer.dea.ga.gov.au declares `"license": "CC-BY-4.0"`. Citation: Lymburner,
L., 2021. Geoscience Australia Landsat Fractional Cover Collection 3.
Geoscience Australia, Canberra. Landsat source data courtesy of the USGS.

## Notes and caveats

- This is a derived product (unmixing output). It is still the published,
  versioned, machine-facing raster, and the recipe applies no local remap.
- The nearest families found by the scout's feature probe were MODIS FPAR u8
  (`mpc_modis_mod15a2h_fpar_u8`, distance 0.061–0.082) and Landsat-5 MSS DN
  (about 0.1). The build-time zlsim gate decides redundancy.
- The scenes are dry-season and late-winter acquisitions from one year
  (2021). Biome diversity, not seasonal coverage, is the axis of variety.
- On jointly valid pixels PV + NPV + BS falls in 97..100 for about 99.9% of
  pixels, so the three series are near-complementary outputs of one unmixing.
  Each is still a separately published band and its own series. PV and BS
  floor at 2 in these scenes, while NPV reaches 0.
