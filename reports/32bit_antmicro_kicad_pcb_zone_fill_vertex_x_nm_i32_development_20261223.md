# Antmicro KiCad PCB copper-zone fill vertex X int32 development

## Outcome

Accepted `antmicro_kicad_pcb_zone_fill_vertex_x_nm_i32` after one repair cycle.

The family holds PCB copper-pour geometry: the X coordinates of the copper areas that KiCad's zone filler computed and saved in Antmicro's open-hardware board files. No PCB-layout family existed in the corpus before. The nearest relative in kind is `ihp_open_pdk_sg13_gds_xy_x_nm_i32`, which holds IC mask polygon coordinates on a 5 nm grid. PCB fills differ: their values are off-grid at 1 nm, include arc-chord motifs, and sit at 13-407 mm magnitudes.

Repair cycle 1 removed a semantic defect. 560 vertices came from mask and silkscreen zone fills (`F/B.Mask`, `F/B.SilkS`) in 6 boards. Both decoders now emit a `filled_polygon` only when its own `(layer ...)` child ends with `.Cu`.

## Source and rights

- Source: 44 repositories under <https://github.com/antmicro>, each pinned to its default-branch HEAD commit as of 2026-12-23 (`sources.tsv`).
- Files: one top-level `.kicad_pcb` per repository, KiCad file format 20211014-20260206 (KiCad 6.0-10.0).
  - By format version: 20211014 ×4, 20221018 ×15, 20240108 ×3, 20241229 ×20, 20260206 ×2.
- Download: 88 files, 982,788,401 bytes (boards 982,288,611 plus LICENSE files 499,790).
  - Each file is verified by byte size and git blob SHA-1, which also rules out Git LFS pointer stubs.
  - Each board must carry a KiCad header with version >= 20211014.
- License: Apache-2.0.
  - Every repository has a LICENSE file with the full Apache License 2.0 text at the pinned commit, and `download.sh` checks it.
  - The project READMEs state "This project is published under the Apache-2.0 license."
  - Excluded: CC-BY-SA-4.0 repos (quickfeather, qomu, fomu), NOASSERTION (kicanvas), unlicensed repos, third-party test boards and 21 KiCad 5 legacy boards.

## Shape and conversion

- Natural record: one complete board design file. One sample per board.
- Path read: `kicad_pcb > zone > filled_polygon (layer "*.Cu") > pts > xy`, X token only, in stored order (zone, then filled_polygon, then vertex).
- Ignored: designer outlines, footprint zones, keepouts, tracks, vias, pads, graphics and generated items.
- Conversion: KiCad writes millimetres with at most 6 decimals from its internal integer nanometres. Integer arithmetic turns the string back into the exact int32 nm, written little-endian.
- Fatal per board: an arc or any non-`xy` element inside fill pts, more than 6 decimals, an exponent, int32 overflow, `fill_segments`, a `filled_polygon` without exactly one single-name layer child, a truncated S-expression and trailing bytes.
- Board policy: drop boards with an old format, no fill, fewer than 1,000 fill vertices, or an identical or near-duplicate X stream (>= 50% multiset containment). No board was dropped.
- Y is the symmetric sibling axis and is not emitted.
- Two independent decoders are used:
  - build: a streaming tokenizer and state machine;
  - verify: a span scanner, a recursive parser and Decimal conversion.
  - A synthetic self-test with 10 malformed variants runs in both.

## Accepted output

- Boards decoded: 44; kept: 44.
- Primary samples: 44.
- Primary values: 4,350,230.
- Primary bytes: 17,400,920.
- Minimum sample: 1,361 values (signal-integrity-test-board).
- Median sample: 49,178 values.
- Maximum sample: 514,944 values (sodimm-ddr5-tester).
- Non-copper fill vertices excluded: 560, in 33 polygons from 6 boards.
- Intra-board repeated copper polygons: 564,128 vertices (13.0%). These are identical fills on several inner layers, kept as stored and reported per index row.
- X range: 13.300-406.700 mm.
- Per board: top-value share 0.06-2.35%, zero-step share 1.1-14.5%.
- Largest X-multiset containment between two boards: 5.5%.
- Aggregate decoded SHA-256 (index order): `b48977ccc1609990f30e9a2a79e49cefc92eee378e7157222f9e0c1e744e5f8c`.
- Strict v2: STRONG.
  - best_bf 4.84, top operation `zl.delta_int`, production gap -31.1%.
  - Nearest family: `ensembl_release113_gtf_exon_start_u32` at fdist 0.189.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge:
  - result: ok, 44 samples, 4,350,230 values, 17,400,920 bytes;
  - all samples byte-identical to the independent re-decode;
  - non-copper counts, copper polygon counts and repeated shares cross-checked.
- Third decoder, written by the judge under `/tmp/autocollect/` (depth-2 zone subtree capture, `Fraction` mm-to-nm):
  - all 44 samples match byte for byte;
  - emitted layers are only F.Cu, B.Cu and In1-In12.Cu;
  - excluded: F.Mask 352, B.Mask 112, F.SilkS 84 and B.SilkS 12 vertices;
  - repeated-vertex total of 564,128 reproduced.
- Byte inspection with `struct` on all 44 samples:
  - every value is positive, and on every board at least 99.6% are >= 2^24 (100% on 43 boards), so the int32 width is honest and native;
  - the values are off-grid, with near-uniform last digits;
  - nothing is degenerate.
- Rights:
  - all 44 LICENSE files on disk contain the full Apache 2.0 text;
  - the READMEs of 7 boards at their pinned commits state Apache-2.0;
  - no credentials or network access in build or verify.
- Novelty:
  - `novelty.py --terms` and the `--type`, `--instrument` and `--archive` checks found no PCB-layout family;
  - `--url` crashes on an existing corpus URL (a tooling bug), so URLs were grepped by hand in `datasets/`, the registry and the ledger.
- Caveats:
  - Fills are computed by KiCad, not drawn by hand, but they are the stored, machine-facing copper geometry used for fabrication output.
  - 44 boards is a modest count, but it is the whole Apache-2.0 KiCad 6+ Antmicro population.
  - Only 1.8% of the downloaded bytes are kept, but the material is raw geometry, not an aggregate.
