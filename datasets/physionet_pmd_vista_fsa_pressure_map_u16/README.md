# PhysioNet PmatData Experiment I: in-bed pressure-mat frame sequences (uint16)

Raw interface-pressure frames from a **Vista Medical FSA SoftFlex 2048**
force-sensing-array bed mat. The mat has 2048 sensors laid out as 64 rows
along the bed by 32 columns across it, and records 1 frame per second. The
frames were taken under 13 adults, each lying still in 17 postures or states.
Source: PhysioNet *A Pressure Map Dataset for In-bed Posture Classification*
(pmd) 1.0.0, DOI 10.13026/C2W09K. Pouyan et al., IEEE BHI 2017, DOI
10.1109/BHI.2017.7897206.

## License

The project page https://physionet.org/content/pmd/1.0.0/ is an Open Access
dataset. Under Access it says: *"Access Policy: Anyone can access the files, as
long as they conform to the terms of the specified license. License: Open Data
Commons Attribution License v1.0"* (ODC-By-1.0). The release ships no
LICENSE file, so the project page is the evidence. Attribution is required:
cite the dataset, the BHI 2017 paper and PhysioNet.

## Scope

| | value |
|---|---|
| download | `SHA256SUMS.txt` (71,309 B) plus 221 posture files, 103,920,840 B |
| population | Experiment I, all of it: S1–S13 × postures 1–17 = 221 files |
| samples | 221, one per posture file |
| frames per sample | 62–211 (20,024 frames in total, median sample 78 frames = 159,744 values) |
| realized output | 41,009,152 uint16 values, 82,018,304 B; aggregate SHA-256 `ebda2f00…1c214` |

**Excluded on purpose: Experiment II.** It uses a different instrument
(BodiTrak BT3510, 27 × 64 sensors, range [0–500]). Each of its files is one
*average* of about 20 frames, not raw frames, and it was recorded on sponge and
air mattresses. Its geometry, scale and generation process all differ, so
mixing it in would bundle two regimes into one family. `experiment-info.docx`
(posture diagrams) and `subject-info-i.csv` (demographics) are not downloaded.

## Format and conversion

Each `experiment-i/S<s>/<p>.txt` file is tab-delimited text with CRLF line
endings and a trailing tab on every line. One line is one 1 Hz frame of 2048
unsigned decimal integers. For each file the recipe:

1. checks size and SHA-256 against `scripts/pmd_files.tsv`, which must also
   match the release `SHA256SUMS.txt`;
2. strips a trailing CR and trailing tabs/spaces from each line, then requires
   exactly 2048 tokens made only of digits, each value ≤ 65535. Signs, decimal
   points, empty tokens or interior empty lines are fatal;
3. writes all values in (frame, token) order as little-endian `uint16` to
   `samples/<id>/fsa_softflex2048_pressure_frames_u16/S<ss>_posture<pp>.bin`.

Token `j` of a line is mat row `j // 32`, column `j % 32`. Under this 64 × 32
reshape the body outline is spatially coherent, and adjacent-token differences
across row boundaries are near zero because the mat edges are unloaded. The
sample shape is `frames × 64 × 32`. No scaling, masking, clipping, resampling
or frame removal is applied.

## Value distribution and why it is kept as is

Spot-checked on 5 files during authoring. The realized build over all 221 files
gives 31.7% zeros (21.1–43.0% per file), 3.52% of readings above 255,
228,469 readings above 1000 (0.56%), a maximum of 4095, and 376–1,864 distinct values
per file. No file has consecutive duplicate frames.

- **Zeros, 21–43% of readings per file.** An unloaded sensor reads exactly 0: the mat
  area outside the body outline, plus frame 0, which is nearly empty. This is
  the instrument's native reading, not a fill value, so it is kept and not
  masked.
- **About 96.5% of readings are ≤ 255.** About 3.5% go above 255, and the
  observed maximum is 4095. The values are 12-bit readings, so `uint16` is the
  minimum native width. PhysioNet documents a nominal [0–1000] range.
- **Values above 1000 (about 0.5%) are mostly not pressure saturation.** In
  every spot-checked file, **frame index 1** is a device artefact frame:
  roughly 600–900 of its 2048 readings are exact multiples of 256 (256, 512,
  …, 3840). It looks like a nibble- or byte-misaligned readout. The recipe
  keeps this frame verbatim, because it is part of the published raw record
  and removing it would be a local edit. Build and verify count such frames
  (a frame with at least 100 non-zero multiples of 256) and report them per
  file in `filtered/<id>/ingest_stats.json`. More than 10% of frames in one
  file, or more than 5% overall, is fatal. **Realized build:** all 221 files
  have a scrambled frame at index 1; 5 files have one or two more (216 files
  `[1]`, 3 files `[1, 2]`, 1 file `[1, 2, 3]`, 1 file `[1, 10]`), so 227 of
  20,024 frames (1.13%) are scrambled. A few single sensors also read a
  steady 1,150–2,000 throughout a recording (e.g. S1/1 row 56, column 10).
  They are kept as published.

## Validation

`build.sh` and `verify.sh` both run a synthetic selftest of two independent
decoders. Build uses `bytes.split`/`int`/`array('H')`. Verify uses a regex
tokenizer and `struct.pack('<2048H')`. The selftest has 4 positive variants
(LF or CRLF line endings, trailing whitespace, missing final newline), 9
negative malformed-token cases and 3 degeneracy cases. The two decoders also
agreed byte-for-byte on the 5 real spot-check files, and a 221-file synthetic
end-to-end run passed build, verify and a tamper test.

`verify.sh` re-decodes every download and byte-compares each sample. It also
re-checks every index field (shape, per-sample SHA-256, stored min/max, zero
fraction, source SHA-256), the stats summary, the aggregate hash, the floors
and the manifest totals.

Degeneracy rules, fatal per file:

- fewer than 20 or more than 400 frames;
- a constant sample, or fewer than 50 distinct values;
- a zero fraction above 0.90;
- more than 10% of frames identical to their predecessor.

## Notes for review

- Frames inside one file are strongly correlated because the subject lies
  still in one posture. That is the nature of the material.
- Posture and subject vary, but the instrument, geometry, sampling and
  processing stay the same, so this is one family.
- Novelty: no tactile, pressure-mat or force-sensing-array family exists
  locally. The nearest families are `physionet_eit_thorax_images_f32` (EIT
  images, float32) and `tum_rgbd_depth_u16` (depth maps). Both are different
  modalities.
