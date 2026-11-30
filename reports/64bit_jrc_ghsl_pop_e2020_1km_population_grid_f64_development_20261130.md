# JRC GHSL GHS-POP E2020 1 km population grid float64 development

## Outcome

Accepted `jrc_ghsl_pop_e2020_1km_population_grid_f64` from the JRC Global
Human Settlement Layer open-data distribution.

This is the first gridded population product in the corpus at any width. The
nearest local material is GeoNames point populations (integer attributes of
places) and per-region census and demographic tables. Neither is a raster
field. The family is a sparse, heavy-tailed socio-demographic raster: exact
zeros on uninhabited land, a contiguous NoData plateau over ocean, and
settlement hot spots up to about 2.9e5 persons/km². That makes it unlike the
smooth physical float64 fields already held.

## Source and rights

- Product: GHS-POP R2023A V1-0, epoch E2020, 1000 m, ESRI:54009
- Directory:
  `https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2020_GLOBE_R2023A_54009_1000/V1-0/`
  (375 tile zips under `tiles/`, all last-modified 2024-09-24)
- Citation: Schiavina M., Freire S., Carioli A., MacManus K. (2023), GHS-POP
  R2023A, European Commission JRC, doi:10.2905/2FF68A52-5B5B-4A22-8F40-C41DA8332CFE
- License: CC BY 4.0. The product directory's `copyright.txt` states that any
  copyright or sui generis right on the dataset is licensed under CC BY 4.0
  (Commission Decision 2011/833/EU). `download.sh` re-fetches it and fails if
  the sentence disappears.
- Pinning: `sources.tsv` pins, for each of the 80 candidate tiles, the zip
  size, ETag, Last-Modified, member name, range length, deflate size,
  inflated TIF size, CRC32 and range SHA-256.

## Shape and conversion

Each natural record is one producer tile: one GeoTIFF of 1000 x 1000 cells.
`download.sh` range-fetches only the first zip member, the GeoTIFF local
header and deflate stream, which skips the identical per-tile PDF and XLSX.
That is 172,511,801 bytes instead of 297,294,618.

The pure-stdlib decoder:

1. inflates the member and checks its CRC32;
2. parses the classic or BigTIFF IFD (all 23 kept tiles are BigTIFF);
3. asserts BitsPerSample=64, SampleFormat=3, Compression=5 (LZW),
   Predictor=1, 256x256 internal tiles, GDAL_NODATA=-200 and a 1000 m pixel
   scale;
4. LZW-decodes the 16 blocks per tile;
5. crops the edge blocks to 232 columns or rows;
6. writes a row-major, north-to-south, little-endian float64 grid.

Values are copied bit-exactly. Native 0 (no residents) and -200 (NoData) are
kept in place. NaN, infinity, or any other negative value is fatal in both
build and verify.

Selection runs in two deterministic steps:

- **Candidate set:** the 80 zips of at least 2.5 MiB. Compressed TIF size
  tracks the number of positive cells at 6.5-8.4 bytes per positive cell, so
  no smaller zip can reach the fill rule.
- **Fill rule:** keep a tile only if its exact-0 plus NoData share is at
  most 0.65. The threshold sits in the natural gap between kept 0.646 and
  excluded 0.656. A strict 0.60 would keep 17 tiles.

## Accepted output

- Candidate tiles validated: 80 of 375
- Tiles excluded by the fill rule: 57
- Primary samples: 23 (1000 x 1000 each)
- Primary values: 23,000,000
- Primary bytes: 184,000,000
- Cell composition: exact 0 40.04%, NoData 9.96%, positive 11,501,555 values
  (50.0%)
- Maximum kept tile fill: 0.646246 (R7_C27)
- Distinct values per tile: 329,347 to 811,426
- Largest cell: 294,506.4 persons (R7_C26)
- Smallest positive cell: 1.2e-05
- Population summed over the kept tiles: 3.555 billion
- Population summed over all 80 candidates: 6.469 billion
- Float32-exact share of positive values: 9.23% overall, 4.1% to 20.6% per
  tile
- Measured breadth (zlsim): OK. Nearest family is
  `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64` at 0.0826. Series mode
  share is 0.50, below the 0.8 fill-warning threshold.

## Judge checks

- `gate.py staging/jrc_ghsl_pop_e2020_1km_population_grid_f64`: PASS, with
  no warnings.
- `verify.sh` run by the judge: PASS. All 80 members were re-decoded with
  the independent `lzw_decode_ref`, and the 23 kept tiles are byte-identical
  to the samples. The fill rule was confirmed in both directions and the
  manifest totals match.
- `build.sh` reads only the local `.data/downloads` members. The download
  log shows all 80 range SHA-256 pins validated.
- Bytes, inspected in R4_C19, R7_C26, R6_C28 and R5_C12 with stdlib
  `array`/`struct`:
  - Neighbour differences at the block seams (255/256, 511/512, 767/768)
    match the non-seam neighbours, so block placement and edge cropping are
    correct.
  - NoData is spatially contiguous (about 99% of NoData cells have a NoData
    right neighbour).
  - The only negative value is -200, and no positive value is an integer.
  - Geography is consistent with the Mollweide tile grid. R5_C12 covers the
    US Northeast, with a Manhattan-like peak of 50.3k/km² and Atlantic
    NoData in the south-east.
  - Most positive values carry 29 to 44 significant mantissa bits, so the
    float64 width is native and honest.
  - Repeated plateau values (e.g. 1.463023 appearing 1722 times in R6_C28)
    are native admin-unit disaggregation artifacts.
- Candidate-cut safety: the smallest kept zip is 3.96 MB. Tiles near the
  2.5 MiB cut are only about 15% positive.
- Rights: the downloaded `copyright.txt` was read and covers this exact
  dataset directory under CC BY 4.0. No credentials appear in any script,
  and there is no personal data (1 km modelled aggregates).
- Novelty:
  - `novelty.py --url` on the jeodpp GHSL path, with the terms
    GHSL/GHS_POP/GHS-POP/WorldPop/LandScan/gpw/sedac/kontur/population
    density, returns only this candidate.
  - `--type gridded_population_count`, `--instrument "JRC GHSL GHS-POP"` and
    `--archive jrc_ghsl_open_data` return 0/0/0.
  - The vocabulary has no gridded population entry.
