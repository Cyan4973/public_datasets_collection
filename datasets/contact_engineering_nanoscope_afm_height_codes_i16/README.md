# contact.engineering Nanoscope AFM height images (native int16 Z codes)

This recipe collects atomic-force-microscopy (AFM) surface-height images from
the original Digital Instruments / Veeco / Bruker **Nanoscope** files
(controller file versions 5.12-7.30) that authors uploaded to published
contact.engineering surfaces. Each sample is the first image of one file,
which is always the `Height` channel stored as 2-byte signed integers. The
codes are copied verbatim: no Z scaling, no detrending, no flipping.

| series | regime (header markers) | pinned files | realized maps | surfaces | shapes (realized) | bytes |
|---|---|---|---|---|---|---|
| `nanoscope_capture_height_codes_i16` | unprocessed capture: `Offline planefit: None`, `Plane fit: 0 0 0 5` exactly (all three coefficients zero), full-range Z scale | 142 | 135 | 12 | 135 x 512² | 70,778,880 |
| `nanoscope_offline_planefit_height_codes_i16` | saved after NanoScope offline plane fit: `Offline Planefit: Full`, `Plane fit: a b c 2` | 83 | 83 | 16 | 49 x 1024², 31 x 512², 3 x 256² | 119,406,592 |

Saturation is measured at each map's own extremes:

- `rail_low_count` is the number of codes equal to the map minimum.
- `rail_high_count` is the number of codes equal to the map maximum.

Measuring at the map's own extremes matters because the capture
controller's high rail is +32766, not +32767. A map is dropped when either
count exceeds 1% of its codes. Seven capture maps were dropped:

| topography | publication | rail | share of codes |
|---|---|---|---|
| 29365 | 193 | -32768 | 3.49% |
| 31864 | 270 | -32768 | 12.42% |
| 31865 | 270 | -32768 | 5.04% |
| 31873 | 270 | +32766 | 4.64% (12,172 codes) |
| 31874 | 270 | +32766 | 4.28% (11,212 codes) |
| 31903 | 273 | -32768 | 5.03% |
| 31910 | 273 | -32768 | 1.90% |

No offline maps were dropped. The drops, with their counts, are listed in
`filtered/<id>/ingest_stats.json`. Retained maps keep their rail codes:

- Four retained capture maps still touch a controller rail:
  - 29364: 2,084 codes at -32768 (0.795%, the most saturated low rail kept)
  - 31872: 2,500 codes at +32766 (0.954%) and 2 at -32768
  - 31902: 285 codes at -32768 and 7 at +32766
  - 29373: 4 codes at +32766
- In 79 of the 83 offline maps, the minimum and maximum each occur only
  once or twice (the re-quantized extreme pixel). The clearest exception
  is offline 32499. It is clipped at -22331/+22330, with 3,965 (0.38%) and
  3,030 (0.29%) codes at those values.

Realized: 218 maps (190,185,472 bytes) from 28 publications and 28
surfaces, against the 37 surfaces and 247 v5-v7 Height files found during
selection (see Selection for the 22 excluded files and the 7 dropped
maps). Instruments and Nanoscope versions, read from `\Microscope` and
`\Description` in the headers:

- Capture:
  - Dimension V, v0x07200000: publications 39 and 42-44, 60 maps
  - Extended MultiMode, v0x05120000: publications 193-196
  - Extended BioScope, v0x05120000: publications 270-273
  - The two v0x05120000 instruments together give 75 maps.
- Offline:
  - Dimension V: publications 25-29 (v0x05120000, 21 maps) and 343, 344,
    349 (v0x07300000)
  - Quadrexed D3100, v0x05330001: publications 340, 342, 345 and 347,
    8 maps
  - Publications 263-265 and 408 (v0x07300000): `\Description: SpmLab`
    and `\Microscope: None`. These files were written in Nanoscope
    format by SPMLab software, not directly by a Bruker controller. They
    still carry the standard offline-plane-fit markers.

## Source and license

- Surface list:
  `https://contact.engineering/manager/api/surface/?limit=400` (388
  published surfaces, 4,385 topographies, listed anonymously on 2026-11-30).
  370 topographies have `datafile_format == "di"` (Nanoscope), on 59
  surfaces.
- Publication JSON `https://contact.engineering/go/publication/<id>/`
  (`Accept: application/json`). For the 59 publications the `license`
  field is `ccby-4.0` for 52 and `cc0-1.0` for 7. All 28 publications this
  recipe uses are `ccby-4.0`. The CC0 ones (155-157, 174-177) hold only
  v9+ ZSensor files and are excluded on format grounds. `download.sh`
  re-fetches every pinned publication and aborts unless the license is
  `ccby-4.0`/`cc0-1.0` and equal to the pinned value.
- Datafile URLs (`datafile.file`) are signed S3 links
  (`s3.bwsfs.uni-freiburg.de`) that expire, so `download.sh` re-queries
  `/manager/api/surface/<id>/` on every run. `sources.tsv` pins topography
  id, datafile id, filename, size and MD5. The MD5 is the S3 single-part
  ETag, which matched `md5sum` on 8 probe downloads.
- Cite the per-sample DOI (`doi` field in `samples.jsonl`, also in
  `sources.tsv`). Authors by publication: 25-29 Thimons et al.; 39, 42-44
  Gujrati et al.; 193-196 Ma et al.;
  263-265, 408 Ugar et al.; 270-273 Cihan et al.; 340/342/345/347 Esawi
  et al.; 343/344/349 Persson et al.

## Selection

I range-read the header (first 48 KB) of all 370 Nanoscope files:

- 123 are v9.x/v10.x files whose first image is a 4-byte `ZSensor`
  ("Height Sensor") channel. They are excluded: different width and sensor.
- 247 are v5.12-7.30 files whose first image is
  `@2:Image Data: S [Height] "Height"` with `Bytes/pixel: 2`, on 37
  surfaces. In every one, `Data length == lines*samps*2` and
  `Data offset == header length`.
  - 157 files with `Offline planefit: None`, `Plane fit: ... 5` and a
    full-range Z scale. Of these, 142 have `Plane fit: 0 0 0 5` exactly and
    form the capture series. 15 are excluded: the version-0x05320001
    `*_mod.00x` files of publications 221, 225, 235 and 236 (Spies et al.;
    surfaces 4013, 4017, 4027 and 4028; topographies 31327, 31329, 31332,
    31333, 31405, 31412, 31414, 31465-31468 and 31471-31474). Their plane
    fit coefficients are non-zero (e.g. `2350.1 1165.2 2671.22 5`), and 13
    of them have every row mean exactly 0. So they were processed after
    capture, but they were not re-quantized to full range like the offline
    series. They fit neither regime.
  - 86 offline-plane-fitted files → offline series; 3 are dropped as
    byte-identical re-uploads (publication 350 / surface 4188 re-posts
    files of publications 343, 344 and 349), leaving 83.
  - 4 files (publications 286-289, "Digital instrument, Multimode") have
    `Offline planefit: None` but a Z-scale hard value of ~1e-8 V/LSB, which
    fits neither regime (probably re-written by third-party software).
    They are excluded.
  - That leaves 225 pinned files. The saturation rule then drops 7
    capture maps, giving 218.
- Only the first image of each file is used. Later images in the same file
  (the retrace `Height` that follows a trace `Height`, Phase, Amplitude,
  Amplitude Error, Friction, Deflection) are not collected. In 31 offline
  files (no capture files) the first Height image is itself the `Retrace`
  line direction. It is still the single first Height image of that file,
  and `line_direction` is recorded per sample.

## Why two series

Both series store the same quantity (AFM height) in the same int16
container, but the code lattice differs:

- **Capture**: codes are the controller's Z output as stored at
  acquisition. The header declares `Realtime planefit: Line` for 129 maps
  and `Offset` for 6. The stored rows still keep per-line offsets: no
  capture map has more than 1 row with |mean| < 1 code, and topography
  29364's row means range from -17501 to -3633. The Z scale is the fixed controller LSB
  (soft value = hard V/LSB x 65536 = 330 V or 440 V), so physical
  height = code x hard V/LSB x Zsens nm/V. Real topography usually uses a
  small part of the range (e.g. topography 9266: codes 676..1793).
- **Offline plane fit**: NanoScope Analysis fitted and removed a plane,
  then re-quantized the result so it spans most of the int16 range (probe
  maps: -32767..31500, -18960..32767, with the extreme pixel at a rail).
  The soft Z scale (0.06-445 V) records the new range, so height =
  code x soft/65536 x sensitivity, which differs per file.
  66 of the 83 maps also have every row mean at zero (|mean| < 1 code in
  more than 90% of rows; recorded per sample as `row_means_zero`). That
  means an additional offline line flatten was applied, which the
  `Offline planefit` field does not record. The other 17 maps are plane
  fit only:
  - all maps of publications 25, 26, 343 and 344
  - 3 of the 5 maps of publication 29
  - 4 of the 15 maps of publication 263

Mixing them would merge two different value distributions, so each regime
is its own series. The regime is decided from header markers alone, and
`sources.tsv`, build and verify all enforce it.

## Decode

The header is latin-1 text, `\*File list` … `\*File list end`, padded to
the File list `\Data length` (40,960 or 80,960 bytes here). The parser
splits it into `\*` sections. In the first `\*Ciao image list` it reads
`\Data offset`, `\Data length`, `\Bytes/pixel`, `\Samps/line`,
`\Number of lines`, `\@2:Image Data` and `\@2:Z scale`, plus the
`\@Sens. <name>` line that the Z scale refers to. It asserts the Height
channel, 2 bytes/pixel and `Data length == lines*samps*2`, then copies the
bytes unchanged.

Row order is file order: `Number of lines` rows of `Samps/line` values,
with the first stored row at the bottom of the image (Gwyddion and NanoScope
flip it for display). Per sample, `samples.jsonl` records the Z scale
header string, hard V/LSB, soft V, the sensitivity name, value and unit,
scan size (with unit, `~m` = µm), line/frame direction, realtime and
offline plane-fit settings, the `Plane fit` coefficients, Nanoscope
version, min/max, distinct codes, rail counts (codes at the map minimum and
maximum), `zeroed_rows` / `row_means_zero` and SHA-256.

`scripts/nanoscope.py selftest` runs the parser on synthetic files. It
checks the decode round trip, regime classification (including a capture-like
file with non-zero plane-fit coefficients → unclassified), rail counting
at -32768 and at a +32766-clipped high rail (with a single extreme pixel not
counted as saturation), the row-mean flag, and confirms that these are
rejected: a Phase-first file, a 4-byte Height file,
a v9 version, a constant image, a truncated file and a Data length mismatch.
`download.sh` and `build.sh` both run it first.

## Saturation and degeneracy

- Saturation: a map is dropped when more than 1% of its codes equal its
  minimum, or more than 1% equal its maximum. This catches -32768,
  +32766 (capture controller high rail), +32767 and any software clip
  value. Retained maps keep their rail codes, and each sample's index entry
  lists `rail_low_count` and `rail_high_count` under this definition.
- Degenerate: a file is fatal (download, build and verify all fail) if
  it has fewer than 64 distinct codes or a single code covers more than 50%.
  The floor was 256 at first, but topography 11060 (a 100 nm x 100 nm scan
  of an ultrasmooth DLC film, about 0.106 nm/LSB) legitimately spans only
  196 codes (about 21 nm), and its mode covers 1%. Low-range maps like
  this are real measurements, not defects.

## Scripts

- `download.sh`: runs the parser self-test, then fetches the 28
  publication and 28 surface JSON records. `nanoscope.py resolve` checks
  the license, the publication↔surface links, and each pinned topography's
  datafile id, filename, kind `raw`, format `di` and resolution. Each file
  is then fetched with resumable curl (`-C -`, stall-based abort) and its
  size and MD5 are checked, followed by `nanoscope.py check`. Expected
  total: 225 files, 419,602,432 bytes, plus about 2 MB of JSON.
- `build.sh`: local only. It re-checks size, MD5, header, regime, unique
  image content and the saturation rule, then writes samples, the index and
  `ingest_stats.json`.
- `verify.sh` → `scripts/verify_nanoscope.py`: an independent byte-regex
  header parse and `array`-based decode. It recomputes the regime (including
  the zero plane-fit coefficients for capture), the rail, row-mean and
  degeneracy rules for every pinned file and checks byte equality with the
  source image, the index fields, unique content, the dropped set and the
  manifest counts.

## Notes for review

- Nearest local relatives: `contact_engineering_bjp_in625_wyko_opd_height_f32`
  (same host, optical interferometer, float32, a different instrument and
  width) and, at 16 bits, the DEM int16 families (MOLA, SRTM), which may be
  zlsim neighbours of the offline-plane-fit series.
- Z scale and sensitivity differ per file (instrument settings). They are
  recorded per sample, not applied.
