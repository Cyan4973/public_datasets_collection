# MRO Context Camera (CTX) raw EDR images, SQROOT-companded 8-bit DN (uint8)

Raw pushbroom images of Mars from the Context Camera on the Mars Reconnaissance Orbiter. They come from the
NASA PDS Imaging Node EDR archive `MRO-M-CTX-2-EDR-L0-V1.0`
(`https://planetarydata.jpl.nasa.gov/img/data/mro/ctx/`, 5,626 volumes `mrox_0001 .. mrox_5626`).

Each sample is the complete `IMAGE` object of one EDR file: `7168 x 5056` unsigned 8-bit DN, row-major as
stored. These are the pixels as the instrument downlinked them. The 5000-element CCD line is digitized to
12 bits on board, then mapped to 8 bits through the **SQROOT** companding table (CTX EDR SIS, appendix A:
roughly quadratic, DN 255 -> 4080 counts). The image is then compressed for downlink and decompressed on the
ground. With `SAMPLE_FIRST_PIXEL = 0`, each line holds 38 prefix and 18 suffix dark/masked reference pixels
around the 5000 imaging pixels. The SIS says `LINE_PREFIX_BYTES` and `LINE_SUFFIX_BYTES` are always 0 and
these columns are part of the image. They are kept.

## Selection (`discover.py` -> `sources.tsv`, transcript `discover.log`)

* 24 slots at volume `v = 1 + floor((2j+1) * 5626 / 48)`. If a volume has no candidate, the volumes up to
  `v+7` are tried. Slots 0 and 1 fell through to mrox_0119 and mrox_0353.
* Each volume's `index/index.tab` is parsed with the column `START_BYTE`/`BYTES` of its own
  `index/index.lbl`. The column order is LINE_SAMPLES (142) before LINES (147), which is the fix for the
  card's misreading.
* Index filter: `TARGET_NAME = MARS`, `LINE_SAMPLES = 5056`, `SPATIAL_SUMMING = 1`,
  `3072 <= LINES <= 7168`, `DATA_QUALITY_DESC = OK`, `INCIDENCE_ANGLE < 80` (daylit, which avoids dark
  terminator/polar-night scenes).
* Candidates are sorted by PRODUCT_ID and walked from a golden-ratio-rotated start. The first one whose
  attached label passes the checks below and whose HTTP size is `(^IMAGE-1+LINES)*RECORD_BYTES` is taken.
* Label checks (re-applied by download, build and verify): PDS3 FIXED_LENGTH, `RECORD_BYTES = 5056`,
  `LABEL_RECORDS = 1`, `^IMAGE = 2`, `FILE_RECORDS = LINES+1`, `INSTRUMENT_ID = CTX`, `TARGET_NAME = MARS`,
  data set id, `SAMPLE_BIT_MODE_ID = SQROOT` (the alternatives are LIN1-16 and LIN*CYC),
  `SAMPLING_FACTOR = 1`, `SAMPLE_FIRST_PIXEL = 0`, `DATA_QUALITY_DESC = OK`, IMAGE `LINE_SAMPLES = 5056`,
  `LINE_PREFIX_BYTES = 0`, `LINE_SUFFIX_BYTES = 0`, `UNSIGNED_INTEGER`, `SAMPLE_BITS = 8`.
* `INSTRUMENT_MODE_ID` (ITL or NIFL) is not pinned. Per the SIS it is only the commanding mechanism
  (Interactive Target List vs Non-Interactive File Load), not a readout mode. The selection holds 16 NIFL and
  8 ITL images.
* Realized: 24 images, all `LINES = 7168` (36,241,408 pixels each, 869,793,792 bytes in total). They span
  2007-05-22 to 2025-12-04 (orbits 3,832-90,731) and centre latitudes from -85.7 to +83.4. The scenes
  include south and north polar layered terrain and frost, mid-latitude plains, and equatorial dust and
  craters.
* `sources.tsv` pins the URL, exact size, LINES, start time, orbit, mode, centre lat/lon, incidence, label
  `CHECKSUM`, Last-Modified and the SHA-256 of the 5056-byte attached label. The label `IMAGE CHECKSUM` is
  the 32-bit sum of all image bytes (confirmed on probe files), so the label hash also pins the pixel
  content. `download_plan.tsv` records the full-file SHA-256.

## Conversion

Parse the attached PDS3 label, seek to `(^IMAGE - 1) * RECORD_BYTES = 5056`, and read
`LINES * LINE_SAMPLES` bytes. Check their byte sum against the label checksum, then write them unchanged to
`samples/<id>/ctx_edr_sqroot_dn_u8/<PRODUCT_ID>.u8` (shape `[7168, 5056]`). There is no decompanding, no
calibration and no tiling.

Exclusion rule (build and verify, identical): a file is dropped if one DN covers at least 80% of its pixels,
if it has fewer than 16 distinct DN, or if more than 2% of its lines are entirely zero (packet-loss fill).
Realized build (2026-12-24): all 24 pinned files were emitted and none was dropped. Per image there are
51-122 distinct DN, the largest single-DN share is 3.6-10.5%, and no line is entirely zero. Across all
images there are 190 DN levels.

Strict v2 pre-check (`tools/autocollect/strict_v2.py gate`, 2026-12-24) returned verdict OK, with no
redundant series and no fill or interleave warnings. The nearest family is the AMPds2 power factor at
fdist 0.254 (d_bf 0.29). The closest compression match is the MPEG-2 quantiser scale (d_bf 0.002), but its
fdist is 0.36, so it is not a clone. HiRISE lut8, Voyager ISS and Cassini ISS are not among the 10 nearest
neighbours (all have fdist above 0.43).

## Scripts

* `download.sh`: liveness range GET, AAREADME evidence (size and MD5 pinned, rejected if it gains
  copyright/license text), then a resumable curl of each EDR (`-C -`, stall-based abort, no max-time). Each
  file must pass the size, label SHA-256, keyword, layout and checksum checks (`scripts/check_payload.py`,
  shared helpers in `scripts/ctx.py`).
* `build.sh` -> `scripts/build.py`: local files only. Writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
* `verify.sh` -> `scripts/verify.py`: has its own regex label parser (it does not import `ctx.py`).
  Re-derives and byte-compares every sample, re-applies the exclusion rule, and checks index fields,
  duplicates, extra files, the manifest totals, the aggregate histogram and that at least 20 samples were
  emitted.

## Rights

NASA PDS archive products, served anonymously by the PDS Imaging Node. The NASA SMD Scientific Information
Policy applies. The volume AAREADME states that the archive "was compiled for the National Aeronautics and
Space Administration (NASA) by Malin Space Science Systems personnel" and carries no copyright or use
restriction. Credit: NASA/JPL/Malin Space Science Systems. Cite Malin et al. (2007), JGR 112, E05S04.
