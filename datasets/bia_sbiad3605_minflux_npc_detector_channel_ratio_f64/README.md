# BioImage Archive S-BIAD3605: 3-D MINFLUX NPC final-iteration detector channel ratio (float64)

This recipe collects per-localization MINFLUX photon-channel ratios from Zhang
et al., *Hydrophobic interactions of FG-nucleoporins are required for dilating
nuclear membrane pores into selective transport channels after mitosis*
(bioRxiv 10.1101/2025.09.08.674396). The data are BioImage Archive study
[S-BIAD3605](https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD3605)
(DOI 10.6019/S-BIAD3605, released 2026-06-14) under **CC BY 4.0**: the study
attribute `License: CC BY 4.0` in `S-BIAD3605.json` links to
`https://creativecommons.org/licenses/by/4.0/legalcode`.

## Material

An Abberior MINFLUX microscope localizes single Imager2-Atto655 DNA-PAINT
binding events on anti-Elys nanobody labelled nuclear pore complexes in fixed
HeLa Kyoto cells. Excitation is a 642 nm CW laser. Detection uses two
SPCM-AQRH-13 avalanche photodiodes, channel 1 at 650–685 nm and channel 2 at
685–760 nm.

Each localization runs an iterative scheme. Imspector exports one N x K
column-major array per diagnostic inside a 1x1 MATLAB struct `itr`. The
**detector channel ratio** `itr.dcr` is the fraction of an iteration's photons
that landed on channel 1. This recipe keeps the **final iteration**, itr index
9, for every localization the instrument flags valid (`vld == 1`).

The values are dimensionless doubles in [0, 1]. They are ratios of photon
counts of a few hundred, so they fall on a dense rational lattice with many
repeats (0.6, 2/3, 4/7, 5/8, ...). The probe of the Ctrl file found 1,624
distinct values out of 5,427, with only about 4% exactly representable as
float32.

Scope is every raw export in the study's `Files/File_list.json`, 44 files in
total:

| treatment | files | K (columns) | cell line / period |
|---|---|---|---|
| DMSO | 8 | 10 | CBB1289, Jan 2024 (1 file, 1 nM imager) + Jul 2024 |
| dTAG | 15 | 10 | CBB1289, Jul–Aug 2024 |
| Ctrl | 10 | 11 | CBB681, Feb–Mar 2024 |
| RanT24N | 11 | 11 | CBB681, Feb–Mar 2024 |

The files hold 4,381,698 localizations, from 5,427 to 378,304 per file (median
about 78,000). In the 11-column exports the first column is a placeholder
iteration with itr = -1 and NaN diagnostics. The last column is itr = 9 in
every file, which the recipe asserts for all localizations.

The two acquisition campaigns use the same instrument, protocol and export
schema. Their dcr distributions differ only slightly. In the realized output,
the per-file means are 0.592–0.604 for the 21 CBB681 files (Ctrl, RanT24N)
and 0.550–0.594 for the CBB1289 files (DMSO, dTAG), with one dTAG file at
0.664. This is the same quantity on the same lattice, not a different unit or
scale. (Small probe slices taken before the download had suggested a larger
shift; the full output does not show one.) Across all samples there are 22,172
distinct values, and 3.8% of values round-trip exactly through float32.

Excluded:
- `loc`, `lnc` and `ext` positions. The final-iteration `loc` is the same
  quantity type as the accepted `bia_sbiad608_minflux_kinesin_localization_xy_f64`.
- `cfr`, which is a constant sentinel at the final iteration.
- `efo`/`efc`: about 90% of `efo` values are float32-exact multiples of 500 Hz.
- `eco`/`ecc`, `tic`/`tim`, `sta`, the `gv*`/`eo*`/`lc*`/`dmz`/`fbg`
  diagnostics, and all earlier iterations.
- The 44 processed CSVs.

## Output

- One sample per raw export:
  `samples/<id>/minflux_npc_final_iteration_dcr_f64/<treatment>__<file stem>.f64`.
  Each sample holds the little-endian IEEE-754 float64 dcr values of the valid
  localizations, in file order.
- `index/<id>/samples.jsonl` has the standard fields plus provenance:
  treatment, source file, N, valid count, K, min/max, distinct count and
  sha256.
- `filtered/<id>/build_stats.json` holds per-file counts and any dropped
  files.

## Access and decoding

The raw files total 9.08 GB. They are never fetched whole; about 57 MB of
exact byte ranges is fetched instead.

- `discover.sh` runs `scripts/discover.py`, which only needs 4 KiB range reads.
  It walked the MAT v5 element chain of every file and pinned the following
  in `scripts/selection.tsv`:
  - file size and ETag
  - N and K
  - the 29 structural header fragments, with a SHA-256 over their
    concatenation. These cover the MAT header, the struct header with its
    field-name table, the 21 field headers and the 8 top-level variable
    headers, each up to its data start.
  - the offsets of the final-iteration `itr` and `dcr` columns and of `vld`
- `download.sh` validates the study JSON (accession, license, DOI, instrument)
  and `File_list.json` (44 files, sizes, treatments). For each file it then:
  - fetches the header fragments in one `curl --config` run and checks their
    SHA-256
  - re-walks the MAT chain from those fragments and requires the pinned
    offsets
  - fetches three bulk ranges: final `itr` (N int32), final `dcr` (N float64)
    and `vld` (N uint8). Each range must return HTTP 206 with the exact
    Content-Range, the pinned total size, the pinned ETag and the exact
    length.
  - checks the content: itr == 9 everywhere, vld in {0, 1}, and every valid
    dcr finite and within [0, 1]
  - records SHA-256s of the four local files in `.complete`
- `scripts/mat5.py` is a pure-stdlib MAT v5 tag walker. It handles 8-byte
  alignment, the small-element format, array flags, dims, names and struct
  field tables. It runs over a sparse reader that serves only the fetched
  ranges and fails on any read outside them.
- `scripts/schema.py` pins the schema: the 21 `itr` fields in order with their
  classes and ranks, the 8 top-level 1 x N variables, K in {10, 11}, and
  native data types only, so MATLAB type demotion is refused. Any
  `miCOMPRESSED` element is also refused.
- `build.sh` first runs `scripts/selftest.py`. The self-test writes synthetic
  K = 10 and K = 11 exports with small and normal name formats and checks
  extraction and sparse-vs-full equality. It also checks refusal of
  `miCOMPRESSED`, reordered fields, a demoted dcr type, reordered top-level
  variables and K = 12.

  The build then re-walks every file from its fetched headers, filters
  `vld == 1` and writes the samples.
- `verify.sh` (`scripts/verify_samples.py`) does not import the build code. It
  decodes the header fragments with its own tag reader, finds `dcr` and `vld`
  by name, checks that the element chain is contiguous up to the file size,
  and re-derives the offsets. It then:
  - re-filters vld and byte-compares every sample
  - checks every index field, the manifest totals and the acceptance floor
  - rejects degenerate series (fewer than 50 distinct values, or a range under
    0.05)

Parser validation during authoring (2026-12-19):
- The 12,104,184-byte Ctrl file `20240302_..._14M-01_..._FLUX_01.mat` was
  downloaded in full. Its local walk matched the remote range walk: same
  fragments, same fragment SHA-256 and same offsets.
- The range-fetched `dcr`, `vld` and `itr` bytes were byte-identical to the
  full-file bytes, and the independent `derive()` agreed. dcr column SHA-256:
  `43cee563…3f1de8`, 5,427 values, all valid.
- All 44 files were walked remotely without a schema deviation.

## Scripts

- `discover.sh`: metadata-only resolution of `scripts/selection.tsv`, kept as
  documentation.
- `download.sh`: range fetch and validation into `downloads/<id>/`. Logs go to
  `logs/<id>/download.latest.log`.
- `build.sh`: the self-test, then the samples, index and stats.
- `verify.sh`: the independent re-derivation.
