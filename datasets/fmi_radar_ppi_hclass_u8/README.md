# FMI Korpo weather radar, 0.5° PPI hydrometeor classification (QC), uint8

Dual-polarization **hydrometeor classification** from the lowest (0.5°)
plan-position-indicator scan of the Finnish Meteorological Institute's Korpo
(`fikor`) C-band radar on the Archipelago Sea, after FMI quality control. FMI
publishes every 5-minute scan as a GeoTIFF in the public AWS bucket
`fmi-opendata-radar-geotiff`. Each file holds one 2003 x 2003 raster with
250 m pixels on the TM35FIN grid (EPSG:3067), a 500 km square centred on the
radar.

This recipe collects one product, `<timestamp>_fikor_ppi_0.5_hclass_qc.tif`.
The pixels are emitted unchanged as uint8 class codes. FMI's
[Radar data on AWS S3](https://en.ilmatieteenlaitos.fi/radar-data-on-aws-s3)
page documents *"rain classification (hclass), conversion: 0=no signal,
1=non met, 2=rain, 3=wet snow, 4=dry snow, 5=graupel, 6=hail"*:

| code | meaning |
|---|---|
| 0 | no signal (inside coverage) |
| 1 | non-meteorological echo |
| 2 | rain |
| 3 | wet snow |
| 4 | dry snow |
| 5 | graupel |
| 6 | hail |
| 255 | GDAL NoData: outside the 250 km coverage disc (the square's corners, 21.57% of every raster) |

GDAL_METADATA declares `UNITS HCLASS` with no scale or offset; the TIFF
declares `GDAL_NODATA 255`.

## Scope

- 99 scans, one per sample: 2003 x 2003 uint8 = 4,012,009 values each,
  397,188,891 primary bytes in total.
- Download: 99 GeoTIFFs, 11,355,976 bytes (67–201 KB each).
- Scan times run from 2025-03-03 to 2026-03-19 at 03, 09, 15 or 21 UTC.
  There are eight scans per calendar month, except January 2026 (7) and
  February/March 2026 (6). The 13 months cover all seasons, so the class mix
  changes over the year: dry/wet snow in winter, rain with some graupel and
  hail in summer convection, mixed phases in the transition months.
- The full population of this product in the Rack 10.7 window is on the
  order of 110,000 scans (288 per day). About 100 MB is enough for
  downstream selection, so the recipe takes a bounded, echo-bearing,
  season-balanced subset.

### How the scans were chosen (`discover.sh`, metadata only, run 2026-12-16)

1. HEAD all 1,584 candidates: every day from 2025-03-01 to 2026-03-31 at
   **03/09/15/21 UTC**. 1,554 exist; 30 return 404 (outages). These hours are
   deliberately disjoint from the 00/06/12/18 UTC grid used by the accepted
   `fmi_radar_ppi_vrad_u8` recipe, so the scan list stands on its own and no
   scan time is shared with it.
2. For each day, keep the largest of the four files. The LZW size of the
   class raster tracks the area covered by non-zero classes: about 35–55 KB
   for a quiet scan, up to about 200 KB for widespread precipitation.
3. For each month, rank those day-best scans by size, keeping only files of at
   least 65,000 bytes. Read an 8 KiB header range of each and run the same
   product check that `download.sh` uses (layout, GDAL metadata, description,
   Software tag). Take the first eight that pass, skipping any scan on the
   same or an adjacent day as an already chosen one, so samples are at least
   two days apart. Winter months have fewer echo-rich days, hence 7/6/6.

`sources.tsv` pins each object's key, size, ETag (single-part MD5),
Last-Modified, S3 version id and Software tag. `download.sh` fetches by
version id.

## Homogeneity

One site, one elevation, one quantity, one QC flavour, one 7-class code
table, one grid and one processing-software version. The `ppi_0.5_hclass_qc`
file name spans several processing eras, checked during authoring:

| period | Software tag | header | used |
|---|---|---|---|
| ≤ 2025-02 (e.g. 2025-02-20 12:00) | `Rack_fmi.fi 8.3.2` | `COMP:HCLASS:PPI:elangles(0.5)` | no |
| 2025-03-01 .. 2026-03-20 | `Rack_fmi.fi 10.7` | `COMP:HCLASS:PPI:elangles(0.5)`, GDAL items IMAGETYPE/TITLE/UNITS only | **yes** |
| sporadic (2026-01-02 03:00) and 2026-03-23 onward | `Rack_fmi.fi 16.4` | `COMP:PPI(0.5)[0.5]:HCLASS`, adds GDAL `OFFSET -1` / `SCALE 1` | no |

Eight ranked candidates failed the header check during discovery, all of them
Rack 16.4 files; they were skipped, not patched. Every pinned file must carry
exactly the GDAL metadata `IMAGETYPE "Weather Radar,fikor"`, `TITLE "PPI:"`,
`UNITS "HCLASS"` (nothing else), GDAL_NODATA `255`, Software
`Rack_fmi.fi 10.7`, description `COMP:HCLASS:PPI:elangles(0.5)`, and the
pinned pixel scale and tiepoint. Its pixels must lie in {0..6, 255}. The
other FMI radars (`fivim`, `fiuta`, ...) also publish hclass, but they were
left out to keep one radar and one elevation.

## Conversion

1. `download.sh` runs the decoder self-test. It fetches each pinned object by
   version id with resumable curl into `.part`, then checks exact size and
   MD5. It then runs `scripts/fmihclass.py check-header` on the full file: the
   layout and metadata above, all 16 tiles decoding to exactly 512 x 512, and
   the same code-set, NoData-geometry and near-empty rules as the build. Only
   then is the file renamed into place.
2. `build.sh` runs the self-test, then decodes each scan. It parses the classic
   little-endian TIFF IFD and LZW-decodes the 16 tiles (MSB-first codes,
   Clear 256, EOI 257, early change, 9–12 bit). Tiles are placed row-major on
   a 2048 x 2048 canvas and cropped to 2003 x 2003, which drops GDAL's
   edge-tile padding. The codes are written unchanged to
   `samples/fmi_radar_ppi_hclass_u8/fikor_ppi_0p5_hclass_qc_u8/<YYYYMMDDHHMM>.bin`
   with an index row in `index/fmi_radar_ppi_hclass_u8/samples.jsonl`. Index
   extras include scan time, per-class pixel counts, source key, version id,
   MD5 and SHA-256. Per-scan class fractions go to
   `filtered/fmi_radar_ppi_hclass_u8/ingest_stats.json`.
3. `verify.sh` re-decodes every source scan, compares the result byte-for-byte
   with the emitted sample, and re-checks hashes, index fields (including the
   per-class counts), manifest totals and the missing-value policy. Across the
   series it requires all five meteorological classes (2..6), at least 12
   calendar months, and no single code at 80% or more of all pixels.

The TIFF parser and LZW decoder are those of the accepted
`fmi_radar_ppi_vrad_u8` recipe (same bucket and GeoTIFF layout), which were
cross-checked there against an independent bit-serial TIFF-LZW
implementation. Only the product pins and the semantic checks changed. During
authoring, the full pipeline (download, build, verify) ran on a 3-scan subset
in a scratch directory, and verify rejected a one-bit tamper of a sample.

## Missing values

Codes 255 (NoData, outside coverage) and 0 (no signal inside coverage) stay
in place as native codes. A scan fails if the 255 fraction is outside
0.20..0.30 (it is a fixed 865,338 pixels, 21.57%, in every probed scan). It
also fails if meteorological classes (2..6) cover less than 1% of the
raster (about 40,000 pixels), if fewer than two meteorological classes occur, if any code lies
outside {0..6, 255}, if rows are near-identical, or if it duplicates another
raster.

The near-empty threshold was first 3%. The first download attempt rejected
2025-09-08 21:00 (73,768 bytes) at 2.97%: a scattered late-summer
convective scan. Fragmented cells compress worse than broad winter snow
shields, so file size overstates echo coverage in summer. The threshold was
lowered to 1%. It still rejects quiet scans, and the scan list was not
changed.

## Authoring probes (2026-12-16)

| scan | file bytes | no signal (0) | rain (2) | wet snow (3) | dry snow (4) | graupel (5) | hail (6) |
|---|---|---|---|---|---|---|---|
| 2025-03-05 00:00 (not pinned) | 129,952 | 32.2% | 1.06% | 4.05% | 41.1% | 0.014% | ~0 |
| 2025-07-15 00:30 (not pinned) | 56,005 | 74.4% | 2.18% | 1.34% | 0.51% | 0.013% | 0.002% |
| 2026-01-13 09:00 (pinned) | 70,967 | 69.4% | 0.02% | ~0 | 9.06% | 0 | 0 |
| 2026-01-24 09:00 (smallest pin) | 67,028 | 70.7% | 0.01% | 0.05% | 7.66% | 0 | 0 |
| 2026-03-19 15:00 (pinned) | 71,806 | 68.9% | 0.01% | ~0 | 9.54% | ~0 | ~0 |

NoData is 21.57% in each. Code 1 (non-meteorological) did not occur in any
probed QC scan: FMI's quality control appears to remove non-meteorological
echo before classification. The recipe allows code 1 but does not require
it.

## License and attribution

FMI's [Radar data on AWS S3](https://en.ilmatieteenlaitos.fi/radar-data-on-aws-s3)
page says (re-checked 2026-12-16): *"The data is licensed by the Creative
Commons Attribution 4.0 International license (CC BY 4.0)."* The AWS Open
Data Registry entry (`fmi-radar.yaml`) lists CC BY 4.0. Attribute the
Finnish Meteorological Institute.

## Caveats

- Categorical, very low-cardinality material: 7 classes plus NoData, and
  code 1 is effectively absent. Code 0 dominates inside coverage, so the
  rasters compress very well (the source LZW files are already 20–60x
  smaller than the emitted rasters). Code 0 is the majority value in most
  scans (about 70% in the smallest picks); verify enforces only the <80%
  series-wide fill ceiling.
- Selection by file size favours echo-rich scans. That is intended (quiet
  scans are almost entirely 0 and 255), but it biases toward widespread
  precipitation. Winter picks (2026-01..03) are almost purely dry snow.
  Summer picks mix rain and wet snow with a comparable share of dry snow,
  because at long range the 0.5° beam passes above the freezing level and
  samples ice aloft. Graupel appears in 74 of the 99 scans and hail in 21,
  but both are rare (graupel 0.11% and hail 0.002% of all pixels).
- This is an operational Cartesian resampling of polar gates, not raw gates.
- Nearest families: `fmi_radar_ppi_vrad_u8` (same bucket and radar, Doppler
  velocity: a different product file and quantity), and the categorical
  rasters `noaa_ims_snow_ice_cover_u8`, `sentinel2_l2a_scene_classification_u8`
  and `esa_worldcover_landcover_tiles_u8`. The queued
  `noaa_mrms_conus_precipflag_codes_u8` candidate (MRMS surface precipitation
  type) is the closest conceptual neighbour. The Strict v2 gate decides
  similarity; codes are not remapped to avoid a match.

## Commands

```bash
bash staging/fmi_radar_ppi_hclass_u8/download.sh
bash staging/fmi_radar_ppi_hclass_u8/build.sh
bash staging/fmi_radar_ppi_hclass_u8/verify.sh
```

`discover.sh` is documentation of how `sources.tsv` was resolved. It sends
about 1,600 HEAD requests plus header range reads, and writes
`sources.tsv.new` for review. The download, build and verify scripts never
run it.
