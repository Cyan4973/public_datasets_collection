# USGS GAP/LANDFIRE NTE 2011 state ecosystem-class int16 development

## Outcome

Accepted `usgs_gap_landfire_nte2011_state_ecosystem_class_i16`. It collects whole producer state rasters from the USGS GAP/LANDFIRE National Terrestrial Ecosystems 2011 (version 3.0) state subsets, as native int16 30 m ecological-system class codes.

This is the corpus's first 16-bit categorical land-cover map. The accepted categorical land-cover and landform families (ESA WorldCover, Sentinel-2 SCL, Geomorpho90m) are all 8-bit, with small legends. This product has a 584-class NatureServe ecological-system / NVC legend, and codes above 255 (556 cropland, 578 open water, 581-584 developed) make up a large share of the pixels. int16 is therefore the producer's native width.

## Source and rights

- Source: USGS ScienceBase item `592f007de4b0e9bd0ea793c2`, "GAP/LANDFIRE National Terrestrial Ecosystems 2011 - State Subsets" (49 state zips, 2,310,365,779 bytes). The parent product is doi:10.5066/F7ZS2TM0.
- Downloaded: 9 zips, 67,924,192 bytes, each pinned by ScienceBase `__disk__` URL, exact size and MD5 (the only checksum ScienceBase publishes).
- License: U.S. public domain. The USGS copyrights page says "USGS-authored or produced data and information are considered to be in the U.S. Public Domain" and asks for credit.
  - The FGDC metadata in every zip names U.S. Geological Survey Gap Analysis Program as originator (pubdate 20160513).
  - It declares `accconst` none.
  - Its `useconst` is only advisory "Inappropriate Uses" guidance about mapping resolution.

## Shape and conversion

Each natural record is one producer state-subset GeoTIFF, `gaplf2011lc_v30_<st>.tif`, stored uncompressed inside its zip. The file is a classic little-endian TIFF: SampleFormat 2, 16 bits per sample, LZW, Predictor 1, 128×128 tiles, 30 m pixels, GDAL_NODATA -32768.

`scripts/gaplf_tiff.py` is pure standard library:
- It LZW-decodes every tile (MSB-first codes, early change, end-of-stream code accepted at the current or previous width, as libtiff does). Each tile must decode to exactly 32,768 bytes.
- It assembles the tiles in row-major order, crops the edge tiles, and writes the full ImageLength × ImageWidth raster as raw little-endian int16, bit for bit.
- There is no remapping, rescaling or nodata substitution. -32768 (outside the state boundary) stays in place.
- Code 0 is the producer's background row of the national attribute table. It appears in tiny counts inside some state boundaries (at most 2,612 pixels) and is kept as a native value.

Selection: the nine states with the smallest rasters, which are also exactly the nine smallest zips in the listing. The next state, Indiana, would bring the output to 988.8 MB, essentially at the 1 GB cap. Whole states only; no tiling.

## Accepted output

| state | width × height | values | nodata fraction | classes |
|---|---|---|---|---|
| DC | 623 × 746 | 464,758 | 0.577 | 27 |
| RI | 2919 × 3664 | 10,695,216 | 0.466 | 40 |
| DE | 3247 × 5132 | 16,663,604 | 0.568 | 35 |
| CT | 5087 × 5090 | 25,892,830 | 0.383 | 43 |
| NJ | 4094 × 9416 | 38,549,104 | 0.356 | 60 |
| VT | 5016 × 9362 | 46,959,792 | 0.408 | 43 |
| NH | 5267 × 10197 | 53,707,599 | 0.499 | 49 |
| MA | 10398 × 6108 | 63,510,984 | 0.534 | 45 |
| MD | 13515 × 6974 | 94,253,610 | 0.622 | 66 |

- Primary samples: 9 (one series, `gaplf_nte2011_ecosystem_class_i16`)
- Primary values: 350,697,497, of which 173,847,346 are classified pixels and 176,850,151 are nodata
- Primary bytes: 701,394,994
- Smallest sample: 464,758 values. Median: 38,549,104. Largest: 94,253,610.
- Value range: -32768 (nodata) and class codes 0..584
- Strict v2: STRONG.
  - Best ratio 16.37 (top operation `zl.range_pack`); production gap +2.61 %.
  - Nearest family: `tr_ood:cpk_2021_scan_angle_i16` (fdist 0.685, d_bf 0.42, c_top3 0.53).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/usgs_gap_landfire_nte2011_state_ecosystem_class_i16`: PASS, no warnings.
- `verify.sh` run by the judge: PASS in 35 s.
  - All 9 states: the per-class histogram equals the producer `.vat.dbf` VALUE/COUNT exactly, and the nodata count equals W×H minus the VAT total.
  - The full re-decode matches the stored SHA-256.
  - Manifest sample count and byte total match.
- Independent decode: a separate bit-by-bit TIFF LZW decoder written by the judge reproduced the DC and DE samples SHA-identical.
- Positional sanity: neighbour-pixel equality across 128-pixel tile seams equals equality inside tiles in every state (for example MD horizontal 0.790/0.790, vertical 0.794/0.789), so there is no tile misplacement.
- Byte semantics:
  - Dominant classes fit each state: DC is mostly developed classes 581-584, DE is 556 cropland and 578 open water, VT is 98 northern hardwood forest.
  - Largest class share of valid pixels is at most 0.47; all samples are distinct.
  - Codes above 255 are common, so int16 is honest.
- Rights: I opened the USGS copyrights page and the FGDC XML in the RI zip (originator USGS GAP, accconst none). Scripts contain no credentials.
- Novelty:
  - `novelty.py --terms` finds no GAP/LANDFIRE hits outside this candidate. `--type/--instrument/--archive` find 0 matches.
  - `--url` crashes on another recipe's malformed URL, so I grepped `datasets/*/manifest.toml` for ScienceBase hosts manually; only unrelated items turned up.
  - The 16-bit listing has no land-cover or thematic class map.
- Volume: 9 is below the soft target of about 20, but whole-state natural records and the 1 GB cap force it. Heavy but native boundary fill (mode share 0.62) is below the 0.80 threshold, with the same -32768 nodata convention as the accepted `isric_soilgrids_clay_i16`.
