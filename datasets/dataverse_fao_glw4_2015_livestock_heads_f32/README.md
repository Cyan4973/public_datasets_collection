# FAO GLW4 2015 livestock head counts per 5-arc-minute cell (float32)

FAO's Gridded Livestock of the World v4 (GLW4) for reference year 2015,
published on Harvard Dataverse under **CC0 1.0**: global 4320 x 2160 rasters
(1/12 degree, WGS84) of animals per cell for 8 species (cattle, buffaloes,
sheep, goats, pigs, horses, chickens, ducks), each in two published
disaggregation methods:

| series | file | method | value character |
|---|---|---|---|
| `glw4_2015_aw_heads_per_cell_f32` | `6_<Sp>_2015_Aw.tif` | areal weighting: census total spread uniformly over the admin unit | piecewise constant along rows, steps with cell area per row, jumps at admin borders |
| `glw4_2015_da_heads_per_cell_f32` | `5_<Sp>_2015_Da.tif` | dasymetric: total redistributed by a random-forest density model | continuous, heavy-tailed |

One sample = one species raster = all valid (non-nodata) cells, zeros
included, in row-major order (north to south, west to east), as raw
little-endian float32. 8 samples per series, 16 in total. The two methods are
separate compression regimes, so they are separate series.

## Source and pins

- Dataverse DOIs (one per species, version 1.0): cattle `LHBICE`, sheep
  `VZOYHM`, pigs `CIVCPB`, buffaloes `I1WCAB`, chickens `SXHLF3`, horses
  `JJGCTX`, goats `YYG6ET`, ducks `S9ONXV` (prefix `doi:10.7910/DVN/`).
- `sources.tsv` pins each datafile id, filename, size and Dataverse MD5,
  resolved on 2026-12-16 from
  `https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=<doi>`.
  Files are fetched from `https://dataverse.harvard.edu/api/access/datafile/<id>`,
  113,803,622 bytes in total.
- Not fetched: `7_*_Ps` production-system rasters, `8_Areakm.tif`, PNG
  previews, the metadata HTML, and the GLW4 2010 rasters (other DOIs, native
  float64, which would be a width mirror here).

## License

Every dataset's `latestVersion.license` in the Dataverse API is
`{"name": "CC0 1.0", "uri": "http://creativecommons.org/publicdomain/zero/1.0", "rightsIdentifier": "CC0-1.0"}`.
All pinned files are unrestricted and have no guestbook. `download.sh`
re-checks the license and each file's metadata on every run.
Method reference: Gilbert et al. (2018), *Global distribution data for cattle,
buffaloes, horses, sheep, goats, pigs, chickens and ducks in 2010*, Scientific
Data 5:180227. The 2015 rasters apply the same GLW4 method to 2015 census data.

## Format facts (probed)

- Classic little-endian TIFF, one IFD. The Aw files and the chickens Da file
  have the IFD at offset 8; the other Da files have it at the end.
- 4320 x 2160, BitsPerSample 32, SampleFormat 3 (IEEE float), Compression 5
  (LZW), Predictor 1, PlanarConfiguration 1, RowsPerStrip 1 (2160 strips).
- GDAL_NODATA `-3.4e+038` (Ct, Ho, Sh) or `-3.39999999999999996e+38` (Bf, Ch,
  Dk, Gt, Pg). Both round to float32 bit pattern `0xFF7FC99E`, and
  check-download compares the tag at that level.
  ModelPixelScale is 1/12 degree, with the tiepoint at (-180, 90).
- Live strip probes (cattle, row 600): 1950 valid cells. Da had 1875 distinct
  values and Aw had 924, with long runs of identical values in Aw. The valid
  mask is the same in Aw and Da for the rows probed.

## Pipeline

- `download.sh` does the following:
  - fetches the 8 metadata JSONs and asserts CC0-1.0 plus the pinned
    id, filename, size, MD5 and unrestricted flag for each file;
  - fetches the 16 GeoTIFFs with resumable curl, retries and a pause
    between files, then checks size and MD5;
  - runs `scripts/glw4.py check-download`, which asserts every IFD and strip
    table and LZW-decodes sample strips.
- `build.sh` runs `glw4.py selftest`, then `glw4.py build`:
  - decodes each raster with the table-of-bytes LZW decoder;
  - classifies cells with float compares: nodata `-3.4e38` and NaN are
    dropped, and negative, inf or >1e9 values are fatal (sanity bound; the largest cell is ~1.05e7 chickens);
  - writes the valid cells in row-major order;
  - writes `index/<id>/samples.jsonl`, with per-sample valid, nodata, NaN and
    zero counts, zero fraction, distinct count, float32 min/max, sum and
    SHA-256, plus `filtered/<id>/build_stats.json`.
- `verify.sh` runs `glw4.py verify`:
  - re-decodes with an independent prefix/suffix-array LZW decoder;
  - classifies cells by uint32 bit pattern;
  - byte-compares every sample and re-checks the index fields, the
    degeneracy thresholds, and the manifest `sample_count` and
    `total_size_bytes` per series;
  - rejects stray files.

## Scope and expectations

- Realized: 16 samples, 15,555,392 values (62,221,568 bytes) per series,
  124,443,136 bytes in total. Valid cells per raster: 2.03-2.09 M for
  cattle, sheep, goats, pigs, horses and chickens, 1.75 M for ducks and
  1.32 M for buffaloes, whose land masks are smaller. That gives 5.3-8.4 MB
  per sample. There are no NaN cells; the Gt Da raster's stored GDAL mean of
  nan does not reflect any NaN data.
- Zero fractions: Aw 7.0-31.7% per sample (14.4% for the series), Da
  11.2-32.8% (17.9% for the series). Buffaloes are the highest in both. Every
  value is in [0, 1.32e7]. The maximum cells are chickens: 1.05e7 (Aw) and
  1.32e7 (Da).
- Distinct values per sample: Aw 0.27-0.72 M, Da 0.88-1.84 M. Despite the
  per-admin-unit constant density, Aw still varies row by row because cell
  area changes with latitude.
- Sanity check: each species' sum over all cells agrees between Aw and Da
  to better than 0.02%, since both methods preserve the census totals.
- The per-sample and per-series counts are in the index and in
  `build_stats.json`.
- Only 8 samples per series: that is the whole source population (one raster
  per species per method for 2015).

## Caveats

- The values are modeled disaggregations of census data, not direct
  observations. They are, however, the native published product.
- Dropping nodata turns the 2D grid into a 1D stream of valid cells. Row
  structure is kept implicitly through row-major order. The mask can be
  re-derived from the source raster and is not emitted.
