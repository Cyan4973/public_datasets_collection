# TUM VTC5A check-up cell terminal voltage float64 development

## Outcome

Accepted `bsebench_tum_vtc5a_checkup_cell_voltage_lattice_f64` from the TUM experimental degradation study of a commercial lithium-ion battery (Wildfeuer et al. 2023).

The material is cycler-measured cell terminal voltage `U` (V) of Sony/Murata US18650VTC5A 18650 cells. It covers every check-up of the dynamic-ageing campaign (`CU_Dynamic`): capacity tests, pulse tests and rests at a fixed 20 °C.

This family is distinct from the accepted `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64`, which comes from the same mirror org and measures the same physical quantity, but differs in three ways:
- **Tester:** different tester and export. Kollmeyer is rounded to 5 decimals; this one is a per-channel affine ADC lattice printed to 15 significant digits.
- **Waveform:** check-up procedure here, dynamic drive cycles there.
- **Compression:** Strict v2 shows a very different regime (depth-3 best ratio 58.4 versus 16.7; fdist 0.63).

## Source and rights

- **Publisher of record:** Technical University of Munich, mediaTUM record 1713382, doi:10.14459/2023MP1713382. A description-only update is in mediaTUM 1734374.
- **Paper:** Wildfeuer, Karger, Aygül, Wassiliadis, Jossen, Lienkamp (2023), J. Power Sources 560:232498, doi:10.1016/j.jpowsour.2022.232498.
- **Download host:** the BSEBench Hugging Face raw mirror `bsebench-org/tum-wildfeuer-vtc5a-aging-2023-raw`, pinned at git revision `45f98f1a2b38b304db6348fb510249b6d0c8590d`.
- **Why a mirror:** the mediaTUM dataserv endpoint is an rsync/FTP login, not anonymous HTTP.
- **Pinning:** every MAT file is pinned by size and SHA-256. Each hash equals the HF LFS oid and the upstream TUM `checksums.sha256` entry.
- **License:** CC BY 4.0.
  - The upstream `Data_publication/Readme.txt` states: "The data is published under the CC BY 4.0 license. The data can be freely used according to the license conditions as long as the original publication in which the corresponding experiments are presented is cited."
  - Its SHA-256 matches the publisher's own checksum list.
  - `Readme_update.txt` repeats the grant and states that the experimental data is unchanged.
  - The mirror card records the mediaTUM rights statement `by, http://creativecommons.org/licenses/by/4.0`.

## Shape and conversion

- **Natural record:** one check-up MAT file, i.e. one cell × one check-up number. A sample is that file's complete `Dataset.U` column in logging order.
- **Decode:** a pure-stdlib MAT v5 parser (`scripts/tum_cu_mat.py`) inflates the miCOMPRESSED element and walks the 1×1 struct `Dataset`, skipping cell arrays and class-17 MCOS objects.
  - It requires `U` to be an mxDOUBLE/miDOUBLE N×1 array.
  - It copies the little-endian float64 words verbatim: no rounding, resampling or re-quantisation.
- **Fatal checks, in download preflight, build and verify:**
  - U finite and within 2.0–4.5 V.
  - U, I and Time row counts equal.
  - At least 1,000 rows and 500 distinct values per file.
  - No single value at 80% or more.
- **Not emitted:** current, Ah/Wh counters, temperature, resistances, time axes and DateTime.
- **Excluded:** the single file in `CU_Dynamic/failed and incomplete/`.
- **Not fetched:** CU_Calendar, CU_Cyclic (same procedure, other ageing domains) and all CYC_* cycling files (different procedure).
- **Repeated check-ups:** CU002 holds `002b` repeats for cells 309, 310, 311 and 313, each with its own measurement number. They are kept as separate measurements.

## Accepted output

- Source files selected: 198 of 199 in CU_Dynamic (1 excluded), 379,202,316 source bytes
- Cells: 37
- Samples per check-up folder: CU000 30, CU001 37, CU002 30, CU003 26, CU004 11, CU005–CU008 10 each, CU009–CU011 8 each
- Primary samples: 198
- Primary values: 11,710,633
- Primary bytes: 93,685,064 (little-endian IEEE-754 float64)
- Values per sample: minimum 47,703, median 59,837, maximum 76,793
- Global U range: 2.49378033654432–4.24271297196861 V
- Distinct values per file: 4,740–5,897; largest single-value share 10.9%
- Lattice steps: 20 tester-channel calibrations, 0.0001906301–0.0001908373 V; maximum lattice-integer deviation 4.81e-7
- Float32-exact values: 0
- Strict v2: STRONG
  - Nearest neighbour `tr_train:clickbench_userid`, fdist 0.542.
  - Own depth-3 best ratio 58.39 (top op `zl.tokenize_numeric_sorted`), production gap +16.66%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **Verify:** I re-ran `verify.sh` myself and it passes: all 198 sources re-decoded and byte-compared, index and summary re-derived, manifest totals and the pinned value total matched. The download log shows selftest ok, mirror tree coverage 198 + 1 = 199, upstream checksums ok, and preflight ok. `build.sh` does no network I/O.
- **Independent decode:** I wrote a MAT v5 walk that shares no code with the recipe, for CU003_BW-VTC-308_4926.
  - The struct has 19 fields, and U is mxDOUBLE/miDOUBLE 59,556×1.
  - The output is byte-identical to the emitted sample.
  - U falls under discharge current, rises under charge and is flat at rest.
  - Logging intervals are mostly 20 ms (pulse tests), plus 5 s and 10 s (capacity tests).
- **Bytes:** inspected 7 samples across CU000–CU011.
  - Exponents are only 1024/1025, all values positive.
  - Mostly 15 significant decimal digits; low 28 mantissa bits never zero; 0 float32-exact values, so float64 is the honest native width.
  - Every file is one complete 20.5–24.0 h check-up reaching both the ~2.5 V and ≥4.20 V limits.
- **Duplicates:**
  - The 002 and 002b pairs differ in length and have 0–15% aligned-equal values. Cell 309's repeat is on a different channel lattice.
  - A scan of high-entropy 32-value windows found at most 2 shared windows per file pair, so no verbatim copied segments.
- **Rights:**
  - Readme.txt states CC BY 4.0, and its hash matches the TUM-authored `checksums.sha256`.
  - mediaTUM returned HTTP 429 and DataCite has an empty rightsList, so the in-package publisher readme is the evidence, and it is explicit.
  - No credentials or personal data in the recipe.
- **Novelty:**
  - Term search finds no registry or downstream match for VTC5A, Wildfeuer, 1713382 or mediaTUM. `novelty.py --url` crashes on an unrelated malformed recipe URL, so the URL check was done by hand-grep.
  - Battery voltage at float64 already exists (Kollmeyer, locally and as downstream `cell_terminal_voltage_f64`), so this is labelled `new_content_same_modality`. Strict v2 confirms it is compression-distinct.
- **Nit, not blocking:** README.md still says "mxOPAQUE" in its Decode section, while the manifest says "class-17".
