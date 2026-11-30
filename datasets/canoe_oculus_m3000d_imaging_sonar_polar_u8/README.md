# CANOE Oculus M3000d imaging-sonar polar frames (uint8)

Native 8-bit echo-intensity frames from the **Oculus M3000d** multibeam
forward-looking imaging sonar (1.2 MHz, 130° fan, 512 beams, 378 range bins,
30 m, about 14 Hz) mounted on the UTIAS **CANOE** survey canoe. The data was
collected on a lake and a reservoir in Ontario in August 2025 and published on
the AWS Open Data Registry (`s3://canoe-data`).

- **Samples:** 567 frames, one per sample, each 378 × 512 = 193,536 uint8
  values (109,734,912 bytes in total).
- **Scope:** all 8 sequences in the bucket as of 2026-11-29. Seven
  sequences give 80 frames each. `canoe-2025-08-21-19-16` gives 7, because its
  sonar folder spans only 72 s.
- **Download:** 567 PNGs, 55,350,785 bytes, plus the 290-byte licence file.
- **Licence:** CC BY 4.0. pycanoe `DATA_LICENSE.md` says: "The CANOE dataset
  is licensed under a Creative Commons Attribution 4.0 International Public
  License (“CC BY 4.0”)." `download.sh` re-checks that sentence on every run.

## Source layout

Each sequence `canoe-YYYY-MM-DD-HH-MM/` holds `sonar/<timestamp_us>.png`.
Each PNG is 512 × 380, 8-bit, grayscale (colour type 0). The layout comes from
pycanoe `DATA_REFERENCE.md` and `pycanoe/utils/utils.py:load_sonar`:

- **Columns** are the 512 beams.
- **Rows 0-1** hold the bearing of each beam as a signed 16-bit value split
  over the two rows. Row 0 is the low byte and row 1 the high byte (numpy
  `raw[:2,:].T.view(int16)`). The unit is 0.01°.
  - Every probed frame of every sequence has the same table: -6500 … +6500
    (±65°), with non-uniform spacing of 20 to 48 units.
  - Its SHA-256 is pinned. Build and verify fail if any frame differs, which
    would mean a change of mode or configuration.
  - These rows are **not** emitted. A per-frame auxiliary series would be 567
    identical copies of this table.
- **Rows 2-379** are the 378 range bins. Row 2 is the nearest bin and row 379
  the farthest (about 30 m). These rows are the primary payload and are
  emitted unchanged.

## Selection

The bucket holds about 85k to 193k sonar frames per long sequence. Frames
taken about 70 ms apart are near-duplicates, so the recipe pins a sparse,
evenly spaced subset. `scripts/discover.py` documents the method; it was run
once and its output is pinned in `scripts/pins.tsv` (key, size, MD5 ETag).

1. Find the first and last sonar timestamp of each sequence with S3
   `start-after` probes.
2. Set n = min(80, floor(span / 10 s)) and place n targets at the centres of
   n equal time bins.
3. Resolve each target to the first key after it.

The resulting spacing between kept frames:

| sequence | site | span | frames | spacing |
|---|---|---|---|---|
| canoe-2025-08-20-16-07 | lake | 6,246 s | 80 | 78 s |
| canoe-2025-08-20-18-07 | lake | 14,151 s | 80 | 177 s |
| canoe-2025-08-21-11-31 | lake | 6,338 s | 80 | 79 s |
| canoe-2025-08-21-14-08 | lake | 11,834 s | 80 | 148 s |
| canoe-2025-08-21-19-16 | ? (short) | 72 s | 7 | 10.3 s |
| canoe-2025-08-28-14-13 | reservoir | 1,311 s | 80 | 16.4 s |
| canoe-2025-08-28-14-50 | reservoir | 1,136 s | 80 | 14.2 s |
| canoe-2025-08-28-16-15 | reservoir | 1,364 s | 80 | 17.0 s |

The site of each sequence is inferred from the dates (the reference describes
lake routes over two days and a reservoir route repeated three times). It is
not stated per sequence.

## Value distribution and gain notes

The codes follow the sonar's nonlinear ladder: 0, then 47, 59, 67, 73, 78, 83,
87, 91, 94, … with steps that shrink until every integer from about 157 to 254
is used. That is 143 distinct codes. 255 never occurs; 254 is saturation. All
32 probe frames (4 per sequence) use the same ladder, so the code mapping is
the same in every sequence.

The full build uses the same 143-code ladder (`codes_present` in the ingest
stats). Every frame has 141-143 distinct codes, and no frame was skipped as
degenerate. The intensity mix differs by site and is kept rather than
normalised. Values below are min / median / max over the samples of the full
567-frame build:

| site | frames | zero share | 254 share | mean code | modal code |
|---|---|---|---|---|---|
| lake (08-20, 08-21 morning/afternoon) | 320 | 2.4 / 10.6 / 17.7 % | 0.32 / 0.39 / 12.0 % | 50 / 60 / 125 | 47 (245), 59 (73), 254 (2) |
| reservoir (08-28) | 240 | 5.4 / 7.8 / 10.5 % | 0.52 / 2.0 / 10.2 % | 71 / 88 / 103 | 47 (all) |
| short run 08-21-19-16 | 7 | 5.9 / 7.0 / 9.8 % | 6.7 / 7.6 / 10.2 % | 98 / 104 / 108 | 47 (all) |

Most lake frames are open water with a weak far field, so they have a low
mean and little saturation. A few lake frames, probably near shore or a dock,
saturate up to 12 % with means up to 125. Reservoir and short-run frames show
strong close-range returns from the bottom and structures. Zeros are
below-floor codes, more frequent at far range; they are data, not fill. Gain
or operating differences between sites therefore show up as a shift in the
distribution, not as a different code ladder.

The build writes per-sample `zero_fraction`, `saturated_fraction` (254 and
255), `mean`, `distinct_values` and modal statistics into the index, and
per-sequence summaries into
`filtered/canoe_oculus_m3000d_imaging_sonar_polar_u8/ingest_stats.json`.

## Scripts

- **`download.sh`** fetches the licence text and the 567 pinned keys with curl
  (`--retry 8 --retry-all-errors --speed-limit 1024 --speed-time 60`).
  - It checks each file's size, MD5, PNG signature and IHDR (512, 380, depth 8,
    colour 0, no interlace). Bad files are deleted and the run fails; a re-run
    resumes from the files already fetched.
- **`build.sh`** runs the synthetic self-test, then
  `scripts/canoe_build.py build`. This build step:
  - decodes every PNG strictly (CRCs checked, filters 0-4 undone);
  - checks the bearing table against the pin;
  - writes rows 2-379 to
    `samples/<id>/oculus_m3000d_polar_frame_u8/<sequence>_<timestamp_us>.u8`;
  - writes `index/<id>/samples.jsonl` and the ingest stats.
  - Frames with fewer than 16 distinct codes or a modal code above 90 % are
    skipped and listed; more than 5 % skipped, or any duplicate payload, is
    fatal.
- **`verify.sh`** runs the self-test and then
  `scripts/canoe_verify.py`, a separate PNG reader with a flat-buffer
  unfilter. It:
  - re-derives every sample and byte-compares it;
  - recomputes all index fields;
  - checks the sample directory, that all 8 sequences are present, and the
    manifest counts.
- **`scripts/selftest.py`** round-trips 213 synthetic PNGs through both
  decoders and checks 14 malformed-input rejections. The PNGs use filter types
  0-4, both fixed and mixed per row, split IDAT and ancillary chunks, and
  include full 512 × 380 frames with a synthetic bearing table. The CANOE
  files themselves use only filter type 1 (Sub).

## Novelty

This is the first imaging-sonar family in the corpus. The nearest existing
material is sidescan sonar (u16) and water-column backscatter. The candidate
card reports zlsim feature distances of 0.078-0.102 on 3 probe frames.

The card also notes that a sidescan source probed earlier at distances of
0.030-0.035 and was dropped. The Boreas datasets come from the same lab, but they are a different
archive and a different sensor physics.
