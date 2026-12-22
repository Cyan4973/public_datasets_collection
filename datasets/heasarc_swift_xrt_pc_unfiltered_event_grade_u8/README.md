# Swift XRT photon-counting unfiltered event lists: per-event CCD split-pattern `GRADE` (uint8)

One sample is the complete `GRADE` column of one Swift X-Ray Telescope (XRT)
photon-counting (PC), standard-window (w3) **unfiltered** (Level-1) event file
`sw<obsid>xpcw3po_uf.evt.gz` from the HEASARC Swift archive. That is the
split-pattern class of every event the CCD detected in one observation
segment, stored in table (time) order. The source column is a big-endian
int16 holding 0..32, written here as one uint8 per event.

Pinned scope: every observation segment in archive month `obs/2016_06` whose
w3 PC unfiltered file passes the regime pins and holds **at least 1,000
events**. That gives 1,142 files, 54,672,724 values (= primary bytes), median
14,632 events per file (min 1,000, max 3,961,006). Download: 1,874,529,421
gzip bytes. The extraction ratio is about 34:1, because each 75-byte row also
carries TIME, coordinates, PHAS, PHASO, PHA, PI and STATUS. HEASARC offers no
column-projected access to Level-1 event files.

## What the numbers are

    TTYPE13 = 'GRADE' / Event Grade   TFORM13 = '1I'   TLMIN13 = 0   TLMAX13 = 32
    DSTYP1  = 'GRADE'   DSVAL1 = '0:32'

The `xrtpcgrade` task assigns the grade from the 3x3 pixel island around each
event's local maximum. In every pinned file the last run used split threshold
40 DN, the CALDB grade table, and the Swift grade system (not ASCA):

| grade | pattern |
|---|---|
| 0 | single pixel |
| 1–4 | two-pixel splits |
| 5–12 | three/four-pixel L and square splits (0–12 = X-ray-like grades kept by standard screening) |
| 13–32 | extended / non-X-ray patterns: charged particles, pile-up, bias and hot-pixel artefacts; 32 is the catch-all |

Codes are ordered by increasing island extent. The grade mix in a file
depends on target brightness (pile-up pushes events to higher grades), the
particle background, and hot/flickering pixel load. The cleaned `_cl` product
keeps only grades 0–12. The unfiltered product keeps every event, so the
13–32 tail (and the grade-32 bump) is present.

Realized build (all 1,142 files, 54,672,724 events), pooled shares: grade 0
72.8%, grade 32 13.6%, grade 1 3.9%, grade 3 2.1%, grades 26–31 about
0.6–0.9% each, grades 2 and 4 about 0.9% each, grades 5–25 at or below 0.13%
each. Per file, grade-0 share was p10 0.684, median 0.802, p90 0.894, and
median H0 1.17 bits. The pooled grade-32 share is higher than the per-file
median suggests, because the largest (bright, piled-up GRB) files weigh more.
**Fill warning, expected:** in 576 of 1,142 files grade 0 covers ≥ 80% of
events. That is the physics of PC-mode
X-ray detection (most photons deposit charge in one pixel), not a fill
sentinel. Build and verify report it and do not reject it.
`filtered/<id>/file_stats.json` records each file's full 33-bin histogram,
grade-0 share, maximum value share and H0.

## Homogeneity decisions

- **One product:** only `sw<obsid>xpcw3po_uf.evt.gz` (PC, window 3,
  pointed, unfiltered). Cleaned `_cl` files (screened to grades 0–12), all
  WT-mode files (`xwtw2*`, including `_ufre`), slew files and other PC
  windows are never considered.
- **One archive month, one pipeline, one CALDB:** `obs/2016_06`. TAP
  `swiftmastr` shows all 1,940 segments at `processing_version 3.17.04`, and
  the EVENTS and primary headers must say `PROCVER = 3.17.04`. All selected
  files carry `CALDBVER = b20090130_u20111031_x20150721_m20160504`. Build and
  verify fail on a mixed PROCVER or CALDBVER. No other month is mixed in.
- **One grade setting:** `DSTYP1 = 'GRADE'`, `DSVAL1 = '0:32'` (no further
  data subspace), `XRTPHA = T`, GRADE `TLMIN/TLMAX = 0/32`, and the last
  `xrtpcgrade` HISTORY parameter list must read `gradefile = CALDB`,
  `thrfile = CALDB`, `split = 40`, `ascagrade = no`.
- **One table layout:** `TIME:1D, CCDFrame:1J, X/Y/RAWX/RAWY/DETX/DETY:1I,
  PHAS:9I, Amp:1B, PHA:1J, PI:1J, GRADE:1I, PixsAbove:1I, STATUS:16X,
  PHASO:9I` (NAXIS1 = 75). The GRADE offset is computed from the TFORMs
  (`16X` = 2 bytes, `9I` = 18 bytes), which gives 51 in every file. It is
  never hardcoded, and `NAXIS1 * NAXIS2` must fit in the data unit.
- **Skipped file:** `00085863007` has a 15-column EVENTS table without
  `PHASO` and without the grade-subspace / `xrtpcgrade` records, so a
  different processing path. It is listed in `discovery_outcomes.tsv`.
- **Minimum-event cut (filtering rule):** `NAXIS2 >= 1000`. Of the 1,572 PC
  w3 uf files in the month, 429 fall below it and 1 is the skipped file.
  Records are always kept whole: no sample is cut, padded or concatenated.
  Every other eligible file is taken. Swift segments of a bright target
  (GRB afterglows, `Burst (176.914, -65.144)`) give the largest files.
- Values outside [0, 32] are fatal in download, build and verify. They are
  never clipped. One sample per obsid, no duplicate content.

## Selection and pinning (`discover.sh`, author phase only)

1. HEASARC TAP `swiftmastr` for MJD 57540–57570 (cross-check: 1,940 rows,
   all PROCVER 3.17.04).
2. `obs/2016_06/` listing (1,940 obsids), then each obsid's `xrt/event/`
   listing. Outcomes: 347 obsids have no `xpcw3po_uf` file and 21 have no
   `xrt/event/` directory.
3. For each `xpcw3po_uf` file, one range request (32 KiB, more if needed;
   the EVENTS header holds about 37 KB of HISTORY) is decoded down to the
   EVENTS header and checked against the pins above.

`sources.tsv` pins each file's URL, gzip size, ETag, Last-Modified,
NAXIS1/NAXIS2, EVENTS data offset, GRADE offset, TSTART/TSTOP, DATE-OBS,
OBJECT, PROCVER, CALDBVER and EVENTS CHECKSUM/DATASUM.
`discovery_outcomes.tsv` records every obsid's outcome. HEASARC publishes no
MD5 list for these files. Integrity rests on the exact size, the gzip CRC,
the FITS checksums and the pinned header strings, and download.sh records a
SHA-256 for every file.

## Scripts

- `download.sh` checks the NASA SMD license page for the CC0 sentence, runs a
  liveness range GET, then fetches each pinned file with
  `curl -C - --retry … --speed-limit 1024 --speed-time 120` (no
  `--max-time`), requiring the exact pinned size and gzip magic. Then
  `scripts/check_payload.py all` validates every file: gzip CRC, FITS
  CHECKSUM of every HDU, recomputed EVENTS DATASUM, pinned headers, regime /
  grade setting / layout pins, NAXIS2 >= 1000, and every GRADE in [0, 32].
  Invalid files are deleted, so a re-run refetches them, and the script
  writes `download_plan.tsv` with SHA-256s.
- `build.sh` runs `scripts/selftest.py` and then `scripts/build.py`. The
  self-test builds synthetic gzip FITS files: a GTI HDU before EVENTS, the
  full 16-column layout with random neighbour columns, two `xrtpcgrade`
  HISTORY blocks, and known grades. It checks the HDU walk, the computed
  GRADE offset (51 of 75), extraction against an independent struct decode,
  DATASUM, the regime pins, and the rejections: grade −1 / 33 / 256 /
  −32768, non-1I GRADE, wrong layout, TFORM sum ≠ NAXIS1, TLMAX ≠ 32,
  split ≠ 40, truncation. The build writes
  `samples/<id>/swift_xrt_pc_w3_unfiltered_event_grade_u8/sw<obsid>xpcw3po_uf.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/file_stats.json`.
- `verify.sh` uses its own FITS reader and none of the build modules. It
  re-decodes every file, recomputes the layout and GRADE offset, reads each
  row's int16 with `struct`, compares stored bytes, histograms and the index,
  and checks the floors, duplicates and manifest totals.

## Rights

NASA SMD data license (https://science.data.nasa.gov/about/license): "Unless
the data file is marked with a restrictive notice or license, data that is
provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero."
Swift is a NASA MIDEX mission led by GSFC, and the headers carry no
restrictive notice. HEASARC: "HEASARC materials are all available freely for
your use."

## Nearest existing families and novelty

- `heasarc_swift_xrt_pc_cleaned_event_frame_time_f64` (accepted) uses the
  same instrument and archive but a different product (screened `_cl`
  files), a different era (2025, PROCVER 3.20.02), and a different column
  (float64 TIME on the frame lattice). No file is shared.
- `cxc_chandra_acis_evt1_faint_phas_island_i16`: the raw 3x3 pulse-height
  islands (16-bit), from which a grade could be derived. That is a different
  quantity and width.
- `nasa_heasarc_nicer_detector_u8`: per-event detector addresses, not
  pattern classes.
- `heasarc_xmm_epic_pn_event_split_pattern_u8` (the same quantity for
  EPIC-pn) was rejected on license (CC BY-NC). Its retry condition points to
  Swift XRT GRADE.
- Strict v2 gate on the full build: **STRONG**, not redundant, with no
  sibling clones. Nearest is `meped_tel90_p6_codes_u8` (MEPED compressed
  count codes) at fdist 0.46 (d_bf 0.38, c_top3 0.55); clone thresholds are
  0.15 / 0.05 / 0.10. Own best_bf is 5.82 (top op `zl.fse`) and the
  production gap is −0.83%. A fill warning is flagged (mode share 0.88 on
  the gate's subsample), as expected.
