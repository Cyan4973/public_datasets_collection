# WA airborne gamma-ray spectrometry line data: eU (ppm) and K (%), native float32

Per-point airborne gamma-ray spectrometric ground concentrations along survey
flight lines, from Geological Survey of Western Australia (GSWA) surveys held in
the Geoscience Australia Geophysics Reference Data Collection at NCI (project
`iv65`, `airborne_geophysics/WA/line`). Two primary series:

| series | source variable | unit | samples |
|---|---|---|---|
| `wa_airborne_gamma_eu_ppm_f32` | `uranium` (Float32) | ppm eU | 19 |
| `wa_airborne_gamma_k_pct_f32` | `potassium` (Float32) | % K | 19 |

One sample = one survey line-data NetCDF file (`P####-line-radiometric[-Area].nc`),
whole variable in file point order (line by line, fiducial order), with the
`9.96921e36` fill words removed. 22,571,622 source points per series
(63,226 to 3,309,329 per file, median 1,185,970); 22,221,874 values
(88,887,496 bytes) per series after fill removal.

## Source and licence

- Catalog: <https://thredds.nci.org.au/thredds/catalog/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line/catalog.html>
- Access: anonymous OPeNDAP DAP2 at `/thredds/dodsC/...nc.dods?uranium` (binary
  projection of one variable), `.das` / `.dds` for metadata.
- Licence: CC BY 4.0. The collection-level `WA/licence.txt` reads "This product
  is released under the Creative Commons Attribution 4.0 International License
  ... (C) Commonwealth of Australia (Geoscience Australia) 2020 and State of
  Western Australia (Department of Mines, Industry Regulation and Safety) 2020".
  Each selected file's global attribute is
  `licence = "CC BY 4.0 (C) State of Western Australia (Department of Mines, Industry Regulation and Safety)"`.
  `download.sh` checks both. (Three WA files carry a Commonwealth-only
  licence string; none of them is selected.)

## Regime split (why only 19 of 196 files)

The WA tree holds 196 `*-line-radiometric*.nc` files across 90 surveys
(`probe/inventory_20261130.tsv`, from `scripts/discover.py`). The variables
`potassium`/`uranium` have no units attribute and hold two different
quantities:

1. **Window count rates** (most pre-1996 surveys and P1064/P1068/P1076-78 (1997),
   P1188 (2008), P916 (1996)): K up to hundreds, often integer-like. Excluded by
   `potassium actual_range max <= 12`, `year >= 1996`.
2. **Concentrations** (eU ppm, K %). Kept only when Float32 (several 2010-2013
   files store Float64), unclipped (`min < 0` for both K and U; P1221/P1223/P1227/
   P1239/P1256/P1259/P1260/P1262/P1264 etc. are clipped or offset at >= 0),
   and not the `-AWAGS_RAD_2015` re-levelled duplicates. That leaves 39 files.

The tick lattice then splits these 39 (`probe/lattice_probe_20261130.txt`,
20,000-point mid-file slices, `scripts/lattice_probe.py`):

- 22 files: U and K on a 1e-4 decimal lattice;
- 13 files on a 1e-3 lattice (P725, P772, P1080, P1091, P1135, P1136, P1178,
  P1214, P1233, P1263, P1335, P1356, P1358): excluded, a different quantization;
- P1210, P1224, P1334: potassium on 1e-5: excluded;
- P1338: unquantized floats: excluded.

Of the 22 files on the 1e-4 lattice, three are a different generation process
and are excluded. P1044-East and P1044-West are count-quantized: distinct U
values sit 0.0062 apart and K values 0.0007 apart, so they have only ~500-2,500
distinct values per 20,000 points. P1081 is count-quantized and also
piecewise-linearly upsampled (~20% of points continue the previous first
difference; median spacing 7.9 m). The 19 kept files (2004-2011, NASVD-processed
GSWA surveys) fill the 1e-4 grid densely: the modal gap between distinct values
is 1 tick.

`build.sh` and `verify.sh` re-check every value of every file: at least 99.9% on
the 1e-4 lattice and at most 50% on the 1e-3 lattice, modal distinct-value gap
of 1 tick, at most 1% linear runs, negative minimum, K max <= 12, and data
min/max equal to the pinned `actual_range`. A file that leaves the regime makes
the recipe fail; it is never silently mixed in.

Thorium (same files, also on the 1e-4 lattice in the probed slices) is
deliberately not collected. Its pre-screen feature distance (0.063) was the
closest to existing families, and U+K already give ~180 MB. Doserate, radalt,
temperature, pressure, coordinates and line metadata are out of scope.

## Decode

`.dods?uranium` response: DDS text, `\nData:\n`, two big-endian uint32 counts
(must be equal and equal the pinned `files.tsv` point count, and the DDS must
declare exactly `Float32 uranium[point = N]`), then exactly `4*N` bytes of
big-endian IEEE float32. Each word is byte-reversed to little-endian (bit
exact) and fill words (`7c f0 00 00`, 9.96921e36) are dropped. On the two files
fetched whole during authoring (P1086, P1044-West), data min/max equalled
the DAS `actual_range` exactly at float32. The download and build checks allow
a 1e-3 tolerance.

`scripts/dods.py` has a synthetic self-test (`python3 scripts/dods.py`), run by
`build.sh`. `scripts/verify_wa_rad.py` re-derives samples with its own parser
(array-module byteswap, float-value fill test).

## Files

- `files.tsv`: the 19 pinned files (survey, file, year, points, K and U `actual_range`).
- `download.sh`: WA `licence.txt`, per-file `.das` and two `.dods` projections, all validated.
  Expected download is about 180.6 MB (2 x 4 x 22,571,622 bytes plus headers), plus
  ~0.4 MB of `.das`.
- `build.sh` -> `scripts/wa_rad.py build`; `verify.sh` -> `scripts/verify_wa_rad.py`.
- `scripts/discover.py`, `scripts/lattice_probe.py`, `probe/`: how the selection was resolved.

## Realized output (build 2026-11-30)

- Per series: 19 samples, 22,221,874 values, 88,887,496 bytes (the manifest
  `total_size_bytes`). 349,748 fill words dropped per series, at identical
  positions in U and K. Sample sizes range from 63,175 to 3,309,329 values
  (median 1,185,970).
- P1189 accounts for 343,160 of the fill words (29% of its 1,172,568 points).
  They form 688 contiguous runs (the longest has 20,096 points), i.e. line
  segments without radiometric values, not scattered gaps. Dropping them joins
  the valid segments together. The other files drop 0 to 1,287 words each.
- Some anomalies are large and real (P1065 eU max 328.6 ppm, P1189 192.5 ppm).
