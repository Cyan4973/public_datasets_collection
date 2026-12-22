# NOAA@NSIDC G10022 ESSA AVCS film mosaics: digitized raw brightness counts (uint8)

59 complete scanned-film daily Northern-Hemisphere visible mosaics from the
first-generation U.S. operational polar weather satellites ESSA-3, -5, -7 and
-9 (Advanced Vidicon Camera System), one per month from 1966-12 to 1972-11.
Each sample is the native uint8 `vis_brightness_raw` variable ("Digitized raw
brightness count") of one NOAA@NSIDC G10022 NetCDF4 file, written unchanged.

Source: Campbell, G. 2019. *NOAA POES Global Visible and Infrared Band Data
from ESSA (1966-1972) and NOAA (1972-1978) Satellites*, Version 1 (G10022),
NOAA@NSIDC, <https://doi.org/10.7265/N5PN93TV>; files at
<https://noaadata.apps.nsidc.org/NOAA/G10022/>.

## What the material is

ESSA/NOAA composited the day's AVCS vidicon frames into a polar-stereographic
hemispheric mosaic, photographed it to 35 mm film, and archived the film at
NOAA NCEI. In 2018 NSIDC scanned the film. `vis_brightness_raw` is that scan
in raw scanner pixel spacing: the Earth disk with cloud and snow/ice
brightness, seams between orbital swaths, the burned-in latitude/longitude
grid, coastlines and annotation, the off-Earth background, a gray step wedge
and the white film border. Images are 2410-3561 rows by 2410-4200 columns
(5.8-12.6 Mpx); the size changes with the scan.

Not emitted: `vis_norm_remapped` (normalized and reprojected to a fixed
2600x2600 grid, so a derived product), `flag_raw`, `flag_remapped`, the int16
`lat`/`lon` arrays, and the 256-entry `count_normalization` table (raw count
to normalized reflectance), which is not applied.

## Scope and homogeneity

- **Satellites and medium:** ESSA-3/5/7/9 AVCS, 35 mm film
  (`media = film_or_glossy_print`, `instrument = AVCS`), northern hemisphere,
  visible band only.
- **Left out:** the southern hemisphere, the ITOS-1 and NOAA-1..5 platforms
  (second generation, scanning radiometers), the 1974-1978 *halftone* paper
  prints (a different medium), and the IR bands.
- **Excluded scans:** about 8% of the ESSA files I probed are low-resolution
  scans, at about 1340 px (ESSA-3/5/7 in parts of 1967-1969) or about 580 px
  (ESSA-9 in early 1970). Their pixel scale differs by a factor of 2 to 5, so
  they are a different digitizing regime and the recipe drops them. Every
  kept image has min(ny, nx) >= 2400.
- **Selection rule:** for each month, keep the qualifying file whose day is
  closest to the 15th (ties go to the earlier day, then to the satellite
  name).
  - Of the 72 months, 12 have no ESSA north-VIS file in the archive:
    1970-05..1971-02 and 1971-05..06, when ITOS-1 and NOAA-1 are archived
    instead.
  - 1968-04 has only low-resolution scans.
  - That leaves 59 samples: 13 ESSA-3, 7 ESSA-5, 6 ESSA-7 and 33 ESSA-9.
- **Pins:** `selection.tsv` pins every file's month, name, byte size and
  raster dimensions and sha256. `scripts/discover.py` documents how the list was
  derived: month listings plus a 32 KiB header range read of each candidate,
  652 headers probed. Run on the cached probes, it reproduces
  `selection.tsv` exactly.

## Decode

`scripts/h5lite.py` is the pure-stdlib HDF5 reader from the accepted
`noaa_cdr_seaice_conc_nh_daily_u8` recipe, with its logic unchanged. The files
were written by netCDF 4.4.1.1 / HDF5 1.8.17 and have these features:

- superblock 0, version-2 object headers, dense links (fractal heap plus v2
  B-trees);
- `vis_brightness_raw` chunked as (1, rows, nx) with shuffle (element size 1,
  so the identity) plus deflate level 5;
- chunks of about 256 KiB (rows = floor(262144 / nx) in every file
  probed), so roughly 23-49 per image, indexed by a version-1 B-tree; the
  last row band is an edge chunk, stored full size and trimmed.

`scripts/g10022.py` has two decode paths. Build resolves the link through the
name index and scatters chunks in B-tree order. Verify resolves it through the
creation-order index and assembles band by band, then byte-compares every
sample.

Both paths check the following for every file:

- the pinned size and dimensions;
- the global attributes `media`, `instrument`, `platform`/`satellite`, `id`,
  `license`, `data`, `creator_url`, and `time_coverage_start` falling 0-3
  days after the filename date;
- the variable attributes `long_name`, `_Unsigned` and `grid_mapping`, and
  that it has no `_FillValue`;
- the datatype (unsigned 8-bit), the exact filter pipeline, a filter mask of
  0, and a complete chunk lattice;
- every chunk inflating, with its adler32 checked, to exactly rows*cols
  bytes.

A synthetic self-test runs before download, build and verify
(`scripts/selftest_h5.py`). It covers a depth-1 v1 B-tree, edge chunks in
both axes, scrambled chunk order, decoy variables, and the rejection paths.

## Missing values and fill

There is no fill and no masking: all 256 codes are kept as stored. Off-Earth
background, film border and grid pixels are part of the scanned record. A
missing chunk is fatal and is never filled.

Build and verify reject an image with fewer than 32 distinct codes, or with
one code covering at least 90% of it. The largest single-code share is
recorded per sample (`top_share` in the index and in `ingest_stats.json`). In
the two files profiled during authoring it was 0.144 (code 255, film border,
ESSA-3 1966-12-15) and 0.075 (code 43, ESSA-9 1972-06-15).

### Realized profile (first full build, 2026-12-22)

- Code usage differs between scans. 36 images use 235-256 distinct codes.
  20 images use only 170-183 distinct codes, mostly spanning 0..255
  (ESSA-5/7/9, 1968-05..1972-04 in alternating stretches), which suggests
  the scanner applied a contrast stretch with gaps in the histogram. 3 images
  use 196-222 codes. All are stored as delivered; nothing is remapped.
- Four ESSA-9 images from 1970-01..04 (the scan sizes 2940², 3000² and
  3000x4200) have the white film border/background code 255 covering 49-54%
  of pixels. Their wider film frame includes more border. For all other
  images the largest single-code share is at most 0.26, and the median over all
  59 is 0.075.
- Strict v2 (`tools/autocollect/strict_v2.py gate`) returns verdict OK.
  - The nearest neighbour is MOLA AEDR shot energy u8, at fdist 0.245.
  - The next nearest are ChestX-ray14 radiographs (0.250) and Blender video
    luma (0.265).
  - Strict v2 found no fill warning; its sampled mode_share is 0.39.
  - best_bf is 2.175 with top op `zl.range_pack`; gap_pct is -4.69.

## Size

| Item | Size |
| --- | --- |
| Download (59 files) | 684,469,085 bytes |
| Primary output (59 samples) | 511,289,930 bytes = values |
| Values per sample (median 8,122,500) | 5,808,100-12,600,000 |

## License

The NSIDC landing page says: "As a condition of using these data, you must
cite the use of this data set." It states no other restriction. The imagery
is ESSA/NOAA operational film from the NOAA NCEI archive, a U.S. Government
work; the files' publisher is NOAA NCEI. Every file carries
`license = "No constraints on data access or use."`, which build and verify
check. This is the same basis as the accepted
`nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8` and
`noaa_ims_snow_ice_cover_u8`. Keep the citation in `manifest.toml`.

## Scripts

- `download.sh` runs the self-test and a 1-byte liveness probe, then
  resumable `curl -C -` fetches into `.part` files (with `--speed-limit` /
  `--speed-time`, no `--max-time`). It renames a file only when its size
  matches exactly and it has the HDF5 signature. It then fully decodes every
  file, and writes the `downloads/<id>/sha256.tsv` ledger.
  - sha256 is pinned in `selection.tsv` for all 59 files (2 from authoring,
    57 copied from the ledger of the first full download, 2026-12-22).
- `build.sh` writes the samples to
  `samples/<id>/vis_brightness_raw_u8/<date>_<sat>_<ny>x<nx>.u8`, plus
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` decodes every file independently and byte-compares. It also
  checks the index rows, duplicate content, floors, the cap, and the
  manifest totals.

Logs go to `$DATA_DIR/logs/<id>/`.
