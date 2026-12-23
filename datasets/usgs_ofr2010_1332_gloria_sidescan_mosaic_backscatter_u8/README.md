# USGS GLORIA EEZ side-scan sonar 50 m quadrangle mosaics, 8-bit backscatter

Native uint8 seafloor acoustic backscatter rasters from the USGS EEZ-SCAN
GLORIA (Geological LOng-Range Inclined Asdic, Mk II, 6.5 kHz) long-range
side-scan sonar surveys of the U.S. Exclusive Economic Zone, as published in
USGS Open-File Report 2010-1332 (Paskevich et al., 2011). Each sample is one
complete 50 m/pixel quadrangle mosaic sheet (a 2 x 2 degree or smaller map
sheet, in the realized output 3,346-4,576 pixels wide and 4,280-6,739 pixels
tall), copied pixel for pixel from the
single-band GeoTIFF inside the sheet's zip.

- Source: <https://pubs.usgs.gov/of/2010/1332/gloria_data/>
- One series: `gloria_backscatter_dn_u8` (uint8, `native_numeric`)
- Sample: `samples/<id>/gloria_backscatter_dn_u8/<region>__<sheet>.u8`, row-major
  as stored (top row first), exactly `W*H` bytes. Shape `[H, W]` is in
  each index row as `sample_shape`.

## License

U.S. Government public domain. Each sheet's FGDC metadata
(`<sheet>-meta.txt`, inside the zip and under `<region>/metadata/`) says:

> Access_Constraints: None
> Use_Constraints: Public domain data from the U.S. Government are freely
> redistributable with proper metadata and source attribution. The U.S.
> Geological Survey (USGS) must be referenced as the originator of the
> dataset in any future products or research derived from these data.

download.sh refuses any zip whose metadata lacks the public-domain statement.
Attribution: Paskevich, V.F., Wong, F.L., O'Malley, J.J., Stevenson, A.J., and
Gutmacher, C.E., 2011, GLORIA sidescan-sonar imagery for parts of the U.S.
Exclusive Economic Zone and adjacent areas, USGS Open-File Report 2010-1332.

## Values

The metadata defines the pixels like this: "Image pixel values contain acoustic
reflectivity values normalized to an 8-bit data range (0-255). Low-backscatter
is represented by dark tones (low values), and high-backscatter is
represented by bright tones (high values)."

USGS processing, part of the published product and not done locally:
slant-range correction, aspect-ratio correction by **duplicating along-track
pixels** to make square 50 m pixels, manual stencilling (pixels outside a drawn
outline set to 0), mosaicking, 8-bit normalization, and finally "The image
was modified to flood-fill the background 0 (black) data value to 255
(white)." So **255 is the background/no-coverage marker**. It is kept as
stored. Background holes enclosed inside the coverage, which the flood fill
did not reach, keep the **pre-flood background value** as stored. That value
is 0 for most regions, but 127 (grey) for the Gulf of Mexico sheet `gmx_q03`:
its `gmx_q03-meta.txt` Process_Description reads "flood-fill the background
127 (grey) data value to 255 (white)". In `gmx_q03`, about 61k pixels lie in
constant runs of 127 of length 16 or more (48k in runs of 32 or more). 127 is
also an ordinary data code on that sheet.

The Gulf of Mexico mosaic is the only kept region whose metadata says "These
data have been radiometrically enhanced for better viewing". As a result
`gmx_q03` uses a stretched lattice of 108 codes spaced 2-3 apart. Several
other regions (Bering Sea, Hawaii 2-3, Johnston, Kingman-Palmyra, Puerto
Rico) state "These data have NOT been radiometrically enhanced."

Map projections differ by region, all at a 50 m pixel scale. Kept sheets use
Lambert Conformal Conic (Aleutian, Bering, Gulf of Alaska, Hawaii, Johnston,
Kingman-Palmyra), Albers Conical Equal Area (Atlantic, Gulf of Mexico,
Puerto Rico) or Transverse Mercator (Pacific coast). The dropped Cayman sheet
is Mercator.

**Normalization is per mosaic.** Brightness levels differ between sheets and
regions (for example, the probed Atlantic sheet ec_q16 uses DN 0-151, while
the Pacific sheet cow_q10 uses 1-218). Some sheets use a sparse code set
(gmx_q12 has 66 distinct values). This is the official product, not a local
remap.

## Selection (deterministic)

`discover.sh` lists the 13 region folders and HEADs each top-level zip. The
result is `inventory_2026-12-23.tsv` (275 zips). `scripts/select_sheets.py`
then applies these steps:

1. Keep only `<prefix>_qNN.zip` 50 m quadrangle sheets (269). This drops the
   six a/b split sheets (`aa_q22b`, `bs_q06b`, `bs_q13b`, `bs_q14b`, `bs_q22b`,
   `hw2_q30a`). The 250 m composite mosaics live in `composite/` and are not
   used.
2. Keep zips of at least 8,000,000 bytes as a coverage pre-screen (149). A
   fully covered sheet zips to about 11-14 MB. The 5.3 MB `cym_q02` turned out
   to be 60% background.
3. Within each region, in zip-name order, take every 6th sheet starting with
   the first. This gives a **selection of 30 sheets covering all 13 regions**,
   347,032,071 bytes zipped, pinned in `sheets.tsv` with exact size and
   Last-Modified. After the fill rule below, the realized output covers
   **12 of the 13 regions** (24 sheets): the only selected Cayman Trough sheet,
   cym_q01, is dropped.

`build.sh` then applies the **fill rule**: a sheet is kept only if at most
30% of its pixels equal 255, so no single value dominates. Dropped sheets
and their measured fill are recorded in
`filtered/<id>/build_report.json`, and `verify.sh` re-checks the rule in
both directions.

Realized build: **24 of 30 sheets kept, 455,311,546 bytes** (each 15-26 M
pixels, 255 share 0.027-0.278, 108-251 distinct values). Dropped for fill:
aa_q04 (0.365), aa_q27 (0.505), cym_q01 (0.407), gak_q31 (0.506), gak_q41
(0.376), ji_q02 (0.324). Since cym_q01 was the only Cayman Trough sheet
selected, 12 of the 13 regions are represented; Hawaii (hawaii1-3) contributes
10 of the 24 sheets because those regions have the most large zips.

## Decode

The scripts use pure-stdlib Python run with `python3 -I`. Each zip is read in
memory and nothing is extracted. Only the member `<sheet>.tif` is read; the
GIF, HTML, `.aux`, `.tfw` and XML side files are ignored. The TIFF must meet
all of these conditions:

- classic little-endian `II` (BigTIFF and `MM` are rejected)
- strip organization (tiled files are rejected)
- BitsPerSample=8, SamplesPerPixel=1, Compression=1, Photometric=1,
  PlanarConfiguration=1, SampleFormat=1

StripOffsets and StripByteCounts may be SHORT or LONG, and any RowsPerStrip
works. Each strip contributes exactly `rows*W` pixels; a short strip is fatal.
The parser self-test (synthetic TIFFs with mixed SHORT/LONG strip tags,
padded strips and partial last strips, plus rejection of MM, BigTIFF, 16-bit,
LZW, tiled and truncated files) passed. The four probe sheets decoded with
RowsPerStrip 1-3 and LONG strip tags.

The metadata check also requires: a title naming the sheet with "50 m" (or
"50m") and "GLORIA", the 8-bit normalization sentence, and the public-domain
Use_Constraints.

`verify.sh` uses a separate TIFF reader that does not import the build parser.
It checks:

- the pixels match its own decode byte for byte
- sha256, shape and min/max
- no duplicate samples
- at least 16 distinct values and no single value at or above 80% per sample
- at least 20 kept sheets
- the manifest totals

## Breadth check

**Author phase, probe sheets only.** Four probe sheets (ec_q16, gmx_q12,
hw1_q12, cow_q10), none of them in the final selection, were decoded and run
through `zlsim.py gate` (Strict v2). The verdict was **OK**, not redundant.
Nearest was `met_painting_rgb_plane_u8`: fdist 0.185, d_bf 0.039, c_top3
0.037, production gap -8.4% against -1.6%. Best depth-3 ratio was 1.83 (top op
`range_pack`) and mode share 0.069.

**Build phase, full 24-sheet output.** A Strict v2 `zlsim.py gate` on the
realized output returned **OK**:

- nearest is tr_ood `met_painting_rgb_plane_u8` at fdist 0.274, d_bf 0.071,
  c_top3 0.079
- own best_bf is 1.892 (`zl.range_pack`) and the production gap is -2.42%
- no redundant, sibling-clone, fill or interleave warnings
- the next neighbours are dea_ls bare soil (fdist 0.291) and nsidc POES film
  brightness (fdist 0.309)
- MOLA AEDR shot energy is close on compression (d_bf 0.0066) but far on
  features (fdist 0.380)

In neither run did the magellan_fmidr_sar_u8, cassini_radar_bidr_sigma0_u8,
rstn_srs, parkes_uwl or hillshade families appear among the nearest
neighbours.

## Scripts

- `download.sh`: resumable curl (`-C -`, stall-based limits, retries) into
  `downloads/<id>/<region>/<sheet>.zip`. It checks size and Last-Modified
  against the pin, runs a full semantic decode, and writes
  `download_manifest.tsv` with sha256.
- `build.sh`: local only. Writes samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_report.json`.
- `verify.sh`: independent re-derivation, as described above.
- `discover.sh` and `scripts/select_sheets.py` are documentation helpers that
  regenerate the inventory and the selection. The download and build paths do
  not use them.
