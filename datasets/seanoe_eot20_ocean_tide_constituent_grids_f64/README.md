# DGFI-TUM EOT20 ocean-tide constituent amplitude grids (float64)

EOT20 is DGFI-TUM's global empirical ocean tide model (Hart-Davis et al.
2021). It comes from residual tidal analysis of 1992-2019 data from 11
altimetry missions against FES2014b. SEANOE publishes it as DOI
[10.17882/79489](https://doi.org/10.17882/79489) under CC BY 4.0. Each of the
17 constituents (2N2, J1, K1, K2, M2, M4, MF, MM, N2, O1, P1, Q1, S1, S2, SA,
SSA, T2) has one NetCDF-4 file on a 1/8-degree global grid. Each file holds
float64 `amplitude`, `phase`, `real` and `imag` variables.

This recipe emits **one sample per constituent**: the `amplitude` variable
(cm), bit-exact, restricted to the EOT20 solution window |lat| <= 66.

| item | value |
| --- | --- |
| series | `eot20_ocean_tide_amplitude_f64` (primary, native float64 LE) |
| samples | 17 (all constituents) |
| sample shape | 1057 lat rows (-66.0 .. 66.0) x 2881 lon columns (0.0 .. 360.0 inclusive), row-major |
| values per sample | 3,045,217 (24,361,736 bytes) |
| total | 414,149,512 bytes |

## Source and download

`85762.zip` (2,330,678,793 bytes) contains two deflated members:
`load_tides.zip` (1.12 GB, not used) and `ocean_tides.zip` (1,206,356,971
compressed bytes; CRC-32 `918a5225`; 1,207,143,982 bytes uncompressed; local
header at offset 1,124,321,562). `download.sh`:

1. fetches the SEANOE landing page and checks that its schema.org record
   still declares `https://creativecommons.org/licenses/by/4.0/`;
2. checks liveness and total size with a one-byte range GET;
3. requests only bytes 1124321562-2330678577: the local header and the
   member's deflate stream, 1,206,357,016 bytes. The fetch is resumable: each
   206 response is appended to a `.part` file, and any response that is not
   the exact requested range is truncated away;
4. checks the local header against the pinned central-directory entry,
   inflates the stream to `ocean_tides.zip`, and checks the pinned CRC-32 and
   size. It then deletes the raw range copy;
5. validates the inner zip: exactly the 17 `ocean_tides/<C>_ocean_eot20.nc`
   members, every member CRC (`testzip`), and an HDF5 signature on each. It
   writes the inner zip's SHA-256 and member inventory to
   `ocean_tides_inventory.json`. The inner zip was made on macOS and also holds
   one AppleDouble Finder-metadata entry,
   `__MACOSX/ocean_tides/._K2_ocean_eot20.nc`. Entries under `__MACOSX/` named
   `._*` (and smaller than 1 MiB) are CRC-tested and then ignored; they are not
   data. Observed inner zip SHA-256 (2026-11-29):
   `6202893166a9d1180060d88dcf0653aced0ed32cf2cf35a18718d40abb4a59bc`.

Peak disk use is about 2.41 GB: the raw range plus the inflated zip, until the
raw copy is deleted. About 1.21 GB stays after the download.

## Decode

The files come from netcdf 4.7.4 / hdf5 1.10.6. They have an HDF5 superblock
v0, version-2 object headers, compact root links, and dense global
attributes. `scripts/h5lite.py` is the pure-stdlib reader shared with the
NOAA sea-ice CDR recipe; it verifies every lookup3-checksummed metadata
block. `scripts/eot20_nc.py` adds the EOT20 schema checks:

- float64 IEEE little-endian, shape `(lat 1441, lon 2881)`
- `lat = -90 + 0.125 i` and `lon = 0.125 j`, exactly
- `units = cm`, `_FillValue = 0.0`, and a `long_name` that names the constituent
- the global title names the EOT20 *ocean tide component*, which guards
  against load-tide files

It then reads the raw array. The probed K2 file stores `amplitude` with a
contiguous, unfiltered layout. Chunked layouts with deflate (and optional
shuffle) are supported too; any other filter is rejected.
`scripts/selftest_eot20.py` builds synthetic files in all three layouts and
checks exact decoding and rejection of off-schema or corrupted variants. The
amplitude path was cross-checked on the decoded prefix of the real K2 file:
the probed value 2.448032746407879 sits at row 258 (lat -57.75), column 1187.

## Policies

- **Latitude window.** SEANOE says EOT20 covers 66S-66N, with "FES2014b being
  used to fill in the higher latitudes". The poleward rows come from a
  different model, so they are dropped. That leaves rows 192..1248 (lat -66.0
  to 66.0 inclusive).
- **Fill.** Land cells hold the source `_FillValue` 0.0, and it is kept in
  place so that every sample stays a regular raster. The realized fill share
  is 27.77% for every constituent: all 17 grids share one land mask (the
  author-phase estimate of 9% came from the southern prefix of K2 alone).
  Both build and verify fail if a sample is more than 50% fill. The share
  per constituent is logged and recorded in the index.
- **Estuary outliers kept as stored.** A few dozen coastal cells per
  constituent carry implausibly large amplitudes. They sit in the
  Amazon/Pará mouth (around 1°S, 51°W) and the St. Lawrence estuary (around
  47°N, 71°W). Example maxima: S1 4,575.7 cm, S2 3,101.3 cm, T2 2,687.7 cm,
  SA 1,361.9 cm, P1 1,101.8 cm. Counts of cells above 600 cm: S2 19, S1 18,
  T2 12, SA 8, P1 7, and 0 for the other 12 constituents. These come from the
  published model, not from decoding: verify confirms
  `amplitude == hypot(real, imag)` to 2.2e-16 relative in every cell.
  They are kept bit-exact rather than clipped. Typical values are physical:
  for example, M2 has a median of 27.2 cm and a 99.99th percentile of 371 cm,
  and none of its cells exceed 600 cm.
- **Duplicate wrap column.** The source grid includes both lon = 0 and
  lon = 360. Both columns are kept as stored; the index records how many rows
  differ between them.
- **Excluded.** `phase` (degrees, a circular quantity), `real` and `imag`
  (they would push the total past 1 GB together with amplitude), and the load
  tide (a different quantity).

## Verify

`verify.sh` decodes every member again (amplitude, real and imag) and
re-derives the latitude window. It then checks:

- each sample equals the source rows byte for byte;
- `amplitude == hypot(real, imag)` to 1e-6 relative in every non-fill cell;
- every fill cell has `real = imag = 0`;
- there are no NaN or negative values, the fill share is at most 0.5, and
  there are no constant or duplicate samples;
- each sample has at least 100,000 distinct values in a 1/7 subsample;
- the index fields and stored-value min/max are correct;
- the manifest's sample count and total size match the output.

## Caveats

- 17 samples is the entire constituent population of the model.
- Amplitude is the model's published harmonic constant, the modulus of the
  fitted in-phase/quadrature pair, which is also stored in the file.
- The fields are smooth, so similarity to other smooth float64 geophysical
  grids is the main novelty risk; the post-build similarity gate measures it.
