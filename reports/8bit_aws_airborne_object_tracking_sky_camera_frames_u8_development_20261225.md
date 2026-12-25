# Amazon Prime Air AOT sky-camera frames uint8 development

## Outcome

Accepted `aws_airborne_object_tracking_sky_camera_frames_u8`. It holds 72 full-resolution native 8-bit grayscale frames from the forward-looking detect-and-avoid camera of the Amazon Prime Air Airborne Object Tracking (AOT) dataset. Each frame is the middle frame of one of 72 flight sequences, chosen at even spacing across all 4,154 sequence directories of part1-3.

This is the first AOT or Prime Air material in the local corpus. The modality, 8-bit grayscale camera imagery, is well populated, so the novelty is a new source and instrument, not a new modality. Strict v2 measured it as OK.

## Source and rights

- Source: public AWS Open Data bucket `s3://airborne-obj-detection-challenge-training` (us-east-1), anonymous HTTPS GET, not requester-pays. The bucket root holds only `part1/`, `part2/` and `part3/`.
- Layout: `part{1,2,3}/Images/<32-hex sequence>/<19-digit capture ns><sequence>.png`. There are 1,311 + 1,312 + 1,531 = 4,154 sequence directories, each with about 1,199 frames (120 s at 10 Hz). Objects were last modified in 2021-04, and the registry says "UpdateFrequency: Not updated".
- Downloaded: 72 PNG objects, 178,872,313 bytes in total (1,740,469 to 2,942,040 bytes each). Each is pinned by size and single-part MD5 ETag in `selection.tsv`.
- Licence: CDLA-Permissive-1.0. The AWS Open Data registry YAML (`awslabs/open-data-registry/datasets/airborne-object-tracking.yaml`) names `arn:aws:s3:::airborne-obj-detection-challenge-training` and states "License: Community Data License Agreement – Permissive, Version 1.0 https://cdla.dev/permissive-1-0/". `download.sh` re-fetches it on every run and checks it textually.

## Shape and conversion

- Natural record: one complete 2448x2048 frame. One frame per selected sequence avoids near-duplicate consecutive 10 Hz frames.
- Selection is deterministic: the bytewise-sorted sequence prefixes, global indices `((2i+1)*4154)//144` for i = 0..71, and within each sequence the bytewise-sorted PNG keys, taking index `n//2`. `discover.sh` documents it; the result is committed in `selection.tsv`.
- Decode is a strict pure-stdlib PNG reader:
  - signature and every chunk CRC checked; IHDR first and exactly 2448x2048, depth 8, colour type 0, non-interlaced; any other PNG is fatal;
  - one consecutive IDAT run, no PLTE or tRNS, IEND at end of file;
  - inflated stream exactly 2048x2449 bytes; filters 0-4 undone.
- The raster is written unchanged, row-major, top row first: one raw uint8 sample per frame. No crop, tile, rescale or channel change.
- Degenerate frames (constant, fewer than 32 distinct values, modal value above 50%, more than 50% zeros or 255s, duplicate payload) are fatal in both build and verify. None occur.

## Accepted output

- Primary series: `sky_camera_grey_level_u8` (native_numeric, uint8)
- Primary samples: 72 (23 from part1, 22 from part2, 27 from part3)
- Values per sample: 5,013,504 (shape [2048, 2448])
- Primary values and bytes: 360,972,288
- Per-frame mean 44.6-123.0, std 27.2-82.3
- Distinct values 236-256; modal fraction 0.85-12.4%
- Fraction at 255: 0-7.8%; fraction at 0: at most 0.019%
- Aggregate SHA-256 over `<name>\t<sha256>` lines: `04b5cd66e871f8ea1fd16d18ba2ec19e2154d8e3c24b50c14bf4815535064213`
- Strict v2: OK. best_bf 1.907, top op `zl.delta_int`, production gap -0.32%, mode share 0.074. Nearest is local `bia_sbiad4278` Remoscope at fdist 0.106, but d_bf is 8.0% and the gaps (-0.32% vs -9.15%) are incompatible, so it is not a clone. EBSD Kikuchi neighbours sit at fdist 0.18. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, with no warnings.
- `verify.sh`, re-run by the judge: PASS. The self-test of 57 synthetic PNGs and 18 rejections passed. The independent verifier re-decoded all 72 frames byte for byte and recomputed every index field. The aggregate SHA-256 matches the pin.
- External decoder: frames 00, 22, 45, 61 and 71 decoded with `ffmpeg -f rawvideo -pix_fmt gray` are byte-identical to the samples.
- Selection reproducibility: the builder's `discover.sh` output is byte-identical to the committed `selection.tsv` (4,154 prefixes: 1,311 / 1,312 / 1,531). A fresh live listing of part2 sequence `c060cf1c…` gave n = 1199, middle index 599, and the same key, size 2,840,398 and ETag as pinned.
- Bytes:
  - Index stats for all 72 frames are varied and non-degenerate.
  - ASCII thumbnails show genuine sky, sun, cloud, horizon and terrain scenes.
  - Horizontal lag MAD rises monotonically and the even/odd column ratio is 1.000, so there is no Bayer mosaic and no interleave.
  - The closest frame pair by thumbnail (captured 152 s apart) still differs by MAD 9.0, so there are no near-duplicates.
  - Rows 0 and 1 are identical in all 72 frames. ffmpeg reproduces this, so it is native camera or readout behaviour kept as stored.
- Rights:
  - The registry YAML the judge fetched is identical to the local copy and names the exact bucket ARN and the CDLA-P licence. CDLA-P is already accepted precedent (`lila_snapshot_serengeti_…`).
  - The AIcrowd starter-kit doc was unreachable (HTTP 503), but the registry entry is the grant that covers the bucket.
  - No credentials in any script. build.sh, verify.sh and the Python make no network calls.
- Novelty:
  - `novelty.py --terms` matched only this candidate; there is no AOT, Prime Air or bucket-host match anywhere else.
  - `novelty.py --url` crashes on an existing corpus URL (tool bug, ValueError 'Invalid IPv6 URL'), so the judge grepped the host by hand.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - Labelled `new_source`: there is a lot of 8-bit camera imagery at this width already.
