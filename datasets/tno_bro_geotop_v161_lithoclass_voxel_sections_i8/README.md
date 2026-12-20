# BRO GeoTOP v1.6.1 lithoclass and fine-sand probability vertical sections (int8)

GeoTOP is TNO / Geological Survey of the Netherlands' 3D voxel model of the
shallow subsurface (100 m x 100 m x 0.5 m voxels, -50 m to +106.5 m NAP),
built by borehole-conditioned sequential indicator simulation. It is
published as one 14 GB netCDF4 (`geotop.nc`, title `geotop v01r6s1`, comment
`GeoTOP 1.6.1`), with Int16 arrays `[x=2646][y=2811][z=313]`.

This recipe collects complete N-S vertical model sections (leading-axis x
planes) for two variables:

| series | source variable | meaning | domain |
|---|---|---|---|
| `geotop_lithok_most_probable_lithoclass_i8` | `lithok` | most-probable lithoclass code (0 anthropogenic, 1 peat, 2 clay, 3 clayey sand/loam, 5 fine, 6 medium, 7 coarse sand, 8 gravel, 9 shells) | {-127, 0..9} |
| `geotop_kans5_fine_sand_probability_pct_i8` | `kans_5` | simulated probability (integer %) that the voxel is fine sand | {-127, 0..100} |

`-127` is the netCDF `_FillValue`: air above ground, water, or an unmodelled
area. Both variables share an identical fill mask, and the recipe checks this.
`kans_5` stands in for the nine symmetric class-probability fields
`kans_1..9`. No other `kans_*`, no `strat`, and no `onz_*` are collected.

## Licence

CC0 1.0. The NGR ISO record `7D35598D-DFBF-C64D-0F1A-92A80A45EB14`
("BRO - GeoTOP (GTM)") states "Geen beperkingen", anchored to the CC0 deed,
with INSPIRE noConditionsApply. The PDOK Atom feed states
`<rights>https://creativecommons.org/publicdomain/zero/1.0/deed.nl</rights>`.
`download.sh` fetches and re-checks both on every run. The OPeNDAP server only
points to dinoloket.nl for terms. It serves the same BRO model, version 1.6.1.

## Acquisition

- `geotop.nc` is never fetched directly: the server ignores HTTP Range and
  would stream all 14 GB.
- For each x index 0, 25, ..., 2625 (106 planes) and for each variable, one
  DAP4 subset is requested:
  `geotop.nc.dap?dap4.ce=/lithok[X:1:X][0:1:2810][0:1:312]`. That makes 212
  requests of about 1.76 MB each (about 374 MB in total). curl runs with `-g`,
  a 1 s pause between requests, and stall-based limits.
- The server sometimes answers HTTP 200 with an empty body. Every payload is
  decoded and validated, and invalid ones are refetched:
  - DAP4 chunk framing and CRC32
  - a single Int16 variable with dims `[1,2811,313]`
  - the model version in the DMR `NC_GLOBAL`
  - `_FillValue` -127
  - the value domain

  A domain or version violation is fatal.

## DAP4 decode (`scripts/dap4.py`)

Each response is a series of chunks. Each chunk starts with a 4-byte header:
a uint32 that this Hyrax writes little-endian, with flags in the top byte
(0x01 END, 0x02 ERROR, 0x04 little-endian data) and the length in the low 24
bits. The first chunk is the DMR XML. The remaining chunks concatenate to the
N Int16 values followed by a CRC32 (zlib) of those bytes. The decoder picks the
header byte order from the first header, and checks that the payload is exactly
`2N+4` bytes and that the CRC matches. `python3 scripts/dap4.py selftest` runs
it on synthetic responses covering both header orders, both data orders,
chunk sizes from 1 byte to whole-payload, and rejection of corrupted input.

## Build (`scripts/geotop.py build`)

- **Dataset-wide z crop:** keep z indices 0..299 (-50.0 .. +99.5 m NAP). This
  was pinned from a 2026-12-20 survey of all 106 selected planes: the top
  modelled voxel is at index 299, at x index 1825 (the eastern push moraines).
  Build fails if any modelled voxel sits above the crop. The crop removes only
  13 all-fill levels.
- **Per-plane y trim:** keep y from the first to the last column holding any
  modelled voxel. Interior fill columns are kept, so the section stays whole:
  no tiling, no per-sample z crop. The same span is applied to both variables.
- Planes with no modelled voxel are skipped and listed in
  `filtered/<id>/ingest_stats.json`.
- Values are narrowed losslessly from Int16 to int8. Order is y ascending
  (south to north), z fastest (ascending elevation). Shape is `[y_count, 300]`.
- One sample per plane and variable:
  `samples/<id>/<series>/x<XXXX>_rd<xcoord>.bin`. Index rows carry x index,
  RD x coordinate, y start/count, z count, fill fraction, and min/max.

Realized scope (build of 2026-12-20): all 106 planes hold modelled voxels (none
skipped); max modelled z index 299. Each series has 106 samples, 41,721,000
int8 values / bytes (83,442,000 bytes total for both series). Fill fraction
after crop and trim is 0.698 in both series (about 86% without the y trim).

## Verify (`scripts/verify_geotop.py`)

- Re-decodes every downloaded plane and re-derives the y span from `kans_5`
  rather than from `lithok`.
- Checks that the fill masks agree everywhere, and that no modelled voxel lies
  outside the emitted crop.
- Byte-compares every sample.
- Checks domains, index fields, min/max, non-constant samples, plane coverage
  (each plane is either emitted or all-fill), and the manifest
  `sample_count`/`total_size_bytes`.

## Caveats

- `lithok` is a low-entropy categorical field (about 1.3 bits/value, xz about
  0.035 B/value). `kans_5` is the higher-entropy hedge series.
- Int16 to int8 is a lossless narrowing of a variable declared valid in
  -127..127. It is not a remap.
- Samples are complete leading-axis planes of a single 14 GB array (the
  analogue of CT slices), taken at a fixed stride.
