# Antmicro KiCad boards: copper-zone filled-polygon vertex X (nm, int32)

Printed-circuit-board copper-pour geometry from Antmicro's open-hardware
designs. Each sample is one board file (`.kicad_pcb` at a pinned commit). It
holds the X coordinate of every vertex of every copper-layer (`*.Cu`)
`filled_polygon` of every top-level `zone`, in stored order, as signed int32
nanometres.

- Source: <https://github.com/antmicro>, 44 board repositories, each pinned to
  its default-branch HEAD commit as of 2026-12-23 (`sources.tsv`: repo, commit,
  path, size, git blob SHA-1, KiCad file version, raw URL).
- License: Apache-2.0. Every repo has a LICENSE file with the Apache License,
  Version 2.0 text at the pinned commit (the GitHub API also reports Apache-2.0).
  `download.sh` fetches all 44 LICENSE files, checks their blob SHA-1 and greps for
  the Apache 2.0 header. The download is 982,788,401 bytes (boards 982,288,611
  plus licences 499,790).

## What the numbers are

KiCad keeps all geometry as integer nanometres and writes millimetres with at
most 6 decimals. A zone holds a designer outline (`polygon`) plus the copper
areas that KiCad's zone filler computed from clearances, thermal reliefs and
the outline (`filled_polygon`, one or more per layer). The filler output is
what Gerber export plots for copper pours. Only `filled_polygon` vertices are
emitted, and only from copper layers: a `filled_polygon` counts only when its
own `(layer "...")` child ends with `.Cu`. Zone fills on non-copper layers
(`F.Mask`, `B.Mask`, `F.SilkS`, `B.SilkS`) are ignored. The values are off-grid nm, with arc chords around pads and vias,
45-degree and rectilinear edges, and repeated X on vertical edges. In the
probes, X was about 74-206 mm board-absolute, 3-7 % of steps were zero, and the
top value share was under 1 %.

## Selection (how `sources.tsv` was made; see `discover.sh`)

1. All 700 `antmicro` repos were listed. Every repo with a GitHub licence of
   Apache-2.0, CC-BY-SA-4.0, NOASSERTION or none was scanned with shallow
   blobless git clones (trees only) for `*.kicad_pcb`. Large software forks
   (linux, u-boot, zephyr, ...) were skipped by name.
2. Dropped as not Apache-2.0: quickfeather-dev-board, qomu-dev-board and
   fomu-hardware (CC-BY-SA-4.0), kicanvas (NOASSERTION, renderer test files),
   caravel_board and samplecode (no licence, third-party designs).
3. Dropped as not Antmicro board designs: the kicad-make and
   kicad-automation-scripts test projects, and opentitan's lowRISC dualpmod
   board.
4. Dropped as KiCad 5 format (`version 20171130`, 21 files): ac922interposer,
   the 6 alvium-flexible-csi-adapter variants, arty-expansion-board, arvsom,
   dc-scm-rot-jumper-card, ddr4-spd-breakout-board, fmc-sata-adapter,
   gem1-adapter, gem2-adapter, gem-baseboard, raspberry-pi-cm4-csi-adapter,
   rpi-led-flex-board, scalenode-adapter, snickerdoodle-hdmi-breakout and
   video-signal-booster-board. These files are not downloaded.
5. Kept: 44 KiCad 6.0-10.0 boards. By file version: 20211014 x4, 20221018 x15,
   20240108 x3, 20241229 x20, 20260206 x2. None is a Git LFS pointer; the blob
   SHA-1 check enforces this.

## Decode and board policy

`scripts/kicad_zone_fill.py`, pure stdlib:

- **build** uses a streaming tokenizer and state machine over the whole file.
  X is collected only on the path `kicad_pcb > zone > filled_polygon > pts > xy`,
  so zones nested inside footprints, keepouts, `polygon` outlines, `generated`
  items, groups and embedded files are never read, wherever they sit in the
  file. Each `filled_polygon`'s X values are buffered and kept only if its
  `(layer ...)` ends with `.Cu`. The layer child may come before or after
  `pts`. The mm string is converted with integer arithmetic.
- **verify** is a separate decoder. A paren/string scanner cuts the file into
  top-level items, then a recursive parser handles each `zone`. It applies
  the same copper-layer test on its own and recounts the skipped non-copper
  fills, the copper polygon count and the repeated-polygon share; verify
  compares all of these with the index. `decimal.Decimal` does the
  conversion.
- Fatal errors: an `arc` or any non-`xy` element inside `filled_polygon pts`,
  an `xy` without exactly 2 values, more than 6 decimals, an exponent, int32
  overflow, `fill_segments`, a `filled_polygon` without exactly one
  `(layer NAME)` child, a truncated or unbalanced S-expression, and trailing
  bytes.
- The self-test runs in both build and verify. It uses a synthetic board with
  a footprint zone, a keepout, a teardrop zone, an arc in the outline, quoted
  parens, int32 extremes, zones on `F.Mask` and `F.SilkS`, and a multi-layer
  zone with fills on `In1.Cu` (one with `layer` after `pts`, one repeating an
  earlier polygon) and on `B.Mask`. Both decoders must include the `In1.Cu`
  values and exclude every mask/silk value. It also checks that 10 malformed
  variants are rejected, including a fill with no `layer` child, a fill with
  two, and a `layer` with two names.

Board policy, the same in build and verify (decisions go to
`filtered/<id>/ingest_stats.json`):

1. `old_format`: header version below 20211014. This is a safety net; no such
   file is downloaded.
2. `no_fill`: zero fill vertices. Zones saved unfilled give nothing.
3. `too_few_values`: fewer than 1,000 fill vertices.
4. `identical`: the X stream is byte-identical to that of an earlier board.
5. `near_duplicate`: survivors are visited by X count descending, then repo
   name. A board is dropped when at least 50 % of its X multiset is contained
   in the X multiset of one already-kept board. This guards against board
   revisions or variants that share a layout and origin.

Output: `samples/<id>/zone_fill_vertex_x_nm_i32/<repo>.bin` (`<i4`). The index
`index/<id>/samples.jsonl` has the standard fields plus sha256, min/max,
distinct count, top-value share, zero-step share, source repo, commit, path
and blob SHA-1, KiCad version, zone count, copper filled-polygon count,
teardrop count (copper only), `noncopper_filled_polygons_ignored`,
`noncopper_fill_vertices_ignored` and `repeated_polygon_vertex_share`.

## Realized output

Build of 2026-12-23, copper-only: all 44 downloaded boards decoded, and all 44
were kept. No board was dropped by any policy rule. The largest pairwise
X-multiset containment was 5.5 % (framos-csi-adapter against
snapdragon-625-baseboard), far below the 50 % near-duplicate threshold.

- 44 samples, 4,350,230 int32 values, 17,400,920 bytes.
- Non-copper fills ignored: 560 vertices in 33 `filled_polygon`s from 6
  boards: signal-integrity-test-board 336 (21 polygons), ddr5-testbed 76 (5),
  rdimm-ddr4-tester 56 (1), lpddr4-testbed 64 (4), lpddr4-test-board 16 (1)
  and sodimm-ddr5-tester 12 (1). These are mask and silkscreen zone fills.
  Before this filter, signal-integrity-test-board had 1,697 values, so 19.8 %
  of them were not copper.
- Values per board: 1,361 (signal-integrity-test-board) to 514,944
  (sodimm-ddr5-tester), median 49,178 (mean of the two middle boards).
- Distinct values per board: 593 to 131,954. Top-value share 0.06-2.4 %
  (median 0.27 %). Zero-step share 1.1-14.5 % (median 4.8 %).
- X range across boards: 13.3 mm to 406.7 mm (board-absolute).
- Teardrop fills: only one board has any (dc-scm-breakout-board, 244 copper
  filled polygons).
- Repeated polygons inside a board: 564,128 of 4,350,230 vertices (13.0 %) sit
  in copper filled polygons whose X sequence exactly repeats an earlier
  copper filled polygon of the same board. These are mostly identical fills on
  several inner layers. 23 boards have some repeats. The largest per-board
  shares are rdimm-ddr5-tester 46 %, m2-pcie-adapter 44 %, sodimm-ddr5-tester
  37 %, polarfire-som 35 %, dc-scm-breakout-board 24 %,
  cm4-baseboard-lvds-adapter 24 % and kintex-410t-devboard 17 %. All other
  boards are at 1.5 % or less. Repeats are kept as stored, with no dedup
  inside a board, and each index row carries `repeated_polygon_vertex_share`.
- verify.sh re-decoded every board with its independent decoder. It matched
  all 44 samples byte for byte, and also matched the non-copper counts and
  the repeated shares.
- Strict v2 gate on the rebuilt copper-only output: STRONG, production gap
  -31.1 % (best_bf 4.84, top operation `zl.delta_int`, mode share 0.4 %). The
  nearest family is Ensembl exon start u32 at fdist 0.189 (d_bf 0.32), then
  CPT cone resistance f32 at 0.229. IHP GDS and 3DBAG are not among the
  nearest neighbours. No sibling clones and no fill or interleave warnings.

## Notes and caveats

- Fills are derived geometry, computed by KiCad rather than drawn by hand. They
  are still the stored, machine-facing copper geometry that fabrication output
  is generated from.
- Multi-layer zones repeat fill polygons inside a board; 13.0 % of vertices
  overall (measured above). They are kept as stored.
- KiCad 6-10 fillers differ slightly (arc error, smoothing), but the unit, the
  semantics and the generation process are the same.
- Y is the symmetric sibling axis and is not emitted.
