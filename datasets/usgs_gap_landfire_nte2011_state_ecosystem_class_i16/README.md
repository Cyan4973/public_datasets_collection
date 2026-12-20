# USGS GAP/LANDFIRE National Terrestrial Ecosystems 2011: state rasters, int16 class codes

The USGS Gap Analysis Program's **GAP/LANDFIRE National Terrestrial Ecosystems
2011, version 3.0** is a 30 m, Landsat-based classification of the
conterminous US. It uses a 584-class legend of NatureServe ecological systems
plus NVC-based developed, agricultural, disturbed and water classes.
ScienceBase item
[592f007de4b0e9bd0ea793c2](https://www.sciencebase.gov/catalog/item/592f007de4b0e9bd0ea793c2)
publishes one producer-made subset per state, `gaplf2011lc_v30_<ST>.zip`. Each
zip holds a single-band **int16** GeoTIFF (LZW, 128x128 tiles,
`GDAL_NODATA=-32768`) in NAD83 Albers at 30 m.

This recipe collects **whole state rasters**, one per sample, and keeps the
native int16 class codes unchanged. Codes above 255 (556-584: developed,
agriculture, water) are common, so 16 bits is the honest native width.

## Scope

The scope is the nine state rasters with the smallest decoded size (W×H×2,
taken from each TIFF header), ordered by size:

| state | width × height | decoded bytes |
|---|---|---|
| DC | 623 × 746 | 929,516 |
| RI | 2919 × 3664 | 21,390,432 |
| DE | 3247 × 5132 | 33,327,208 |
| CT | 5087 × 5090 | 51,785,660 |
| NJ | 4094 × 9416 | 77,098,208 |
| VT | 5016 × 9362 | 93,919,584 |
| NH | 5267 × 10197 | 107,415,198 |
| MA | 10398 × 6108 | 127,021,968 |
| MD | 13515 × 6974 | 188,507,220 |

The total is 9 samples, 350,697,497 int16 values and 701,394,994 bytes, from
67,924,192 bytes of zips. The next state by size is Indiana (287 MB, Midwest).
Adding it would bring the total to 988.8 MB, right at the 1 GB cap, so the
scope stops at this contiguous Northeastern / Mid-Atlantic block. Larger
states are each hundreds of MB to several GB decoded, and the recipe never
tiles or crops a state.

## Files

- `states.tsv` pins each state's zip name, ScienceBase `__disk__` URL, exact
  size, MD5 (the only checksum ScienceBase publishes) and TIFF dimensions.
- `download.sh`:
  - Fetches the item JSON and checks that every pinned name, size, MD5 and
    URL is still listed.
  - Fetches each zip whole with curl, retried and stall-bounded. ScienceBase
    ignores `Range`, so a `.part` file is restarted rather than resumed.
  - Checks size and MD5, that `gaplf2011lc_v30_<st>.tif` is present and
    stored, the TIFF header (II/42, BitsPerSample 16, SampleFormat 2,
    Compression 5, Predictor 1, 128×128 tiles, 30 m pixel scale, nodata
    -32768) and the pinned dimensions.
- `build.sh` runs the decoder self-test, then decodes every state with
  `scripts/gaplf_tiff.py build`.
- `verify.sh` runs `scripts/gaplf_tiff.py verify`. For each state it:
  - checks the raster geometry against the TIFF header
  - recomputes nodata count, min/max and distinct classes from the stored
    int16 values
  - requires the class histogram to equal exactly the producer's raster
    attribute table (`gaplf2011lc_v30_<st>.tif.vat.dbf`, VALUE/COUNT), which
    is an independent producer-side check
  - re-decodes the TIFF and compares SHA-256
  - rejects fill above 80 %, out-of-legend values and degenerate rasters
  - checks sample count and total bytes against the manifest

## Decoding

`scripts/gaplf_tiff.py` is pure standard library:

- **TIFF LZW**: MSB-first codes of 9 to 12 bits, Clear 256, EOI 257. With
  libtiff's "early change", the code width grows when the table reaches 511,
  1023 or 2047 entries. Each tile is an independent strip that must decode
  to exactly 128×128×2 = 32,768 bytes.
- **EOI quirk**: the producer's encoder writes the final EOI at the width
  *before* the last width bump. Some tiles end exactly at the 511-entry
  boundary. So, like libtiff, the decoder stops once the expected tile size
  is produced, and then requires EOI at the current or the previous width.
  The self-test covers both EOI conventions, including the boundary case.
- **Assembly**: tiles are placed in row-major tile order, edge tiles are
  cropped to ImageWidth × ImageLength, and the int16 bytes are copied
  unchanged (the TIFF is little-endian).
- **Self-test**: covers LZW round trips against a reference encoder that
  mirrors libtiff, a hand-built code stream, truncated-stream rejection, a
  synthetic tiled TIFF with cropped edges, the Predictor-2 guard and the DBF
  parser.
- **Real data**: the DC raster decodes to a histogram identical to its VAT
  (27 classes, 57.7 % nodata).

## Missing values

-32768 (outside the state boundary) is kept in place. `samples.jsonl` reports
`nodata_count` and `nodata_fraction` per state. Coastal and irregular states
carry heavy fill: realized nodata fractions are DC 0.577, RI 0.466,
DE 0.568, CT 0.383, NJ 0.356, VT 0.408, NH 0.499, MA 0.534 and MD 0.622. The
largest single-value share is 0.62 (Strict v2 `mode_share`), below the 0.80
fill-warning threshold. A state above 80 % fill would be dropped whole; none
reached that.

Code 0 is the producer's own background / unlabeled class: row 0 of the
national attribute table, with no NVC or ecological-system name. It also
appears inside some state boundaries, is listed in each state's VAT, and is
kept as is. Its pixel counts are tiny: MA 2,612, RI 874, NH 666, NJ 317,
MD 6, VT 1, and 0 in CT, DC and DE.

## Build results (2026-12-20)

- build: 9 samples, 350,697,497 values, 701,394,994 bytes, about 37 s.
- verify: the histogram matches the VAT and the re-decode SHA-256 matches for
  all 9 states.
- gate.py: PASS. Strict v2: verdict STRONG, no clone. The nearest family is
  `cpk_2021_scan_angle_i16`, the 3DEP LiDAR scan angle (fdist 0.685,
  d_bf 0.42, c_top3 0.53). Next come the local copy of the same family
  (0.691), `normal_cam_f16` (0.725), `bts_origin_city_market_id` (0.743) and
  `tum_rgbd_depth_u16` (0.750). Neither bia_sbiad962 nor vacv is among the
  10 nearest. best_bf 16.37 (top op `zl.range_pack`), production gap +2.6 %.

## Caveats

- Class codes are nominal labels, not magnitudes. The same holds for the
  accepted 8-bit land-cover families (ESA WorldCover, Sentinel-2 SCL); this
  is the 16-bit, high-cardinality counterpart.
- There are only 9 samples because whole states are large. The 1 GB cap
  limits the scope, not the source.
- DC is tiny (0.46 M pixels) but is a complete producer state raster like the
  others.

## License

The data is USGS-produced and in the U.S. public domain
(<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>).
The FGDC metadata in each zip has `accconst` none, and its `useconst` gives
only advisory "Inappropriate Uses" guidance. Citation: USGS Gap Analysis
Program (2016), GAP/LANDFIRE National Terrestrial Ecosystems 2011,
doi:10.5066/F7ZS2TM0.
