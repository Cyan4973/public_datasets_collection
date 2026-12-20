# contact.engineering Bruker Dimension Icon AFM: Z-sensor height (native int32 codes)

This recipe collects atomic-force-microscopy (AFM) surface-height images
from original Bruker **Nanoscope v9.3-v10** files (Dimension Icon) that
authors uploaded to published contact.engineering surfaces. Each sample is
the first image of one file. In every pinned file that image is the
closed-loop capacitive Z position sensor channel,
`@2:Image Data: S [ZSensor] "Height Sensor"`, stored as 4-byte signed
integers. The codes are copied verbatim: no Z scaling, no detrending, no
flipping.

| series | regime (header markers) | maps | surfaces | shapes | bytes |
|---|---|---|---|---|---|
| `zsensor_capture_height_codes_i32` | unprocessed capture: `Offline Planefit: None`, `Plane fit: 0 0 0 5` exactly, Z scale soft value = 5.72205e-9 V/LSB x 2^32 = 24.576 V | 67 | 12 | 38 x 512², 16 x 1024², 10 x 1200², 3 x 256² | 165,341,184 |
| `zsensor_offline_planefit_height_codes_i32` | saved after NanoScope offline plane fit: `Offline Planefit: Full`, `Plane fit: a b c 2`, soft Z 0.0218-11.34 V (re-quantized) | 54 | 13 | 47 x 512², 3 x 1024², 3 x 256², 1 x 148x1024 | 63,258,624 |

Totals (realized build, 2026-12-20): 121 maps, 57,149,952 int32 values,
228,599,808 bytes. The saturation rule (drop a map with more than 1% of its
codes at its own minimum or maximum) dropped no map: in every map the
minimum and maximum each occur exactly once (max rail fraction 1.5e-5).
Drops would be listed in `filtered/<id>/ingest_stats.json`.

## Relation to the existing contact.engineering recipes

- `contact_engineering_nanoscope_afm_height_codes_i16` (accepted) takes the
  v5-v7 Nanoscope files whose first image is the 2-byte piezo `Height`
  channel. Its README explicitly excludes the v9/v10 files whose first image
  is a 4-byte `ZSensor` channel ("different width and sensor"). Those are
  exactly the files collected here, so the two recipes have no files in
  common. The physical quantity is also different: here the Z position comes
  from the closed-loop capacitive sensor, not from the piezo drive signal.
- `contact_engineering_bjp_in625_wyko_opd_height_f32` (accepted) takes Wyko
  `.OPD` white-light-interferometer files. Some surfaces used here (e.g.
  3275) also hold `.OPD`/`.OPDx` topographies. Those are never taken: the
  selection requires `datafile_format == "di"` and `channel_names[0][0] ==
  "ZSensor"`, and the header check requires the ZSensor first image.
- The same archive (TopoBank) feeds all three recipes. The instrument
  (Dimension Icon closed-loop sensor), the width (int32) and the files are
  new.

## Source and license

- Surface list: `https://contact.engineering/manager/api/surface/?limit=400`
  (388 published surfaces, listed anonymously on 2026-12-20). 122 Nanoscope
  (`di`) topographies have `channel_names[0][0] == "ZSensor"`, on 21
  surfaces, each the sole surface of one publication.
- Publication JSON `https://contact.engineering/go/publication/<id>/`
  (`Accept: application/json`), `license` field:
  - `ccby-4.0`: 115, 116, 117, 118, 119 (Pradhan et al., patterned
    surfaces), 136, 137 (Nečas et al., surface topography challenge), 328,
    329, 414, 415 (Kumar et al.), 384, 385 (Meng et al.), 416 (Schaefer et
    al.)
  - `cc0-1.0`: 155, 156, 157 (Schäfer et al.), 174, 175, 176, 177 (Scherrer
    et al.)
- Each publication has a DOI `10.57703/ce-*` (e.g. 115 → `10.57703/ce-whc88`).
  The DOI and license are pinned per file in `sources.tsv`, recorded per
  sample in `samples.jsonl`, and re-checked by `download.sh` on every run.
  The run aborts on any change.
- Datafile URLs (`datafile.file`) are signed S3 links
  (`s3.bwsfs.uni-freiburg.de`, `Expires` about 1 h after the API call).
  `download.sh` therefore re-fetches `/manager/api/surface/<id>/`
  immediately before every ranged GET, and a retry fetches a fresh URL.

## Selection

All 122 ZSensor-first headers were range-read (first 96 KiB). Every one has:

- version 0x09300200, 0x09400105, 0x09700104 or 0x10000102
- File list `\Data length` = 80960 (the parser reads it and does not assume
  it)
- first `\*Ciao image list` with `S [ZSensor] "Height Sensor"`,
  `Bytes/pixel: 4`, `Data offset == 80960` and
  `Data length == lines*samps*4`
- `Invalid Data Flag: None`
- Z scale `V [Sens. ZsensSens] (0.00000000572205 V/LSB) <soft> V`

These files are excluded or treated specially:

- **Excluded: topography 28933** (publication 175, `C57_.0_00005.spm`). Its
  S3 ETag (`4326adae783fe4d90dae79c38acc686b`), size, plane fit and Z scale
  equal those of topography 28929 (publication 174, `C48.0_00006.spm`), so
  it is the same file uploaded twice. The build also rejects any duplicate
  image by SHA-256.
- The 148-line x 1024-sample map (topography 28165, publication 155,
  `Realtime Planefit: Bow`) has the same offline-plane-fit markers as the
  rest of its series, so it is kept.
- Later images in each file (Peak Force Error, Amplitude Error, Phase,
  TM Friction, Deflection Error) are not fetched. Only the byte prefix
  `[0, 80960 + first image Data length)` is downloaded: 238,395,968 bytes
  out of 623,767,168 for the full objects.

That leaves 121 pinned files, 67 capture and 54 offline.

## Why two series

Both series hold the same quantity (Z-sensor height) in the same int32
container, but their code distributions differ completely.

**Capture** codes are the sensor position as recorded:

- The Z scale is fixed at 24.576 V full range (5.72205e-9 V/LSB), so
  height = code x 5.72205e-9 x ZsensSens nm/V. ZsensSens is 842.63, 838.16,
  250.15, 167.78 or 905.12 nm/V depending on the scanner calibration.
- Real topography occupies a narrow band at an absolute offset. In the
  probe maps: 131,027,382..138,322,921 (2 µm scan), 13,083,369..23,019,383,
  63,812,444..67,636,383, and 126,232,121..162,389,888 (1024²).
- Each extreme occurs once, and no probe map touches an int32 rail.
- Row means drift (e.g. 132.57 M → 133.96 M over the first 192 rows of
  topography 23720).

**Offline plane fit** codes are what NanoScope Analysis wrote after
removing a plane and re-quantizing the result to the full int32 range:

- One extreme pixel sits at or next to ±2147483647. In the probe maps the
  ranges are -2147483647..2084836923, -319544027..2147483647 and
  -1556528653..2147483646.
- Height = code x soft/2^32 x ZsensSens, and the soft value differs per
  file.

Mixing the two would merge two different value distributions, so each
regime is its own series. The regime is decided from header markers
alone, and download, build and verify all enforce it against the pinned
series.

## Saturation, missing values, degeneracy

- **Saturation:**
  - `rail_low_count` is the number of codes equal to the map minimum, and
    `rail_high_count` the number equal to the map maximum.
  - A map is dropped when either count exceeds 1% of its codes.
  - `int32_rail_count` also counts codes at -2^31, -(2^31-1) and 2^31-1.
    In the offline series this is usually 1: the single re-quantization
    extreme, which is a genuine data value and is kept.
  - In the 10 probe maps every map had exactly one code at its minimum and
    one at its maximum.
- **Missing values:** Nanoscope declares `Invalid Data Flag: None`. There
  is no fill code, and every code is kept.
- **Degenerate maps:** download, build and verify all fail on a map with
  fewer than 1024 distinct codes or a mode covering more than 50% of
  codes. The probe maps have 217,517 to 1,048,048 distinct codes.

## Decode

- The header is latin-1 text, `\*File list` … `\*File list end`, padded to
  the File list `\Data length`.
- The parser splits it into `\*` sections. In the first `\*Ciao image list`
  it reads `\Data offset`, `\Data length`, `\Bytes/pixel`, `\Samps/line`,
  `\Number of lines`, `\@2:Image Data` and `\@2:Z scale`, plus the
  `\@Sens. ZsensSens` line.
- It asserts the ZSensor channel, 4 bytes/pixel,
  `Data length == lines*samps*4` and that the prefix ends exactly at the end
  of the first image. Then it copies the bytes unchanged.
- The values are unpacked with `array('i')` (itemsize asserted to be 4,
  byteswapped on big-endian hosts). Only the statistics use the decoded
  values. The sample bytes are the file bytes.
- Row order is file order: `Number of lines` rows of `Samps/line` values.
  `frame_direction` is recorded per sample (63 Down and 4 Up for capture,
  36 Down and 18 Up for offline).

`samples.jsonl` records, per sample:

- publication, DOI, license, surface, topography, datafile id, filename,
  object size and ETag
- Nanoscope version and the channel list of the file
- scan size, line and frame direction, realtime and offline plane fit, the
  `Plane fit` coefficients
- Z-scale string, hard V/LSB, soft V, ZsensSens value and unit
- min/max, distinct codes, rail counts, mode fraction, SHA-256

`scripts/nanoscope_zsensor.py selftest` runs on synthetic v9 files. It
checks:

- the int32 round trip (array vs struct)
- regime classification, including an offline-flagged full-range file
  and a capture-like file with non-zero coefficients, both → unclassified
- rail counting at -(2^31-1) and at an arbitrary clip value
- HTTP header parsing after a redirect, and rejection of an ETag or size
  mismatch
- rejection of a Height-first v5-style file, a 2-byte ZSensor, a v7
  version, a constant image, too few codes, a regime mismatch, a head-hash
  mismatch, a truncated prefix and a Data length mismatch

`download.sh` and `build.sh` both run the self-test first.
`scripts/verify_zsensor.py` re-derives everything independently: a
byte-regex header scan, `struct` decoding and a dict histogram.

## Breadth check (Strict v2 gate)

`tools/autocollect/zlsim.py gate` was first run on 10 probe maps (STRONG),
then again on the full build of 121 maps:

| series | best_bf | top op | production geomean | gap | nearest fdist (family, d_bf) |
|---|---|---|---|---|---|
| capture | 1.72 | `zl.range_pack` | 1.56 | -12.2% | 0.092 (MBARI MARS hydrophone PSD f32, 0.084) |
| offline | 1.62 | `zl.delta_int` | 1.30 | -21.6% | 0.189 (ARNI room impulse response f32, 0.280) |

Verdict on the full build: **STRONG**. No redundant series, no sibling
clones, no fill or interleave warnings. The low bits are sensor noise, so
the ratios are modest.

## Running

```
bash staging/contact_engineering_nanoscope_v9_zsensor_height_codes_i32/download.sh   # ~238 MB of ranged GETs
bash staging/contact_engineering_nanoscope_v9_zsensor_height_codes_i32/build.sh
bash staging/contact_engineering_nanoscope_v9_zsensor_height_codes_i32/verify.sh
```

Logs go to `$DATA_DIR/logs/contact_engineering_nanoscope_v9_zsensor_height_codes_i32/`.
