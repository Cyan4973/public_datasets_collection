# FAO GLW4 2015 livestock head-count float32 development

## Outcome

Accepted `dataverse_fao_glw4_2015_livestock_heads_f32` from the FAO Gridded
Livestock of the World v4 (reference year 2015) deposit on Harvard Dataverse.

The recipe adds the first livestock-distribution family to the corpus.
Global rasters give animals per 5-arc-minute cell for cattle, buffaloes,
sheep, goats, pigs, horses, chickens and ducks, in the two published GLW4
disaggregation methods:

- **areal-weighted (Aw)**: piecewise-constant values per admin unit;
- **dasymetric (Da)**: continuous values from a random-forest model.

The nearest local types are the f64 human-population grids
(`jrc_ghsl_pop_e2020_1km_population_grid_f64`,
`dataforgood_hrsl_v15_population_density_f64`). This recipe is therefore a
new quantity, not a new modality.

## Source and rights

- Source: Harvard Dataverse, collection `glw` → "Gridded Livestock of the World - 2015 (GLW 4)".
  There are 8 datasets, version 1.0: `doi:10.7910/DVN/` LHBICE (cattle),
  VZOYHM (sheep), CIVCPB (pigs), I1WCAB (buffaloes), SXHLF3 (chickens),
  JJGCTX (horses), YYG6ET (goats), S9ONXV (ducks).
- Files: `5_<Sp>_2015_Da.tif` and `6_<Sp>_2015_Aw.tif`, fetched by pinned
  datafile id. `sources.tsv` pins each file's id, filename, size and
  Dataverse MD5. Total download: 113,803,622 bytes.
- Excluded: the `7_*_Ps` production-system shares, `8_Areakm.tif`, the PNG
  previews and the metadata HTML. Also excluded are the GLW3 2010 rasters:
  their native type is float64 (BitsPerSample 64 range-probed on both
  `5_Ct_2010_Da.tif` and `6_Ct_2010_Aw.tif`), so adding them would be a
  width mirror.
- License: CC0 1.0. Each dataset's `latestVersion.license` is
  `{"name": "CC0 1.0", "rightsIdentifier": "CC0-1.0"}`. Files have
  `restricted=false` and anonymous access works. `download.sh` re-checks
  the license and the pinned file metadata on every run.

## Shape and conversion

- One natural record = one species/method GeoTIFF: classic little-endian
  TIFF, 4320×2160, float32 (SampleFormat 3), LZW strips, Predictor 1,
  1/12° grid anchored at (-180, 90).
- Decoding is pure standard-library TIFF/LZW. Cells matching the GDAL nodata
  float32 bit pattern `0xFF7FC99E` (-3.4e38), or NaN, are dropped. There are
  no NaN cells in any raster.
- Zeros (including -0.0) are kept. All remaining values are written
  unchanged, in row-major order (north to south, west to east), as
  little-endian float32. The nodata mask is not emitted; it can be rebuilt
  from the public source.
- Aw and Da are separate series because they are different generation
  processes and different compression regimes.

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `glw4_2015_aw_heads_per_cell_f32` | 8 | 15,555,392 | 62,221,568 |
| `glw4_2015_da_heads_per_cell_f32` | 8 | 15,555,392 | 62,221,568 |
| total | 16 | 31,110,784 | 124,443,136 |

Per-sample figures:

- Size: smallest is buffaloes (1,324,326 values), median 2,088,237.5,
  largest is cattle (2,094,204).
- Zero fraction: Aw 7.0–31.7%, Da 11.2–32.8%.
- Distinct values: Aw 0.27–0.72 M, Da 0.88–1.84 M.
- Value range: [0, 1.32e7]. The largest cells are chickens: 1.05e7 (Aw) and
  1.32e7 (Da).

Strict v2 verdict: STRONG.

| series | best_bf | top op | nearest family | fdist | gap_pct |
|---|---|---|---|---|---|
| Aw | 2.90 | `zl.sparse_num` | `lczero_test80_selfplay_mcts_policy_f32` | 0.40 | -1.02 |
| Da | 1.32 | `zl.sparse_num` | `uva_vpts_eta_f32` | 0.33 | -2.40 |

No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself and it passed. It uses an independent LZW
  decoder and a uint32 bit-pattern classifier, compares the SHA-256 of all
  16 samples, and rechecks the index and manifest totals. build.sh,
  verify.sh and glw4.py do no network I/O; `download.sh` holds no
  credentials.
- **Bytes:**
  - All 16 samples decoded with stdlib `array`.
  - Fractional head counts (non-zero integer share ≤ 0.001) using the full
    float32 exponent range, so the width is honest.
  - Aw shows runs (mean run 2.6–4.2) and Da is continuous (mean run
    1.1–1.5).
  - Global per-species sums match FAO 2015 stocks, e.g. cattle 1.456e9,
    chickens 2.187e10, horses 5.76e7. Aw and Da totals agree to within 0.02%.
  - The decoded maximum of all 16 rasters equals GDAL's stored
    `STATISTICS_MAXIMUM` to float32 rounding.
  - For Ho, Pg and Sh Da, sum/valid equals GDAL's `STATISTICS_MEAN`, so the
    valid-cell mask matches GDAL's nodata handling.
- **Rights:** read `latestVersion.license` = CC0-1.0 and `restricted=false`
  for every pinned file in all 8 Dataverse JSONs.
- **Population:** listed the GLW dataverse. It holds only the GLW3 (2010)
  and GLW4 (2015) sub-collections. All 8 GLW4 datasets are pinned, and the
  2010 rasters are float64. The 16 rasters are therefore the whole float32
  population.
- **Novelty:** `novelty.py --terms` matches only this candidate. The
  type/instrument/archive queries return 0 matches each. A grep for the 8
  DOIs over `datasets/`, `attempts/` and staging manifests finds nothing.
  `novelty.py --url` crashed on an unrelated recipe URL ("Invalid IPv6 URL"),
  which is a tool bug to fix separately.
- **Caveats recorded:**
  - The values are modelled disaggregations of census data, but they are the
    native published product.
  - There are 8 samples per series because of the source, not the recipe.
  - The 2D positions of dropped nodata cells are not emitted.
