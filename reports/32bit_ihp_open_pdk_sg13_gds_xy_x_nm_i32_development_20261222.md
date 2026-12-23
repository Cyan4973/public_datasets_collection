# IHP Open PDK SG13G2 GDSII layout X-coordinate int32 development

## Outcome

Accepted `ihp_open_pdk_sg13_gds_xy_x_nm_i32`. It is the first integrated-circuit mask-layout geometry family in the corpus. Each sample is one complete GDSII stream file from the IHP SG13G2 130 nm SiGe BiCMOS open-source PDK. The values are the X coordinate of every point of every XY record (BOUNDARY vertices, PATH centre-line points, SREF/AREF placements, TEXT anchors), in stream order, as native signed int32 in 1 nm database units.

Strict v2 rates the family STRONG: the nearest family is `tudelft_3dbag_v20250903_cityjson_vertex_mm_i32` at fdist 0.355, d_bf 2.44, c_top3 2.45, and the transformer gap is -18.77%. Comparable integer polygon-vertex families already exist (3DBAG, G-code toolpaths, OSM buildings i16, glyph outlines i16), so the novelty kind is `new_source`, not a new modality.

## Source and rights

- Source: `IHP-GmbH/IHP-Open-PDK` on GitHub, commit `e73adb4045731ddec21634146d536380057f6a26` (main, 2026-11-10).
- Files: 117 regular `.gds` blobs under `ihp-sg13g2/` (146,731,834 B), plus LICENSE (11,357 B) and README.md (9,693 B). Each is pinned by byte size and git blob SHA-1 in `sources.tsv`, and each GDS is checked for the GDSII HEADER magic.
- License: Apache-2.0. README.md at the pinned commit, section "License": "The IHP Open Source PDK is released under the Apache 2.0 license ... Copyright 2025 IHP PDK Authors". The GDS libraries are part of that PDK in the same repository. The only sub-licences in the tree cover `libs.tech/verilog-a` models, not any selected layout.

Excluded before download:
- 49 symlinks;
- `*golden*` DRC reference copies;
- the `ihp-sg13cmos5l/` derived variant (98% X-multiset overlap with the SG13G2 stdcell library);
- hand-drawn DRC rule-violation testcases, which are deliberately off-grid;
- per-cell LVS layouts, which duplicate `sg13g2_stdcell`.

## Shape and conversion

- **Walker.** A pure-stdlib GDSII record walker (`>HBB` length, type and dtype) checks UNITS as IBM 8-byte reals, which must be (1e-3, 1e-9 m). It requires ENDLIB, followed only by zero padding.
- **Values.** It keeps elements 0, 2, 4, … of each XY (0x10, dtype 3) record unchanged and writes them as `<i4`. WIDTH, BGNEXTN, ENDEXTN and COLROW are never read. Y, the symmetric sibling, is not emitted.
- **File policy.** Build and verify apply the same rules. A file is dropped if it has wrong units, more than 1% of X off the 5 nm grid (the 1 nm-lattice PCell regime), fewer than 1,000 X values, or an X stream identical to one already kept. A near-duplicate pass then visits files with `libs.ref/` first, then by X count descending, then by path. It drops a file when 90% or more of its X multiset is contained in one already-kept file.

Decisions on the 117 files:

| decision | files |
|---|---|
| keep | 39 |
| offgrid | 38 (LVS device PCell testcases, e.g. pnpMPA 98.7% and rfcmim 97.6% off-grid) |
| near_duplicate | 38 (25 SRAM size variants, cmom*/moscap/tap/S382 variants) |
| too_few_x | 2 |

## Accepted output

- Primary series: `gds_xy_x_nm_i32` (int, 32-bit, little-endian, native_numeric)
- Samples: 39 (io, pr and stdcell libraries; 5 SRAM macros; 3 QA sets; 8 measurement layouts; 20 LVS testcases)
- Values: 8,445,996
- Bytes: 33,783,984
- Minimum, median and maximum sample: 1,077 / 22,962 / 5,579,344 values
- On the 5 nm grid: 99.99267% (619 off-grid values kept unchanged, mostly TEXT anchors)
- Points by element: BOUNDARY 8,290,555; SREF 117,732; AREF 25,059; TEXT 12,046; PATH 604
- Top-value share per sample: 0.1% to 24.5%
- Concentration: `sg13g2_io.gds` is 66% of values and `T323_pnpMPA_DC_all` 17%
- Aggregate SHA-256 of samples in index order: `ffda131557407efefd2bc3b050ac43f6a95e1dae465331deaa3d853148dabfec`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge and succeeded. It does an independent struct re-decode, byte-for-byte sample comparison, index and manifest checks, and degeneracy and fill checks.
- **Byte-level decode.** The judge wrote a separate decoder in `/tmp` and re-decoded `sg13g2_stdcell`, `sg13g2_io` (71.4 MB), `T323_pnpMPA_DC_all`, `RM_IHPSG13_2P_64x32_c2` and `rsil`. All five match the samples byte for byte. UNITS are (0.001, 1e-9); XY dtype is always 3; 5-point rectangles dominate.
- **Width honesty.** 60.3% of `sg13g2_io` values and 57% of `T323` values lie outside the int16 range. The range reaches 12.45M nm.
- **Near-duplicate pass.** The judge reviewed all 38 drops. Every match is a true sibling, and none was a chance containment in the large io library.
- **Selection reproducibility.** The judge re-fetched the pinned recursive tree (metadata only), re-ran `select_sources.py`, and got a `sources.tsv` identical to the committed one.
- **Rights.** The judge read the downloaded LICENSE and README.md licence section, and scanned the tree for sub-licences (only `verilog-a`). There are no credentials in any script.
- **Novelty.**
  - Term search finds no IC-layout family in `datasets/`, the registry, the ledger or the downstream mirror.
  - Type, instrument and archive keys have 0 matches.
  - The `novelty.py --url` mode crashed inside the tool (an invalid corpus URL), so the judge grepped for the source host manually; nothing was found.
- **Strict v2.** STRONG; no redundant series, sibling clones, fill warnings or interleave warnings.
