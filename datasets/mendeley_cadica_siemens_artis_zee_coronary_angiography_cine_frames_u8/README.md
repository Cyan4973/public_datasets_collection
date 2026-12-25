# CADICA invasive coronary angiography cine frames (Siemens Artis Zee), UInt8

X-ray invasive coronary angiography (ICA) videos from the CADICA dataset
(Jiménez-Partinen et al., *Expert Systems* 41(12):e13708, 2024; Mendeley Data
`p9bpx9ctcv` v5, doi:10.17632/p9bpx9ctcv.5, **CC BY 4.0**). The videos are from
42 patients at Hospital Universitario Virgen de la Victoria, Málaga, recorded on
a Siemens Artis Zee at 10 fps, 4-8 s and 1-151 frames per run. The authors
exported each DICOM run to one lossless 8-bit grayscale 512x512 PNG per frame.

One sample = one whole video: every frame in ascending integer frame number,
each frame 512 rows x 512 uint8 values, top row first (`sample_shape
[frames, 512, 512]`). The recipe keeps only CADICA's native-window export
block (patients 16-24 and 34-42; see "Export regime" below) and takes 48
videos evenly spaced over its 333 videos from both `selectedVideos` and
`nonselectedVideos`, sorted by (patient, video).

Realized output: 48 samples, 2,365 frames, 18 patients (28 selected + 20
non-selected videos), 619,970,560 bytes; 9 to 101 frames per sample.

## Export regime

The authors' DICOM-to-PNG export is not uniform. I surveyed the first,
middle and last frame of all 668 videos, and the grey mapping turned out to
change by patient block:

| patients | videos | grey mapping | per-frame codes |
|---|---|---|---|
| p16-p24, p34-p42 | 333 (16,006 frames) | fixed native window | contiguous: at most 4 runs of missing codes inside [min, max], max code at most 238, code 255 never used |
| p1-p15 | 225 | per-frame stretch to the full 0-255 range | min 0, max 255, 17-127 gap runs (4 videos of p2/p8 are full-range without gaps) |
| p25-p33 | 110 | stretching LUT | 65-106 gap runs, often uses 255 |

Only the native-window block is collected, so all samples share one grey
mapping. Build and verify both check every frame of every selected video:
code 255 must be unused and there may be at most 8 gap runs (the worst
realized value is 6, in p19/v5, which also has a black collimator border of
about 12 % zeros). Across the 48 samples there are 125-232 distinct codes per
sample and 111 codes common to all of them.

## Known stray frame

`CADICA.zip` v5 contains `CADICA/selectedVideos/p32/v10/input/p30_v2_00021.png`.
It is a byte-identical copy (CRC32 `0xe53afa34`, 104,065 bytes) of p30/v2
frame 21, misplaced in p32/v10, which already has its own complete frames
1-50. Both readers skip exactly this member after checking its CRC32/size pin
and that its twin exists with the same CRC32/size. Any other misplaced frame is
fatal. It lies outside the used block anyway.

## Source and access

- `download.sh` fetches three things:
  - the dataset JSON record, used as licence and identity evidence;
  - the root file listing, which gives the publisher's sha256 of `CADICA.zip`;
  - the 3,072,373,423-byte bulk zip from
    `https://data.mendeley.com/public-api/zip/p9bpx9ctcv/download/5`.

  The bulk zip endpoint redirects (302) to a presigned S3 URL that is valid for
  300 s, so every resumed curl attempt re-resolves it. The per-file
  `public-files` endpoint returns a Cloudflare 403 challenge and is not used.
- The bulk zip holds one deflated member, `CADICA.zip` (3,076,112,179 bytes).
  `download.sh` inflates it once as a stream and checks its CRC32, its size and
  the API sha256 `ac945f94…bad97b`. Nothing is extracted to disk, so the
  download byte cap only counts the 3.07 GB zip.

## Build and verify

- `build.sh` (reader A) works as follows:
  - stdlib `zipfile` reads the outer zip, and `zipfile.ZipFile` reads the
    streamed member;
  - the inner central directory lists every
    `CADICA/<folder>/pX/vY/input/pX_vY_NNNNN.png`;
  - the build selects 48 videos and reads their PNG members in local-header
    order, so the stream only moves forward;
  - decoder A (`scripts/cadica_png.py`) decodes each PNG, with one worker
    process per video.

  The build fails if a video sits in both folders, if a frame number repeats,
  if a PNG member name is unexpected, or if any IHDR differs from 512x512 /
  bit depth 8 / colour type 0 / non-interlaced.
- `verify.sh` (reader B) works independently of the build:
  - it parses the outer zip by hand and inflates it raw in a single pass;
  - it walks the inner local headers one by one, checking each data
    descriptor's CRC32 and sizes, and checks the inner central directory
    against the local headers;
  - it re-derives the video list and the selection with separate code;
  - it decodes every frame with decoder B and byte-compares it against the
    sample;
  - it recomputes every index statistic, checks the sample directory against
    the index, and checks the manifest counts.
- `scripts/selftest.py` runs first in both build and verify. It covers both
  decoders on synthetic PNGs (filters 0-4, mixed filters, split IDAT, 512x512,
  12 malformed cases) and both readers on a synthetic Info-ZIP-style nested
  archive.
- `filtered/<id>/ingest_stats.json` and `video_listing.tsv` record the
  realized totals: videos per folder, frames per video, the native-window
  block size, and per-sample code usage (distinct values, zero fraction,
  worst per-frame gap runs, union and intersection of the used codes).

## Notes

- Values are the published PNG pixels, written unchanged. The DICOM window
  used for the native-window block is the publishers' own and unknown.
- Not emitted: `metadata.xlsx` (clinical data), lesion bounding boxes
  (`groundtruth/*.txt`, `*.mat`), keyframe lists, and `CADICAprojections.json`.
- Primary output: 48 videos, 619,970,560 bytes; the build fails above 1 GB.
