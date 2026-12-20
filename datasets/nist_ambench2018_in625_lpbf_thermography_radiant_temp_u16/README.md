# NIST AM-Bench 2018 IN625 LPBF thermography: radiant temperature frames (uint16)

Per-frame radiant temperature images from NIST's in-situ high-speed thermal
camera (1,800 frames/s) during the two AM-Bench 2018 laser powder bed fusion
builds of IN625 bridge structures. The source is record
[mds11dn8h01j](https://data.nist.gov/od/id/mds11dn8h01j), doi:10.18434/M31935,
by Heigel, Lane, Levine et al.

- **License.** NIST open license (https://www.nist.gov/open/license). Works of
  NIST employees are not subject to copyright in the United States
  (17 U.S.C. 105). The RMM record declares this license and
  `accessLevel = public`, and `download.sh` re-checks both on every run. Cite
  the DOI.
- **Series.** `radiant_temp_frame_u16` is one primary series: native uint16,
  one sample per camera frame.
- **Scope.** The recipe takes 115 layers, one in ten, with layer numbers ending
  in 5. It keeps 12 evenly spaced active frames per layer, so the expected
  output is 1,380 frames and 125,686,080 bytes.

## Material

Two builds were made under one process condition: 195 W laser power, 800 mm/s
scan speed, 20 um layers and 0.1 mm hatch spacing, with 624 layers per build.
Each build part has 12 legs, then 45-degree overhangs, then a bridge, then tabs.
NIST published one MATLAB structure `Layer` per layer, grouped ten layers per zip
together with an MP4 of the same frames.

`Layer.RadiantTemp` is a `uint16` array of size R x 360 x N, where N is the number
of frames in that layer (about 1,400-3,500):

- The values are **radiant temperature in integer degrees Celsius**. They are
  blackbody-equivalent, with no emissivity correction.
- **0 means not measurable**, that is, below the camera's calibrated range.

Both points come from NIST's own MATLAB helpers in `MATLAB functions.zip`, and
`download.sh` checks the exact strings:

- `ConvertToTrueTemp.m` inverts the Sakuma-Hattori calibration on
  `double(RadiantTemp)+273.15` and keeps "points that were not measurable and
  had a radiant temperature of "0"" at 0.
- `MakeRadiantTempThermalVideo.m` labels the colour bar "Radiant temperature
  (°C). Emissivity required to calculate true temperature".

In probes, nonzero values run from 545 to about 1,200 °C, with about 600-660
distinct levels per layer.

## Selection

1. **Layers.** For every zip that supports Range requests and has a size and
   sha256 in the RMM record, take the `.mat` member whose layer number ends
   in 5. That gives 115 layers:

   | Build | Regions covered | Layers | Missing layers |
   |---|---|---|---|
   | 1 | legs 5-245, overhangs 255-345, bridge 355-575, tabs 605 and 615 | 60 | 585, 595 |
   | 2 | legs 5-205, overhangs 285-345, bridge 355-595, tabs 605 and 615 | 55 | 215-275 |

   Seven zips are excluded:
   - Build2 211-230 and 251-270: data.nist.gov serves them without Range
     support. A one-byte range request returns the whole file with HTTP 200.
   - Build1 581-600, Build2 231-250 and Build2 271-280: these have no size or
     sha256 in the RMM record, and their central-directory offsets do not
     match the served bytes. The pinned `.mat` offset lands one byte before a
     different member, the MP4.
2. **Active frames.** A frame is active when at least 1% of its pixels are
   nonzero: at least 454 pixels for 126 rows, 458 for 127 rows. This is the
   same idea as the accepted AM-Bench 2022 Photron recipe's beam-on rule.
3. **Frame pick.** With A the ascending list of active frame indices
   (n = |A|), pick `A[floor((2j+1)·n/24)]` for j = 0..11, or all of A when
   n ≤ 12. Neighbouring frames at 1,800 fps are near-duplicates, so the picks
   are about 50-150 frames apart.

Frames are never cropped, tiled or transposed.

## Decode

`scripts/members.tsv` was produced by `discover.sh` from the zip central
directories. It pins each member's record byte range, compressed and
uncompressed size, and CRC32. `download.sh` fetches each range with
`curl -r` and inflates it to check the CRC32 and the MAT header.

NIST published the layer files in **two formats**:

| Format | Layers | Count | Array |
|---|---|---|---|
| MAT v5 (`MATLAB 5.0 MAT-file`) | Build1 5-575 | 58 | `RadiantTemp(126,360,N)`, `miCOMPRESSED` struct, `miUINT16` storage |
| MAT v7.3 (`MATLAB 7.3 MAT-file`, HDF5 behind a 512-byte userblock) | all of Build2, Build1 tabs | 57 | `/Layer/RadiantTemp`, HDF5 uint16 LE of shape (N, 360, 127) = MATLAB 127x360xN, deflate chunks of (1, 180, 127) |

- **MAT v5.** `scripts/ambench18_lib.py` walks the struct by field name. Real
  files also carry `Website` and `ContactEmail`, which are never read.
- **MAT v7.3.** `scripts/mat73.py` is adapted from the accepted
  `princeton_magnet_ferrite_single_cycle_vi_f64` reader and adds a uint16
  frame assembler.
- **Frame layout.** In both formats, frame k is the contiguous block of R·360
  values starting at value k·R·360, with the row index fastest (MATLAB
  column-major). It is written unchanged as little-endian uint16.
- **Index shape.** Each index row records `sample_shape = [360, R]` with axes
  `[camera_column, camera_row]` (last axis fastest), plus `mat_format`, build,
  layer, region, frame index and NIST's `RawFrameNumber`.

The 126 versus 127 row height is the published array height of the two file
formats. The camera, unit, calibration convention and process are identical.

## Value distribution (read this before judging "fill")

Active frames are still **about 97% zeros**. Only the melt pool, spatter or
plume, and the cooling scan tracks are above the calibrated range. The full
build (1,380 frames) measured a 0.9657 zero fraction, nonzero values from 545
to 1,194, and 650 distinct values. These figures are re-derived independently
by verify.sh. The single-value fill warning (≥ 80%) was expected, but the
realized `gate.py` run printed PASS with no warnings.

The zeros are NIST's documented "not measurable" value and are kept as
published. Remapping them would be a synthetic numericization. The precedent
is `nist_ammt_overhang_x16_meltpool_camera_u8`, whose dark pixels are also
stored as zero. Each index row records `nonzero_count` and `zero_fraction`.

An early Strict v2 probe on 24 frames (Build1 layer 5 and Build2 layer 425)
gave **STRONG**:
- nearest family fdist 0.56 (`zeroswarm_modbus_input_register_u16`);
- `vacv_core_segmentation_volume_u16` at 0.66, no clone;
- best depth-3 ratio about 44x, top operation `zl.sparse_num`, production
  gap +3.6%.

## Novelty

- **Local corpus.** There is no 16-bit process-thermography family. The
  nearest local families are:
  - `nist_ammt_overhang_x16_meltpool_camera_u8`: visible-light coaxial
    melt-pool camera, 8-bit.
  - `zenodo_flir_vue_iceberg_thermal_u16`: microbolometer scene temperature,
    dense and near ambient.
  - `nist_ambench2022_ti64_photron_keyhole_xray_frames_u16`: X-ray
    transmission camera DN, dense.
- **Registry and ledger.** `mds11dn8h01j` does not appear in `datasets/`, the
  registry or the ledger, apart from this candidate.

## Scripts

- `discover.sh`: documents how `members.tsv` was produced, using Range probes
  and central-directory tails. It is not part of the acceptance path.
  `OFFLINE=1` re-parses fetched tails.
- `download.sh`: fetches the RMM record and runs the license and pin checks,
  fetches `MATLAB functions.zip` (sha256 pinned) and runs the semantics check,
  then makes 115 Range requests (548,535,890 bytes), each guarded by
  `--max-filesize`. It validates every record by CRC32 and MAT header; bad
  records become `.bad` and a re-run refetches them.
- `build.sh`: runs `scripts/selftest.py`, then decodes, selects, and writes the
  samples, `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`
  (per-layer frame counts, active counts, picks, formats). In Build2 layer 605
  (906 frames) the small `RawFrameNumber` vector uses HDF5 compact layout,
  where every other v7.3 file uses chunked. The build reader handles
  chunked, compact and, defensively, contiguous layouts, and the self-test
  covers all three. `RadiantTemp` is always deflate-chunked. verify_lib.py
  does not read `RawFrameNumber`.
- `verify.sh`: re-derives every frame with `scripts/verify_lib.py`. That code
  has its own zip-record inflate, MAT v5 walker, HDF5 superblock, group and
  chunk-tree walker, and active and pick rule, and shares no code with the
  build path. It compares bytes and index fields, and rejects:
  - constant frames or frames under 1% nonzero;
  - nonzero values outside 200..3000;
  - duplicate payloads, stray files, or manifest scope drift.

All scripts honour `DATA_DIR` and log to `$DATA_DIR/logs/<id>/`. They use only
the pure Python standard library.
