# TUM VTC5A check-up cell terminal voltage (float64)

Measured terminal voltage `U` (V) of Sony/Murata US18650VTC5A 18650 Li-ion
cells during the standardised check-up procedure of the TUM degradation
study. The procedure runs capacity tests, pulse tests and rests at a fixed
20 °C chamber temperature. Only the dynamic-ageing campaign (`CU_Dynamic`) is
collected. Each sample is one check-up MAT file (one cell × one check-up
number), and its `Dataset.U` column is emitted verbatim as little-endian
float64.

- Source: Wildfeuer, Karger, Aygül, Wassiliadis, Jossen, Lienkamp (2023),
  *Experimental degradation study of a commercial lithium-ion battery*,
  J. Power Sources 560:232498, doi:10.1016/j.jpowsour.2022.232498. Data:
  mediaTUM doi:10.14459/2023MP1713382, with a description-only update in
  mediaTUM 1734374.
- Download host: the BSEBench Hugging Face raw mirror
  `bsebench-org/tum-wildfeuer-vtc5a-aging-2023-raw`, pinned at git revision
  `45f98f1a2b38b304db6348fb510249b6d0c8590d`. The mirror re-hosts the
  mediaTUM files unmodified. The original dataserv endpoint is an rsync/FTP
  login (with a publicly documented password), not anonymous HTTP.
- License: CC BY 4.0. The evidence is the upstream `Readme.txt` shipped in
  the mirror (sha256-pinned): "The data is published under the CC BY 4.0
  license. The data can be freely used according to the license conditions
  as long as the original publication in which the corresponding experiments
  are presented is cited." Cite the paper and the DOI above.

## Scope

All 198 `.mat` files in `CU_Dynamic/CU000` … `CU011` cover 37 cells and
379,202,316 source bytes. Realized primary output: 198 samples, 11,710,633
float64 values, 93,685,064 bytes (47,703–76,793 values per file, median
59,837; global U range 2.4938–4.2427 V; largest single-value fill 10.9%).

- **Excluded:** the one file in `CU_Dynamic/failed and incomplete/`.
- **Not fetched:**
  - `CU_Calendar` and `CU_Cyclic`. They use the same procedure, but leaving
    them out keeps the pull bounded.
  - All `CYC_*` ageing-cycle files, which follow a different procedure.
- **Repeated check-up:** `CU002` holds a repeat (`002b`, with its own
  measurement number) for cells 309, 310, 311 and 313. Both are kept as
  separate measurements.

## Decode

`scripts/tum_cu_mat.py` is a pure-stdlib MAT v5 reader:

- 128-byte header, then miCOMPRESSED elements inflated with zlib.
- miMATRIX walk with the packed small-element form and 8-byte padding.
- Struct field-name-length parsing.
- Cell arrays and mxOPAQUE MCOS objects are skipped.

It takes `Dataset.U` (mxDOUBLE / miDOUBLE, N × 1) and copies the bytes
unchanged. It is self-tested on synthetic MAT files before every download and
build.

## Validation (download preflight, build and verify)

- **Source identity:** each file's size and SHA-256 must match
  `selection.tsv`, the HF LFS oid and the upstream `checksums.sha256` (whose
  backslash paths are normalised).
- **Coverage:** the tree listing must show that every `CU_Dynamic` file is
  either selected or excluded.
- **U content:**
  - U must be present, finite and within 2.0–4.5 V.
  - U, I and Time must have equal row counts.
  - At least 1,000 rows and 500 distinct values per file.
  - No single value may fill 80% or more of a file.
- **Output checks:** verify re-decodes every source, compares the bytes,
  re-derives the index and summary, recomputes min/max from the stored f64,
  and checks the manifest totals.

## Notes

- Values lie on a per-tester-channel affine ADC lattice. The step is about
  0.00019075 V and differs slightly between channels (calibration; realized
  range 0.0001906301–0.0001908373 V over 20 distinct steps, max lattice-integer
  deviation 4.8e-7). No value is float32-representable. This is
  one regime; `lattice_step_v` is recorded per sample.
- Nearest local family: `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64`
  (same mirror org, battery voltage). Kollmeyer uses a different tester, a
  5-decimal rounded export and a drive-cycle waveform, while this one is a
  check-up waveform on a 15-significant-digit lattice.
- Strict v2 (`zlsim.py gate`, build phase): verdict STRONG, no clone, no fill
  or interleave warning (mode share 6.3%). Own depth-3 best ratio 58.4
  (top op `zl.tokenize_numeric_sorted`), production gap +16.7%. The nearest
  feature neighbour is `clickbench_userid` (fdist 0.54). Kollmeyer (local and
  its downstream OOD wiring) is at fdist 0.63, d_bf 1.25 (best ratio 16.7), so
  it is clearly not a compression-equivalent family.
