# NOAA NHC SLOSH MOM storm-surge inundation (high tide), uint8 1-ft depth bins

Native uint8 storm-surge inundation depth-bin codes from the NOAA National
Hurricane Center (NHC) Storm Surge Unit's **SLOSH Maximum-of-MEOWs (MOM)**
inundation rasters for the high-tide scenario. These are the data behind the
Storm Surge Hazard Maps (<https://www.nhc.noaa.gov/nationalsurge/>). Each
raster is the cell-wise maximum, over thousands of hypothetical hurricanes of
one Saffir-Simpson category, of the SLOSH hydrodynamic model's surge envelopes,
mapped to inundation depth above ground. Depths are stored as 1-foot bins:

| code | meaning (RAT `data_range`) |
|---|---|
| 1 | 00 to 01 foot above ground |
| 2..20 | (k-1) to k feet above ground |
| 21 | Greater than 20 feet above ground |
| 100 | Area not mapped for inundation (Jamaica v4 only), **dropped** |
| 255 | GDAL nodata (outside the basin or not inundated), **dropped** |

## Scope

There is one sample per basin × category raster: 42 samples, 607,941,116 bytes
of uint8.

| zip (release) | categories | depth cells |
|---|---|---|
| Jamaica v4 (2025-09-23) | 1-5 | 8,483,132 |
| Southern California v3 | 1-2 (all published) | 3,984,646 |
| Guam v3 | 1-5 | 3,030,365 |
| American Samoa v3 | 1-5 | 1,819,285 |
| Little Cayman / Cayman Brac v4 | 1-5 | 171,213 |
| Central Bahamas v4 | 1-5 | 154,472,115 |
| Northwest Bahamas v4 | 1-5 | 51,789,273 |
| Grand Cayman v4 | 1-5 | 340,728,488 |
| Southeast Bahamas / Turks and Caicos v4 | 1-5 | 43,462,599 |

The median sample has 2,356,323 values (mean of the two middle samples; verify reports the upper one, 2,489,799). The smallest is Little Cayman Cat1
(24,822) and the largest is Grand Cayman Cat5 (106,173,764). These counts come
from the producer's `.aux.xml` histograms, and build/verify check them exactly.

Excluded on purpose:
- **Yucatan v3**: about 760 M depth cells, which would exceed the 1 GB output
  cap on its own.
- **CONUS v4**: a 1.65 GB zip, with rasters of 770-890 MB each.
- **The 2018 `_HighTide` releases** (PR, USVI, Hawaii, Hispaniola): older 2018
  processing generation (`_HighTide` members; the un-dated
  PR/USVI/Hawaii/Hispaniola zips are identical copies of the `*_11_2018.zip`
  files), no code 100, and Hispaniola adds a Category 0 raster.

## Conversion

1. `download.sh` fetches the 9 zips, 233,448,312 bytes in total. It checks the
   pinned size, the SHA-256 for the six zips up to 28 MB, all 126 pinned members
   (size and CRC32), the TIFF layout and the RAT labels.
2. `build.sh` reads each `*_Category<N>_MOM_Inundation_HIGH.tif` from its zip
   and checks the classic little-endian TIFF: uint8, LZW, predictor 1,
   128×128 tiles, nodata `255`. It decodes the tiles with a pure-stdlib TIFF
   LZW decoder and skips tiles that decode to all 255. It walks the raster
   row-major, clips the right-edge padding, deletes bytes 255 and 100, and
   writes the remaining codes unchanged as raw uint8.
3. The per-code counts of every sample, plus the dropped-100 count, must equal
   the producer's `.tif.aux.xml` `HistCounts` and the `.tif.vat.dbf` `Count`
   column.
4. `verify.sh` re-decodes every raster and requires byte equality. It
   cross-checks up to 200 non-trivial tiles per raster with an independent
   bit-serial LZW decoder, recounts codes from the emitted bytes, and rejects
   degenerate, duplicate or near-identical-category samples and manifest
   mismatches.

Spatial resolution differs by basin. Eight zips use a geographic lat/lon grid
(GTModelType 2), with cells of about 3 m (American Samoa, Guam) to about 12 m
(Jamaica, Little Cayman / Cayman Brac, Bahamas, Turks and Caicos). Grand Cayman v4 alone is a
projected grid with 1 m cells: ModelPixelScale (1, 1), and its `.tfw` puts the
upper-left corner at (452835.5, 2147829.5), which matches UTM zone 17N. The
layout check takes the CRS type from GTModelTypeGeoKey. If that key is absent,
it infers degrees or metres from the cell size. Each index row records
`crs_model`, `pixel_size` and `upper_left_xy`. Quantity, unit, bin semantics,
model and tide scenario are the same across all rasters.

## License

These are US Government works and are in the public domain, per the NWS
disclaimer (<https://www.weather.gov/disclaimer>): "The information on
National Weather Service Web servers and Web sites is in the public domain,
unless specifically annotated otherwise, and may be used freely by the
public." The per-file FGDC `useconst` adds only a planning-use disclaimer.

## Files

- `sources.tsv`: the 9 zips (size, SHA-256 where pinned, `-` otherwise, basin, release,
  categories).
- `members.tsv`: the 126 pinned members (uncompressed size, CRC32).
- `scripts/slosh.py`: decoder, self-test, check-zip, build and verify.
- `scripts/discover_pins.sh`, `scripts/zip_pins.py`: how the pins were
  resolved (HEAD plus central-directory tail reads). They are not used by the
  pipeline.
