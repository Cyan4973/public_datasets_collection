# Snapshot Serengeti camera-trap image capture times (S1-S11), uint32

Staging recipe `lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32`.

## What is collected

Snapshot Serengeti is a grid of about 225 passive-infrared camera traps in
Serengeti National Park, Tanzania, run by the University of Minnesota Lion
Center (seasons 1-11, 2010-2016, about 7.1 M images). LILA BC hosts it under
CDLA-Permissive-1.0. Every image in the COCO Camera Traps metadata has a
`datetime` field. This is the camera's own EXIF time, `YYYY-MM-DD HH:MM:SS`,
on its naive local clock with no timezone.

The recipe emits **one primary series**, `capture_time_s_u32`, as follows:

- **Value:** `calendar.timegm` of the naive datetime, giving whole seconds since
  1970-01-01 on the camera clock (not UTC), stored as little-endian uint32.
- **Sample:** one camera site x season deployment. That is every image of grid
  cell `<site>` in season `S<n>`, across all of its rolls (SD-card retrievals).
- **Order:** camera counter order, meaning roll number, then the `PICT`/`IMAG`
  frame counter, compared as integers. Images are never sorted by time. Clock
  resets, wrong dates and negative steps stay where the camera recorded them.
- **Not emitted:** labels, `seq_id`, width/height, calendar fields or locations.
  The site code is used only in the sample name `S<nn>_<site>.bin`.

Structure of the signal: each trigger fires a burst of frames, usually 3,
stamped with the same second. The rest is a mix of trigger gaps from minutes
to hours, plus rare clock glitches. Over the full build (7,178,436 values,
7,176,536 within-sample steps) the consecutive steps were:

| step | share |
| --- | --- |
| 0 s | 62.97 % |
| 1-59 s | 0.19 % |
| 60-3,599 s | 32.99 % |
| 3,600 s or more | 3.85 % |
| negative | 170 steps |

## Source and license

- Page: https://lila.science/datasets/snapshot-serengeti. It states: "This data
  set is released under the Community Data License Agreement (permissive
  variant)", linking https://cdla.io/permissive-1-0/. `download.sh` re-checks
  this text on every run.
- Citation: Swanson et al. (2015), Scientific Data 2:150026,
  doi:10.1038/sdata.2015.26.
- Resource: `SnapshotSerengeti_S1-11_v2_1.json.zip` on the LILA GCS bucket
  (Azure mirror as fallback).
  - Size and checksums: 188,504,736 bytes, MD5
    `bbf087be2ebfe83916a741ed33b53aa6`, sha256
    `08cdc48f487fdf9c836a1400e38aa5a2c8a86c37643deb802b2de6f05dd68d61`
    (both pinned and checked by `download.sh`), GCS generation 1688053220783444.
  - Contents: one zip64 member, `SnapshotSerengeti_S1-11_v2.1.json`, of
    5,553,481,285 bytes with CRC 0x22d61cad. It is pretty-printed with indent
    1 and CRLF line endings, in the order `info`, `categories`, `images`,
    `annotations`.
  - What is fetched: only this metadata zip and the page, never any images.
- Seasons S8, S9 and S10 have their *image* archives split into
  `_part1`/`_part2` zips. That split affects image hosting only. The combined
  metadata lists each season once, and file names carry no part marker; any
  file name that does not match the pattern stops the build.
- File-name layouts found in the full file: S1-S10 use `S<n>/<site>/<site>_R<roll>/S<n>_<site>_R<roll>_<PICT|IMAG><counter>.JPG`.
  S11 (all 499,401 names) uses the same layout with a `SER_` prefix in both
  the season directory and the base name (`SER_S11/B03/B03_R1/SER_S11_B03_R1_IMAG0001.JPG`).
  Both parsers accept the prefix only when the directory and the base name agree.
- One name is a filesystem copy: `SER_S11/G06/G06_R2/SER_S11_G06_R2_IMAG0575 (2).JPG`.
  It has the same datetime as its base frame `IMAG0575`, which is also listed.
  Copies (` (k)` suffix) are dropped and listed in `ingest_stats.json`, and a
  copy whose base frame is missing is fatal. This is the only non-datetime
  image drop.
- LILA removed the images labelled "human" for privacy. Some frame counters
  are therefore missing. The gap is kept, and nothing is filled.

## Pipeline

1. `download.sh` fetches the page and checks the license. It then fetches the
   zip with a resumable curl (`-C -`, stall limits, no `--max-time`) and checks
   the size, MD5 and sha256. Finally it checks
   the member list, sizes and CRC by reading the whole member, and the v2.1 JSON
   head.
2. `build.sh` runs the synthetic self-test, then streams the `images` array
   with `json.JSONDecoder.raw_decode`. The 5.55 GB member is never loaded whole,
   and memory scales with the kept tuples only (about 7 M). It also:
   - parses season, site, roll and counter from `file_name` with a strict
     regex, requires `location == site`, and treats a duplicate key as fatal;
   - groups the images and orders each group;
   - writes `samples/<id>/capture_time_s_u32/S<nn>_<site>.bin`,
     `index/<id>/samples.jsonl` (min/max taken from the stored uint32 values),
     and `filtered/<id>/ingest_stats.json` (per-season image counts, drops by
     reason, delta classes, dropped groups, and a source-order check).
3. `verify.sh` re-derives every sample with independent code: a line-based
   parse of the indent-1 JSON, `str.split` for file names, and
   `datetime.strptime` with timedelta arithmetic. It compares the bytes, index
   rows, drop rate (at most 1 %), value-count thresholds, degeneracy and
   manifest totals.

## Missing values and edge cases

- Images whose `datetime` is missing, null, empty, non-string or unparseable
  are dropped and counted per reason. The build fails if more than 1 % of
  images are dropped. Nothing is imputed. The full build had 0 such drops.
- A value outside 0..2^32-1 is fatal.
- A site x season with fewer than 2 distinct kept values (a constant sample)
  is dropped and listed in `ingest_stats.json`. One was dropped in the full
  build: `S09_J10`, 3 images with one timestamp (a single burst).
- Tiny site-seasons are kept as they are. In the full build 451 of 1,900
  samples have fewer than 1,000 values and 53 have fewer than 100 (minimum 4).
  The median is 2,731 and the maximum 23,757. The build stops if the median
  falls below 1,000, rather than regrouping.
- Order: the published JSON order equals camera counter order in every site
  except one, `S11_G01`, where `IMAG0177` is listed before `IMAG0175` in roll 1.
  The samples use counter order.
- Clock errors are kept. The overall value range runs from 1,262,718,174
  (2010-01-05, in `S01_K11`, before S1 began in mid-2010) to 1,526,851,755
  (2018-05-20, in `S07_R07`, after the survey ended). Both are camera date
  errors, left exactly as published.

## Realized scope

- 1,900 samples (site x season), 7,178,436 uint32 values, 28,713,744 bytes.
- Images in the JSON: 7,178,440. Dropped: 0 for datetime, 1 filesystem
  copy, and 3 in the constant group `S09_J10`.
- Images per season (equal to the season split of the combined file; S1
  matches the per-season `SnapshotSerengetiS01.json` count of 411,414):

| season | images | samples |
| --- | --- | --- |
| S1 | 411,414 | 168 |
| S2 | 573,200 | 174 |
| S3 | 392,507 | 160 |
| S4 | 531,554 | 181 |
| S5 | 827,224 | 178 |
| S6 | 462,846 | 191 |
| S7 | 832,153 | 169 |
| S8 | 980,256 | 203 |
| S9 | 982,404 | 184 |
| S10 | 685,481 | 167 |
| S11 | 499,401 (499,400 kept) | 125 |

- Counter prefixes kept: `IMAG` 6,459,977 and `PICT` 718,462. No roll mixes
  both prefixes.
- Values per sample: median 2,731, minimum 4, maximum 23,757.
- The `corrupt` flag is never true.

## Breadth (Strict v2)

`zlsim.py gate` on the full build gave verdict OK, with no redundant series
and no sibling clones. Own ratio 4.25, top op `zl.delta_int`, production gap
-4.47 %. The nearest neighbours were:

| neighbour | fdist | d_bf | clone |
| --- | --- | --- | --- |
| local `hf_musicnet_note_onset_sample_index_u32` | 0.330 | 0.51 | no |
| `tr_train:metadata_epoch_u32` | 0.357 | 2.96 | no |
| local `nvd_cves_recent:nvd_published_at` | 0.464 | 1.06 | no |

The redundancy thresholds are fdist 0.15 and d_bf 0.05.
`imos_atf_pinger_tag_detection_timestamp_s_u32` and
`routeviews_linx_rib_route_originated_time_u32` are not among the 10 nearest
neighbours.

## Questionable points

- Camera-clock time is local and naive. It is converted as if it were UTC,
  which is a fixed-offset label and loses nothing.
- Site x season is the deployment unit. Single rolls would often fall below
  1,000 images, but rolls are SD-card retrieval boundaries, not independent
  records.
- Two frame-counter prefixes appear, `PICT` and `IMAG`; S2 onward has both,
  from camera replacements. On the S1-S3 probe their delta statistics were the
  same: about 63-65 % zero steps and about 31-32 % 1-60 min gaps. They are kept
  together as one camera-trap generation process.
- 451 samples are below 1,000 values: short deployments or failed cameras.
  They are kept at the natural boundary and not merged.
- The S11 `SER_` naming and the single ` (k)` copy were found in the full
  build, not in the probe. Both are handled explicitly and covered by the
  self-test.
