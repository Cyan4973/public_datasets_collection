# IHP Open PDK SG13G2 GDSII layout X coordinates (nm, int32)

Integrated-circuit mask-layout geometry from the IHP SG13G2 130 nm SiGe BiCMOS
open-source PDK. Each sample is one GDSII stream file. It holds the X
coordinate of every point of every XY record, in stream order, as native signed
int32 in 1 nm database units.

- Source: <https://github.com/IHP-GmbH/IHP-Open-PDK>, pinned commit
  `e73adb4045731ddec21634146d536380057f6a26` (main, 2026-11-10).
- License: Apache-2.0. From README.md at the pinned commit: "The IHP Open Source
  PDK is released under the Apache 2.0 license (LICENSE) ... Copyright 2025 IHP
  PDK Authors". The GDS libraries are part of the PDK in the same repository.
  `download.sh` fetches LICENSE and README.md as evidence.

## Selection (`sources.tsv`, from `discover.sh` + `scripts/select_sources.py`)

The pinned tree has 393 `.gds` entries (325.9 MB). We keep the **117 regular
`.gds` blobs under `ihp-sg13g2/` (146,731,834 B)** after these exclusions:

| excluded | why |
|---|---|
| 49 symlinks (mode 120000) | they point at other files in the tree |
| `*golden*` | DRC reference copies of the unit testcases |
| `ihp-sg13cmos5l/` (37 regular files) | a derived 5-metal variant of the same libraries. Its stdcell library has a 98.1 % X-multiset overlap with the G2 one (probed), its LVS testcases are reduced-layer copies of the G2 ones (cap_cmomi: 67 % of its X multiset is in the G2 file), and the 67.5 MB `sg13cmos5l_io.gds` mirrors `sg13g2_io.gds` |
| `libs.tech/klayout/tech/drc/testing/testcases/` | hand-drawn DRC rule-violation probes, a different generation process. Probed: several contain deliberate off-grid shapes (via1 87 %, pin 94 %, forbidden 40 %, copperpillar 15 % of X off the 5 nm grid), and most hold fewer than 1,000 X values |
| `lvs/testing/testcases/sg13g2_cells/` | single standard cells whose geometry is already in `sg13g2_stdcell.gds` |

What is downloaded (before the file policy below): the I/O library (`sg13g2_io.gds`, 71.4 MB), the standard-cell and
primitive (`sg13g2_pr`) reference libraries, 30 SRAM macros (`RM_IHPSG13_*`),
3 QA cell sets, 9 measurement test-structure layouts, and the KLayout LVS device
and manual testcases (device generator output: BJTs, MIM/MOM capacitors,
diodes, ESD, inductors, MOS, resistors, RF MOS, taps).

## Decode

`scripts/gdsii.py` is a pure-stdlib record walker (`>HBB` header and the
record length). It decodes UNITS as IBM System/360 8-byte reals and requires
(1e-3, 1e-9 m). It stops at ENDLIB and allows only zero padding after it. For
record type 0x10 (XY, data type 3) it keeps elements 0, 2, 4, … as X. WIDTH,
BGNEXTN, ENDEXTN and COLROW int32 payloads are never read as coordinates. AREF
XY points (origin, column-extent and row-extent corners) are real coordinates
and are kept. The self-test (`gdsii.py selftest`, run by build and verify) builds
a synthetic library with every element kind, decoy WIDTH/extension ints,
extreme int32 values and 2048-byte zero padding. It also checks that truncated,
zero-length-record and trailing-garbage streams are rejected.

File policy (the same in build and verify): drop a file on wrong UNITS, more
than 1 % of X off the 5 nm grid, fewer than 1,000 X values, or an X stream
identical to one already kept. A second, near-duplicate pass then visits the
survivors (`libs.ref/` first, then X count descending, then path) and drops a
file when at least 90 % of its X multiset (sum of min counts / its length) is
contained in the X multiset of one already-kept file. Kept files are emitted whole. Off-grid values in
kept files (for example a few TEXT anchors at 2.5 nm) are kept unchanged.

Output: `samples/<id>/gds_xy_x_nm_i32/<path-with-__>.bin`, `<i4`.
Index: `index/<id>/samples.jsonl`. It has the standard fields plus sha256,
min/max, distinct count, top-value share, off-grid count, source blob SHA-1, GDS
units and element counts. Per-file decisions are in
`filtered/<id>/ingest_stats.json`.

## Realized output

117 source files -> **39 samples, 8,445,996 values, 33,783,984 bytes** (median
22,962 values per sample, min 1,077, max 5,579,344). Decisions:

| decision | files | notes |
|---|---|---|
| keep | 39 | io, pr, stdcell libraries; 5 SRAM macros; 3 QA sets; 8 meas. layouts; 20 LVS testcases |
| offgrid | 38 | LVS unit device testcases (BJT, MIM, diode antenna, ESD diodes, inductors, MOS, RF MOS, taps, res_metal*) whose PCell geometry is largely on a 1 nm grid (e.g. pnpMPA 98.7 %, rfcmim 97.6 % off the 5 nm grid); a different regime, dropped whole |
| near_duplicate | 38 | 25 of 30 SRAM macros (90–100 % contained in a larger kept macro), cap_cmom* / tap / moscap / S382 testcase variants |
| too_few_x | 2 | isolbox, test_ptap_dnw_ext |

- `sg13g2_io.gds` is 66 % of the output values (22.3 MB), and `T323_pnpMPA_DC_all`
  is another 17 %.
- 619 kept values (0.007 %) are off the 5 nm grid, mostly TEXT anchors. They are kept unchanged.
- Rectangles are 5-point closed polygons (x1, x1, x2, x2, x1), so there are many
  repeats and short motifs. In the probes the most frequent value per file was
  1–10 %, well under the 80 % fill limit.
- The SRAM macros share bitcell and periphery cell definitions. The near-duplicate pass keeps 5
  of the 30 (2P_1024x32, 2P_64x32, 1P_8192x32, 1P_2048x64, 1P_4096x16). See
  `ingest_stats.json` for each file's containment share and matched file.
- Y (odd elements) is the symmetric sibling and is not emitted.
