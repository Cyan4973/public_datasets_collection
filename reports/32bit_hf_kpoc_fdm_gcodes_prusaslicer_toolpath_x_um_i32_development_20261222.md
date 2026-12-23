# FDM G-code toolpath X int32 development

## Outcome

Accepted `hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32`. Each sample is one complete PrusaSlicer 2.5.0 FDM 3D-printer G-code program. The sample holds the commanded nozzle X target of every absolute-mode `G0`/`G1` move, stored exactly as signed little-endian int32 micrometres in program order.

This is the corpus's first slicer toolpath family. The closest existing machine-command family is `nist_ammt_overhang_x16_xypt_galvo_command_xy_i32`, a densely sampled galvo command signal: 100 kHz interpolated ramps on a 1 nm lattice. This series is different: sparse, event-driven waypoints on a 1 µm lattice, with abrupt travel jumps and heavy exact reuse of infill endpoints. Strict v2 measured it as novel (verdict OK). The nearest family is `tr_ood:cb_v_f32`, at fdist 0.245, and the production gap is -7.64%.

## Source and rights

- Source: Hugging Face dataset `kpoc/FDM-gcodes`, pinned at commit `1c53240754b7fa4f19caf1af0918e1e46f04caf3`. It has 3,313 WebDataset tar shards (6.85 TB) and 10 randomized-settings PrusaSlicer variants per Printables model.
- Scope: shards `gcodes_0001..gcodes_0010`. Their pinned sizes and LFS sha256 are in `shards.tsv`.
- Metadata: bytes `[0, 332500)` of `metadata.jsonl` (sha256 `ae8dc56f25aa62e61d584267d48441815dd14cead2bd489c7956e5276d1c4068`). That range is exactly the 196 model rows of shards 1-10.
- Rights: the repository tag is `other`. The pinned README says: "The `.gcode` files inherit the licenses of their parent 3D models. Please refer to the `license` column in the metadata ..."
  - Only models whose licence string is exactly `Creative Commons — Attribution` (99 selected) or `Creative Commons — Public Domain` (48 selected) are used.
  - GPL v2/v3 (13) and BSD (2) models in the same shards are excluded.
  - CC BY attribution: each sample's model_id, Printables URL and licence are recorded in `selection.tsv` and `samples.jsonl`.
  - The SPDX `CC-BY-4.0 AND CC0-1.0` is an approximation, because Printables labels licences without versions.

## Shape and conversion

- Natural record: one complete sliced program, `<model_id>/gcode/<name>__v0.gcode`, read from the shard by exact byte range. There is one variant per model, so the same geometry never appears twice.
- Selection is value-independent. The window on tar member size is 100,000 to 20,000,000 bytes: 26 programs over the cap and 3 under the floor are dropped, and 5 models have no v0 upstream.
- Conversion:
  - Strip comments after `;` and split each line into whitespace tokens.
  - For a line whose first token is `G0` or `G1`, read the `X` word while G90 is in force.
  - Convert G21 millimetres with at most 3 decimals to exact integer µm by string arithmetic, and write them as LE int32.
  - Moves without an X word emit nothing, and nothing is carried forward.
- Fatal conditions: G20, G2/G3, non-canonical motion spellings, more than 3 decimals, two X words on one line, a missing PrusaSlicer header or config trailer, or a constant stream.
- Y, Z, E and F are not emitted. Y is the symmetric sibling axis.

## Accepted output

- Samples: 147 (99 CC BY, 48 CC Public Domain)
- Primary values: 22,349,856
- Primary bytes: 89,399,424
- Values per sample: 3,102 minimum, 82,936 median, 649,711 maximum
- X range: -12,523 to 245,135 µm. Every sample's maximum is above 65,535. The one negative program is `gcodes_0003__85530`, a part wider than the bed, kept as published.
- G-code fetched: 712,808,010 bytes. G0/G1 lines: 23,846,889. skipped_relative_x: 0.
- Printer profiles: generic_fdm_0.4 (51), prusa_mk3s (20), prusa_mini (15), prusa_mk4 (15), ender3 (11), generic_fdm_0.6 (9), generic_fdm_0.8 (6), ender3_s1 (6), artillery_sidewinder (4), bambu_p1_geom (4), voron24 (3), anycubic_kobra (2), generic_fdm_0.25 (1)

## Judge checks

- **Gate:** `gate.py` gives PASS with no warnings.
- **verify.sh:** I re-ran it and it succeeded (`verify_ok samples=147 values=22349856 bytes=89399424`). It re-extracts every stream with an independent regex and `decimal.Decimal` parser and compares it value by value.
- **build.sh:** uses only local files; no network calls in the build path.
- **Bytes against the source:**
  - The first decoded values of `gcodes_0002__231805` equal the raw `G1 X102.001 ... X103.79 ...` lines.
  - The top byte is zero apart from the sign extension in the one negative-X program.
  - Distinct/count ratio per sample is 0.026-0.80; zlib ratio is 1.52-16.96.
  - The highly compressible samples are prism-like parts with exact layer repetition, which is natural.
- **No forbidden commands:** grep over all 147 programs finds no G2/G3/G91/G20. The end G-code `G28 X0` is not emitted.
- **Licences:** I re-parsed the pinned metadata prefix. All 147 selected licences match the allow-list, with 0 mismatches against `selection.tsv`. I read the README licence statement at the pinned commit myself.
- **Near-duplicates:** pairwise zlib concatenation gain was under 5% for every pair among the 13 Benchy, calibration-cube and Rocktopus models.
- **Novelty:**
  - Searching novelty.py by term finds no G-code, toolpath or slicer family locally, in the registry, the ledger or downstream.
  - type, instrument and archive queries each return 0 matches.
  - `--url` crashes on an unrelated recipe URL that contains brackets (a tool bug); I grepped manually for the host and path instead.
  - Labelled `new_source`, not `new_modality`, because a machine-command trajectory family (NIST galvo) already exists.
- **Strict v2:** OK. No redundant series, sibling clones, fill warnings or interleave warnings.
- **Caveats recorded:**
  - The upstream slicer settings were randomized by the dataset author's generation pipeline. The G-code itself is a pinned machine-facing artifact.
  - About 18-19 of the 32 bits carry signal. That is comparable to accepted LAS/LAZ and CityJSON integer coordinate families, and int32 is the smallest standard width that holds the values.
