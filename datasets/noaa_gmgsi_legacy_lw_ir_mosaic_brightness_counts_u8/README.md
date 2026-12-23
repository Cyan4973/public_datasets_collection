# noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8

NOAA/NESDIS **Global Mosaic of Geostationary Satellite Imagery (GMGSI)**,
longwave-infrared legacy product `GLOBCOMPLIR_nc`, served from the NOAA Open
Data Dissemination (NODD) bucket `noaa-gmgsi-pds`. Each sample is one complete
hourly ~8 km global mosaic: the full 3000 x 4999 `data` raster
("0-255 Brightness Temperature") as native **uint8** counts.

## Material

- One quantity: the 0-255 count of the ~10.7 um IR window-channel brightness
  temperature, stitched by NESDIS from GOES-East/West (ABI), Meteosat (SEVIRI,
  0 deg and Indian Ocean) and Himawari (AHI) McIDAS AREA files onto a global
  lat-lon grid. Larger counts mean colder scenes (high cloud tops, polar ice).
  Small counts mean warm land or sea. The polar rows beyond geostationary view
  hold counts near 255, about 0.5-1.5 % of the grid in the probed files.
- Natural record: one hourly file `GLOBCOMPLIR_nc.YYYYMMDDHH` (~7.2 MB
  NetCDF4), giving one 14,997,000-byte sample.
- Product line: legacy files only. They exist from 2021-07-12 00z to
  2025-06-03 20z, pinned by listing every day around both ends. From
  2025-06-04 the bucket carries only `GLOBCOMPLIR_v3r0_blend_*.nc`. That is a
  different product whose blend seams hold fractional values, and the recipe
  never touches it. The VIS, SW and WV bands are excluded as well. lat/lon are
  not emitted.

## Selection (selection.tsv, scripts/discover.py)

- One mosaic per calendar month, 2021-07 .. 2025-05 (47 months).
- Day 15 of each month. The UTC hour is `(7 * i) mod 24` for month index `i`,
  so the selection walks the whole diurnal cycle (all 24 hours, each 1-2 times).
- Fallback: if the key is missing, has a multipart ETag, or is smaller than
  95 % of the median size of that day's legacy files, step +1 h. An outage hour
  deflates smaller: `2021071518` is 6.47 MB against a ~7.32 MB day median, and
  11.5 % of its pixels are zero. In the pinned run all 47 targets were accepted
  directly.
- Each file is pinned by its size and its single-part S3 ETag, which is its
  MD5.

Totals: 339,567,675 download bytes, and 47 samples x 14,997,000 = 704,859,000
primary bytes.

## Decode (scripts/gmgsi.py, scripts/h5lite.py)

`h5lite.py` is a pure-stdlib HDF5 reader, copied unchanged in logic from the
accepted `nsidc_g10022_poes_film_vis_brightness_counts_u8`. The files use
superblock 0, v2 object headers (lookup3-checked), compact links and
attributes. `data` is float32 LE with shape (1, 3000, 4999) and chunks
(1, 793, 1322), so a 4x4 lattice with padded edge chunks. The filters are
shuffle(4) and deflate(5), and the chunks are indexed by a v1 B-tree.

For each chunk the reader takes the offsets from the B-tree, inflates the
chunk strictly (exact size, no trailing data) and undoes the 4-byte shuffle.
It then crops to the grid and checks that every in-grid value is an exact
integer in 0..255. The padding must be the 9.969e36 HDF5 fill. The grid is
written in row-major (yc, xc) order as uint8. Any in-grid -9999 `_FillValue`,
NaN or fractional value is fatal.

`verify.sh` decodes again by an independent path and byte-compares each
sample. It reads the compact links directly, un-shuffles with zip, checks
values with a range plus `is_integer` test, and assembles band by band.

## Degeneracy policy

These checks run in `check-downloads`, build and verify, and each one is fatal:

- fewer than 64 distinct counts
- one count covering 80 % or more of the pixels
- more than 0.5 % zeros (no satellite coverage, i.e. an outage)
- more than 5 % of pixels in horizontal constant runs of 32 or more (blank
  stripes)

Calibration from the probe files:

| File | Zeros | Pixels in runs of 32+ | Top count |
|---|---|---|---|
| Normal (`2025060100`) | 0 % | 0.68 % (mostly polar 255) | 1.2 % |
| Outage (`2021071518`) | 11.5 % | 13.2 % | not measured |

The synthetic self-test (`scripts/selftest_h5.py`) builds a small HDF5 file
with scrambled chunks and a depth-1 B-tree. It checks that both decode paths
recover the grid exactly and that about 25 corrupt or out-of-scope variants and
5 degenerate grids are rejected. It runs before download, build and verify.

## License

NODD statement (AWS Open Data registry `noaa-gmgsi.yaml`): "NOAA data
disseminated through NODD are open to the public and can be used as desired."
NOAA asks for attribution and forbids implying NOAA endorsement. The mosaic is
a NESDIS product built partly from EUMETSAT and JMA satellite imagery, and NOAA
redistributes the composite openly under NODD.

## Notes / caveats

- The source stores the counts as float32. Emitting them as uint8 is
  value-preserving, not a remap, and the native 8-bit nature is checked on
  every value.
- Satellite swaps inside the period (GOES-17 to GOES-18 as GOES-West,
  Himawari-8 to Himawari-9) move the seams slightly within one product
  definition. The grid, unit and generator stay the same.
