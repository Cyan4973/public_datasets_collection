# darpa_ih_bbswir_ingaas_frames_u16

Raw broadband short-wave-infrared (BBSWIR) camera frames from the DARPA
Invisible Headlights off-road dataset (Kitware, AWS Open Data
`s3://ihdataset-01`), April 2021 campaign (`IHTest_202104_DistStA`). Each
sample is one 1024x1280 uint16 frame of stored digital counts: the
mid-sequence band of one collect, one collect per distinct Path/Step scene.

- Source: <https://registry.opendata.aws/darpa-invisible-headlights/>,
  documentation <https://www.kitware.com/darpa-headlights-dataset/>
- License: CC BY 4.0 plus Distribution Statement A (approved for public
  release, unlimited). The license text comes from the AWS registry YAML
  `datasets/darpa-invisible-headlights.yaml` and is repeated on the Kitware
  page. Cite: Yellin et al., *Concurrent Band Selection and Traversability
  Estimation From Long-Wave Hyperspectral Imagery in Off-Road Settings*,
  WACV 2024.
- Expected download: 169 x 2,621,440 B frame byte ranges plus 169 small
  `.hdr` files, about 443.1 MB.
- Output: series `bbswir_dn_u16`, 169 x 2,621,440 B, about 443 MB (the
  manifest is updated to the realized count if build skips any frame).

## Source format

Each collect is an ENVI Standard pair: a `.hdr` text header and a `.raw` flat
binary. All 388 BBSWIR headers in the campaign declare `samples = 1280`,
`lines = 1024`, `data type = 12` (uint16), `interleave = BSQ`,
`byte order = 0` (little-endian), `header offset = 0`, and a band count of
180 to 4979. The object size always equals bands x 2,621,440. In BSQ, band `k`
is one contiguous camera frame, so a single HTTP byte range
`[k*2621440, (k+1)*2621440)` returns exactly one frame with no decoding. The
`.raw` objects are 0.47 to 13 GB, so range reads are what keep the download at
about 1:1.

## Selection (scripts/discover.py, pinned in scripts/selection.tsv)

1. List the campaign prefix. It holds 45,941 keys, of which 388 are BBSWIR
   `.raw`/`.hdr` pairs in 29 Path folders, covering 369 distinct Path/Step
   scenes.
2. Validate every header, and check that object size = bands x frame size.
3. Survey the mid frame `k = bands//2` of every file using 4x4 sampled rows
   (about 40 KB per file). The survey found several distinct regimes in the
   same sensor's files:
   - **Native dense 12-bit**: every code in the range is used, clipping at
     4095. **This is the regime collected.**
   - **Digital gain**: code gaps of about 2 (x2.07; e.g. Paths 5 and 9),
     3 to 4 (x3.4; Paths 28 and 29), or 25 to 30 (Paths 6, 11, 26, 27, 31,
     32, 36). Occupancy in these files is 0.03 to 0.5. They are a different
     quantization regime and are excluded rather than mixed in.
   - **Saturated**: more than 1% of pixels at 4095, up to fully white (60
     files, mostly in Paths 10, 11 and 31).
   - **Dark/flat** (Path26 Steps 11 and 12).
4. For each (Path, Step), keep the lowest passing Collect. Repeat collects of
   the same scene are excluded. This gives **169 scenes across 20 Path
   folders**; the per-path counts are in `ingest_stats.json`.

`build.sh` re-applies stricter full-frame tests (`ih_lib.degenerate_reason`):
- more than 2% of pixels at 4095
- more than 1% zeros
- a mode above 20%
- p99-p1 below 20 DN
- dense occupancy below 0.90, where dense occupancy = distinct codes /
  (p95-p5+1)

Failing frames are skipped and listed. On full frames, dense occupancy is 1.0
for native collects and about 0.48 for x2 gain, so the threshold separates
the regimes cleanly.

## Conversion

The frame bytes are written unchanged. They are already little-endian uint16
in row-major (y, x) order: 1,310,720 values per sample, with shape
[1024, 1280]. No dark subtraction, calibration, non-uniformity correction,
flipping or bit shift is applied.

## Honest caveats

- **Camera undocumented.** The headers say `sensor type = Unknown` and
  `wavelength units = Unknown`. The Kitware page calls the sensor only
  "Broadband short-wave infrared". The "InGaAs" in the id reflects the usual
  BBSWIR detector technology and is **not confirmed** by the source.
- **Bit depth inferred.** The 12-bit depth comes from the data: every
  saturated collect clips at exactly 4095, and on probed frames the bitwise OR of all values
  is 0x0FFF.
- **Frame range is wider than the card claimed.** The card quoted a range of
  about 192 to 1641 DN from one frame. Realized over the full 169 frames
  (build 2026-11-30): per-frame p1 176 to 1087, p99 230 to 3547, median of
  medians 717, distinct codes per frame 144 to 3805. 67 frames contain a few
  pixels at 4095 (at most 0.05% of a frame) and 15 contain isolated 0-valued
  pixels (dead/hot detector pixels, mostly Paths 10 and 31); these are kept
  as genuine readings. The lowest-contrast frames (Path35 Steps 10/13,
  Path31 Steps 23/24; p99-p1 of 51 to 120 DN) are real low-light scenes.
  Per-frame values are in the index and in `ingest_stats.json`.
- **Unreliable description field.** The free-text `description` field in 107
  of the 388 headers names a different collect (an upstream copy). It is
  recorded in the index as `hdr_description` but not enforced. File identity
  is enforced by the pinned key, the S3 ETag and the Content-Range total size.
- **Some low-contrast frames.** A few dusk or low-light scenes (e.g. Path31
  Steps 23 and 24, Path35 Steps 10 and 13) have only 75 to 180 distinct codes
  in the sample. They are genuine native-regime frames and are kept.
- **Possible zlsim redundancy.** Natural-scene u16 camera frames may be
  compression-close to existing camera families (TUM VI, P4M NIR, FLIR Vue,
  NIRCam). `zlsim` decides.

## Scripts

- `download.sh`: liveness check, then for each pinned row fetches the `.hdr`
  and the one-frame byte range. It saves the response headers and validates
  status, ETag, Content-Range, header fields, payload at or below 4095, and
  non-constant payload. Invalid files are renamed `*.bad`, and a re-run
  refetches them.
- `build.sh`: local only. Applies the header and regime checks, writes the
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation with its own TSV/ENVI parsers and a
  histogram. Checks bytes, sha256, index fields, skip reasons, directory
  contents, the 1 GB cap and the manifest scope.
- `scripts/ih_lib.py`: shared helpers for download and build.
  `scripts/discover.py` documents the selection and is not run by the
  pipeline.
