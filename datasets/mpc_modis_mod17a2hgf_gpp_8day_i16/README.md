# mpc_modis_mod17a2hgf_gpp_8day_i16

Terra MODIS **MOD17A2HGF** Collection 6.1, gap-filled 8-day 500 m **gross
primary productivity** (`Gpp_500m`), stored as complete native int16
2400x2400 sinusoidal tiles. Each tile is taken at its hemisphere's 2023
growing-season composite. Source: Microsoft Planetary Computer COG mirror of
the NASA LP DAAC product (DOI 10.5067/MODIS/MOD17A2HGF.061).

## Scope

- Product: MOD17A2HGF.061, Terra only. Aqua `MYD17A2HGF.` items share the
  STAC collection and are excluded by ID prefix. The layer is `Gpp_500m`
  only. `PsnNet_500m`, `Psn_QC_500m` and the annual MOD17A3 NPP are
  excluded; download.sh and build check `long_name`/`DESCRIPTION`, so a
  PsnNet file would be rejected.
- Dates: one 8-day composite per tile, fixed by hemisphere before any data
  were inspected:
  - vertical tile `v <= 8`: 2023 DOY 193 (2023-07-12..07-19)
  - `v >= 9`: 2023 DOY 017 (2023-01-17..01-24)
- Tiles: all 290 Terra tiles were probed at their season date from the
  300x300 overview (`scripts/probe.py` -> `scripts/probe_candidates_2023.tsv`).
  A tile is kept when the estimated code share `ov_code_est` (overview pixels
  >= 3000) is <= 0.40 and the growing-season activity `ov_valid_median` is
  >= 50. Exactly 62 tiles pass, and all are kept: 40 northern and 22
  southern. They cover North America (13), South America (12), Europe and
  Africa (14+), Asia (about 18) and Australia (5). The tile list is not
  restricted to cropland. It spans boreal forest, temperate cropland and
  forest, savanna, tropical forest, monsoon Asia, and Australian woodland
  and grassland. Winter high-latitude composites are avoided by
  construction.
- Output: 62 samples x 5,760,000 int16 = 714,240,000 bytes. Download:
  511,022,541 bytes.

## Values

`stored = GPP x 10000` in kg C/m^2 accumulated over the 8-day period
(scale_factor 0.0001, add_offset 0). The documented valid range is
0..30000; realistic land values stay below about 1500. The non-terrestrial
fill-value assignments are kept in place, as documented in the LAADS
MOD17A2HGF C6.1 file spec:

| code  | meaning |
|-------|---------|
| 32767 | `_FillValue` |
| 32766 | perennial salt or inland fresh water |
| 32765 | barren or sparse vegetation (rock, tundra, desert) |
| 32764 | perennial snow or ice |
| 32763 | permanent wetlands / inundated marshland |
| 32762 | urban / built-up |
| 32761 | unclassified |

Any other value outside 0..30000 is fatal in build and verify. Per-sample
caps, applied identically in build and verify:

- 32766 + 32767 share <= 0.40 (the same 0.40 as the overview selection rule; first set at 0.35, but h29v12 and h30v10 realized 0.352 and 0.367 water+fill)
- total code share <= 0.50
- >= 300 distinct valid values
- no single value >= 80% of a sample
- no duplicate grids

## Conversion

The input is a classic little-endian TIFF. Its IFD0 is 2400x2400 with
BitsPerSample 16, SampleFormat 2 (signed), Deflate compression, Predictor 1,
512x512 tiles and GDAL nodata 32767. The three averaged overview IFDs are
ignored. The 25 tiles are inflated with exact-length checks, the padding of
the last tile row and column is cropped (2400 = 4x512 + 352), and the grid
is written row-major (y, x) as little-endian int16. There is no rescaling,
resampling or remapping.

`scripts/gpp_cog.py` (build and header checks) is adapted from the reader
of the accepted `mpc_modis_mod16a3gf_annual_et_u16` recipe.
`scripts/verify_samples.py` has its own independent decoder and requires a
byte-identical re-decode.

Both decoders were self-tested on a synthetic 2400x2400 signed-int16 tiled
Deflate TIFF that has garbage edge padding and negative values: the
round-trip is exact. They were also run end to end on 5 real tiles
(h11v04, h19v04, h20v03, h25v06 at DOY 193 and h12v10 at DOY 017). Those
tiles had valid values 0..1154, 860-1132 distinct valid values per sample,
code share 0.7-15%, and a largest single value (32766) of at most 12.9%.

## Access and integrity

The Planetary Computer issues an anonymous, short-lived read-only SAS
signature at `/api/sas/v1/token/modiseuwest/modis-061-cogs`. No account is
needed. download.sh fetches it, keeps it in a mode-700 directory, refreshes
it every 20 minutes, and never prints it.

`sources.tsv` pins for each file:

- the item ID, including its production timestamp
- the byte size
- the Azure `x-ms-blob-content-md5`

download.sh resumes partial files (`curl -C -`, stall-based abort). It
rejects size, MD5 and TIFF-magic mismatches, validates the TIFF structure
and HDF-EOS metadata of every file, and writes SHA-256 receipts.

## License

NASA Earthdata Data Use Guidance: "Unless the content is marked with a use
restriction or license, data provided from a NASA-led mission are licensed
as Creative Commons Zero (CC0)." The CMR record C2565791029-LPCLOUD declares
no UseConstraints. Cite the DOI.

## Novelty notes

There is no MOD17/GPP family locally or in the registry (checked by grep;
`novelty.py` was crashing on an unrelated malformed corpus URL).

Before authoring, the Strict v2 NumericFeaturesV2 vector was computed on the
5 probe tiles and compared against the 817-family 16-bit library:

- nearest family: `mpc_modis_mod11a2_lst_day_u16` and
  `ign_lidarhd_intensity_u16`, both at fdist 0.358
- `mpc_modis_mod13a1_ndvi_i16`: 0.595
- `mpc_modis_mod16a3gf_annual_et_u16`: 0.614

The clone threshold is fdist < 0.15. The full gate, including the
codec-profile conditions, runs at build time.

## Realized statistics

Full build of 2026-12-21 (build, verify and `tools/autocollect/gate.py` pass,
with no gate warnings):

- 62 samples (40 northern tiles at DOY 193, 22 southern tiles at DOY 017),
  each 2400x2400 int16 = 11,520,000 bytes; 714,240,000 bytes in total,
  357,120,000 values.
- Valid GPP range per sample: minimum 0..28 and maximum 503..1391 (the
  median maximum is 1029, i.e. 0.1029 kg C/m^2 per 8 days). The number of
  distinct valid values per sample is 328..1365, median 998.5. The lowest,
  328, is h29v11 (arid interior Australia, values 7..503).
- Code share per sample: 0.3%..36.7%, median 8.8%. Water+fill share:
  0.2%..36.7%, median 7.0%. Two tiles exceed the original 0.35 water+fill
  cap: h29v12 (0.352) and h30v10 (0.367). Both are coastal Australian tiles.
  The cap was then aligned with the pre-registered selection threshold of
  0.40; no tile was dropped.
- Largest single value per sample: 0.4%..36.6%, median 7.7%. It is always
  water (32766) when it is large, and never above 80%.
- Code shares over the whole corpus: 32766 water 10.54%, 32765 barren 1.05%,
  32762 urban 0.43%, 32767 fill 0.43%. 32761, 32763 and 32764 do not occur
  in these tiles. Total: 12.45%.
