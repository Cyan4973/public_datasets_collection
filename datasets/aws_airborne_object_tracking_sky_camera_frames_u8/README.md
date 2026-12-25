# Amazon Prime Air AOT sky-camera frames (uint8)

72 full-resolution 8-bit grayscale frames from the forward-looking
detect-and-avoid camera used in the **Airborne Object Tracking (AOT)** dataset
by Amazon Prime Air. AOT is hosted as AWS Open Data in the public bucket
`s3://airborne-obj-detection-challenge-training` (us-east-1). Each sample is one
complete 2448x2048 frame, decoded from PNG and written as a raw uint8 raster,
row-major, top row first. Each sample is 5,013,504 bytes, and the total is
360,972,288 bytes.

## Licence

The licence evidence is the AWS Open Data registry entry
<https://registry.opendata.aws/airborne-object-tracking/>. Its source is
<https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/airborne-object-tracking.yaml>,
which names the exact bucket (`arn:aws:s3:::airborne-obj-detection-challenge-training`)
and states:

> License: Community Data License Agreement – Permissive, Version 1.0 https://cdla.dev/permissive-1-0/

CDLA-Permissive-1.0 grants a worldwide, non-exclusive, irrevocable right to use
and publish the data. When data is redistributed, the agreement text or a link
to it must accompany it. `download.sh` fetches the YAML on every run, and
`scripts/aot.py check-license` fails unless the licence line, the dataset name,
the bucket ARN and the "8-bit grayscale ... PNG" description are present.
`build.sh` and `verify.sh` repeat the check on the local copy. The AIcrowd
challenge pages linked from the registry may carry their own competition
terms. The registry licence is the grant that covers the bucket contents.

## Source layout and selection

The layout is `part{1,2,3}/Images/<32-hex sequence id>/<19-digit capture time in ns><sequence id>.png`.
A listing on 2026-12-25 found 4,154 sequence directories: 1,311 in part1, 1,312
in part2 and 1,531 in part3. Each directory holds about 1,197-1,199 frames
(about 120 s at 10 Hz). The registry marks the dataset "Not updated", and the
objects were last modified in 2021-04.

`discover.sh` documents how the selection was made. It is not run by
`download.sh`, and its result is committed as `selection.tsv`:

1. List the sequence prefixes of part1-3 (ListObjectsV2 with delimiter `/`,
   paged with continuation tokens) and sort them bytewise.
2. Take global indices `((2i+1)*4154)//144` for `i = 0..71`, the centre of
   each of 72 equal blocks. This gives 23 sequences from part1, 22 from part2
   and 27 from part3.
3. In each selected sequence, sort the `*.png` keys bytewise, which is capture
   order, and take the middle frame, index `n//2`.
4. Range-read the IHDR and require 2448x2048, bit depth 8, colour type 0, no
   interlace.

`selection.tsv` pins each key's size and S3 ETag. All 72 ETags are
single-part MD5 digests, so every downloaded file is checked by MD5. The
source total is 178,872,313 bytes, with files of 1.74-2.94 MB.

Taking one frame per flight sequence avoids near-duplicate consecutive 10 Hz
frames. 72 sequences spread across all three parts cover varied weather,
lighting and horizon geometry. Frames are not tiled or cropped (collect, don't
prepare).

## Decode

The decoder (`scripts/aot.py`) is pure standard library:

- It checks the signature and the CRC of every chunk, requires IHDR first, and
  requires the IDAT chunks to form one consecutive run, which it concatenates.
- It rejects PLTE/tRNS and unknown critical chunks, and requires IEND at the
  end of the file.
- IHDR must be exactly 2448x2048, depth 8, colour type 0, with compression,
  filter and interlace all 0. Any other PNG is fatal and is never converted.
- After zlib inflate, the stream must be exactly 2048*(2449) bytes.
- Scanline filters 0-4 are undone at 1 byte per pixel. The probed frames use
  filter 1 (Sub) on every row.

`scripts/selftest.py` runs first in `build.sh` and `verify.sh`. It round-trips
57 synthetic greyscale PNGs from an independent forward encoder through both
decoders. The PNGs cover filters 0-4, fixed per image and mixed per row, split
IDAT, ancillary chunks, and one full 2448x2048 frame. It also checks 18
rejections: wrong geometry, depth 16, colour type 2, interlace, bad CRC, bad
filter byte, IDAT gap, truncated zlib, and truncated file.

## Degeneracy policy (build and verify alike)

The following are fatal: a constant frame, fewer than 32 distinct values, a
modal value above 50 % of pixels, more than 50 % zeros (all-black), more than
50 % at 255 (saturated), and a duplicate pixel payload. 0 and 255 are kept as
data. Their fractions are reported per sample in the index
(`zero_fraction`, `saturated_fraction`, `modal_fraction`).

## Verification

`scripts/aot_verify.py` does not import `aot.py`. It works as follows:

- It re-checks every source PNG's size and MD5.
- It decodes each PNG with a separate chunk walker and a flat-buffer
  per-pixel unfilter, then byte-compares the result with the emitted sample.
- It recomputes every index field and statistic and applies the same
  degeneracy policy.
- It checks that the sample directory matches the index and that the manifest
  counts match the output.
- It checks an aggregate SHA-256 over `<sample name>\t<sample sha256>` lines
  against the value pinned after the first verified build (2026-12-25):
  `04b5cd66e871f8ea1fd16d18ba2ec19e2154d8e3c24b50c14bf4815535064213`.

## Probe notes (2026-12-25)

Two selected frames were decoded during authoring.

- part1 `01740837…`: mean 77.3, std 74.2, 6.5 % saturated (bright sky/sun).
- part3 `976e898e…`: mean 123.0, std 27.2.

Both decoders agreed byte for byte. The scout's Strict v2 probe on 3 other
frames returned OK. The nearest family was Remoscope `bia_sbiad4278` (u8) at
fdist 0.144 and d_bf 2.3 %, separated only by the production-gap criterion
(0.0 % vs -9.15 %).

## Build result and Strict v2 pre-check (2026-12-25)

All 72 frames built and verified. Across frames:

- means range from 44.6 to 123.0
- modal fraction ranges from 0.8 % to 12.4 %
- the fraction of pixels at 255 ranges from 0 to 7.8 % (sun or bright sky)
- the fraction of pixels at 0 is at most 0.02 %

Most frames use 251-256 distinct values.

A Strict v2 gate (`tools/autocollect/zlsim.py gate`) on the full build gave
verdict OK: own best_bf 1.907 (top op `zl.delta_int`), production gap
-0.32 %, mode_share 0.074. The nearest neighbours:

| neighbour | fdist | d_bf | c_top3 | gap |
|---|---|---|---|---|
| Remoscope `bia_sbiad4278` (local) | 0.106 | 0.080 | 0.082 | -9.15 % |
| EBSD Kikuchi patterns (local) | 0.181 | 0.039 | 0.041 | 0.0 % |
| EBSD Kikuchi patterns (TR OOD) | 0.182 | 0.017 | 0.020 | -0.67 % |
| FLIR ADK thermal AGC (local) | 0.183 | 0.044 | 0.044 | -5.05 % |

Remoscope is close on features but differs in best ratio (d_bf 8 %) and in
production gap. The EBSD sets compress almost identically but are
feature-distant (fdist 0.18 > 0.15).

## Scripts

- `discover.sh [WORK_DIR]` documents how `selection.tsv` was resolved
  (metadata listings plus 33-byte range reads).
- `download.sh` fetches the registry YAML and the 72 pinned PNGs into
  `$DATA_DIR/downloads/<id>/`, resumably (`curl -C -`, stall-based abort, no
  `--max-time`). It checks each file's size, MD5 and IHDR.
- `build.sh` runs only on local files. It writes
  `$DATA_DIR/samples/<id>/sky_camera_grey_level_u8/NN_<part>_<sequence>_<timestamp>.u8`
  and `$DATA_DIR/index/<id>/samples.jsonl`.
- `verify.sh` runs the independent re-derivation.

Logs are written to `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.
