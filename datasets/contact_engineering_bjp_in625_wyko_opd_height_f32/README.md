# contact.engineering BJP Inconel 625: Bruker Contour GT-I VSI height maps (float32)

This recipe collects 72 surface-topography height rasters, each 1280x960 and
stored in native IEEE-754 float32. They were measured by vertical scanning
white-light interferometry (VSI) on a Bruker Contour GT-I (Acuity XR) and
show binder-jet-printed Inconel 625 samples, green and at 7 sintering states
(1270 C for 0 h; 1285 C for 0, 0.25, 0.5, 0.75, 1 and 1.5 h). The data was
published by Brown, Nescio, Chadha, Zheng, Abelev, Chmielus and Jacobs
(University of Pittsburgh) as eight CC BY 4.0 contact.engineering
publications (207-214).

| series | objective | field | pixel | Wavelength (nm/raw unit) | maps |
|---|---|---|---|---|---|
| `bjp_in625_vsi_2p5x_raw_height_f32` | 2.5x | 1.925 x 1.443 mm | 1.504 um | 72.1038 | 24 |
| `bjp_in625_vsi_10x_raw_height_f32` | 10x | 471.9 x 353.9 um | 0.369 um | 73.7611 | 24 |
| `bjp_in625_vsi_50x_raw_height_f32` | 50x | 95.3 x 71.5 um | 0.0745 um | 78.5926 | 24 |

Each publication contributes 3 locations per objective. One sample is one
complete measurement: 1,228,800 float32 values, 4,915,200 bytes. The primary
output totals 353,894,400 bytes.

## Source and license

- Publication JSON: `https://contact.engineering/go/publication/<207..214>/`
  (with `Accept: application/json`). Every record has
  `"license":"ccby-4.0"`, and its DataCite `rightsList` gives
  `rightsIdentifier: CC-BY-4.0`. `download.sh` re-checks all eight at run
  time and aborts if any differs.
- Surface JSON: `https://contact.engineering/manager/api/surface/<3907..3914>/`
  lists the topographies and their datafile objects. The `datafile.file` URL
  is a signed S3 link (`s3.bwsfs.uni-freiburg.de`) that is regenerated on
  every call. The recipe therefore pins topography id, datafile id,
  filename, byte size and MD5 (S3 single-part ETag, checked against a real
  download) in `sources.tsv`, never the URL.
- Cite the eight DOIs: 10.57703/ce-zrz5d, ce-mt42a, ce-8utcq, ce-c8qsu,
  ce-wyzaj, ce-jn7yt, ce-y2cwn and ce-r7p33. The associated article is
  Brown et al., "The Difficulty of Measuring Surface Topography in Additive
  Manufacturing", ASME Journal of Tribology (2025).

## Selection

The surfaces hold 127 `.OPD` topographies from the Bruker Contour GT-I. The
recipe keeps the 72 original acquisitions (24 per objective) and excludes:

- 52 `*datarestore*` and 3 `*tiltremoved*` files. Range probes on sampled
  pairs showed that they are re-exports of the same acquisition: identical
  `TimeStamp`, `SequenceNumber` and leading Raw values, with Vision64 data
  restore (interpolated fills) or plane removal applied. Keeping them would
  duplicate content and add interpolated, non-measured pixels. 3 of the 52
  datarestore files (surface 3910) are a 20x acquisition from 2021-09-28
  whose original is not published. They are excluded too, since a 3-map
  series would be thin and holds only processed data.
- All other instruments and formats on the same surfaces: KLA-Tencor
  AlfaStep stylus `.xyz` and Keyence VR-3200 `.zon`.

Build and verify reject any duplicate acquisition `TimeStamp`, so a re-export
cannot slip back in.

## Why one series per objective

All maps store the same quantity (VSI surface height) in the same raw unit,
but the scaling differs by objective. The file's `Wavelength` block gives
the nm per raw unit: 72.10 for 2.5x, 73.76 for 10x and 78.59 for 50x, about
9% apart. Within each objective the Wavelength bits are identical, and both
scripts enforce this. The lateral pixel size also differs 20x between the
2.5x and 50x objectives, which changes the pixel-to-pixel statistics.
Rather than mixing those regimes, each objective is its own series. The
contact.engineering `unit` field ('mm' for the 2.5x set, 'um' for the
others) is only a display choice: the OPD Raw encoding is the same and no
file has a `Mult` block.

## Decode

An OPD file consists of a 2-byte header, then a directory of 24-byte
entries `<16s name, int16 type, int32 size, uint16 flags>`. The first entry,
`Directory`, has size 24 x entry_count (1000 entries in these files). Blocks
tile the rest of the file in directory order, and empty entries have size 0.
`Raw` is a type-3 block holding `int16 xsize=1280, ysize=960, elemsize=4`
followed by 1,228,800 little-endian float32 values, stored as 1280 runs of
960 (y varies fastest). The recipe copies those bytes unchanged. No height
scaling, detrending, filling or transposition is applied. The Wavelength,
Magnification, Pixel_size, acquisition date and time, and the invalid count
are written to `samples.jsonl` as metadata.

## Missing-value policy

Invalid pixels keep the native OPD sentinel `0x7f000000` (1.7014118e38) in
place. Any other NaN, Inf or |v| >= 1e37 value is fatal, as is a map with
more than 50% invalid pixels. `samples.jsonl` and
`filtered/<id>/ingest_stats.json` report the invalid count and fraction for
each map. Realized invalid fractions (build 2026-11-30): 2.5x 0.0011%
overall (318 pixels), 10x 0.023% (6,704), 50x 0.25% (74,829). The worst map is
50x topography 31005 at 2.46%, and every map is below 2.5%. The API flags
`has_undefined_data` on about half of the original maps.

## Scripts

- `download.sh` fetches the 8 publication and 8 surface JSON records, then
  runs `scripts/opd.py resolve`. That step checks the licenses and
  publication-surface links, then checks each pinned topography's datafile
  id and filename, format `opd`, instrument, 1280x960 resolution and field
  size. Next it fetches each file with resumable curl (`-C -`, stall-based
  abort), checks its size and MD5, and runs `scripts/opd.py check`. Expected
  total: 72 files, 444,313,037 bytes, plus about 1 MB of JSON.
- `build.sh` uses local files only (`scripts/opd.py build`). It re-checks
  size, MD5, structure, objective scaling and timestamp uniqueness, then
  writes the samples, the index and `ingest_stats.json`.
- `verify.sh` runs `scripts/verify_opd.py`, which re-derives everything from
  the source files through an independent directory walk. It checks that
  each sample is byte-equal to the Raw block, recounts the sentinels, checks
  the range and the distinct-value floor (at least 10,000 distinct valid
  values per map), the hashes, unique content and timestamps, and the
  manifest counts.
