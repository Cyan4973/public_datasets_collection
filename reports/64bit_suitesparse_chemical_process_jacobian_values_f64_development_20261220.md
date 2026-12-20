# SuiteSparse chemical-process flowsheet Jacobian values float64 development

## Outcome

I accepted `suitesparse_chemical_process_jacobian_values_f64` with no repair cycle used. It holds the stored entries of the equation-based chemical-process flowsheet simulation Jacobians in the SuiteSparse Matrix Collection (kind `chemical process simulation problem[ sequence]`). There are three primary float64 series, one per contributing simulator:

- `grund_bayer_flowsheet_jacobian_values_f64`: Bayer AG flowsheets, submitted by F. Grund (WIAS Berlin). Records bayer01..bayer10.
- `zitney_cray_flowsheet_jacobian_values_f64`: Cray Research separation and hydrocarbon models (S. Zitney). It has the single matrices extr1, hydr1, radfr1, rdist1, rdist2 and rdist3a, plus the kept member Jacobians of the extr1b and hydr1c Newton sequences.
- `vanvelzen_ethylene_plant_jacobian_values_f64`: the VORtech ethylene-plant nonlinear solver (N. van Velzen). Records std1_Jac2, std1_Jac3, Zd_Jac2, Zd_Jac3 and Zd_Jac6.

This is new content in a modality the corpus already has (sparse-matrix stored values). The SuiteSparse PARSEC, TSOPF and Sandia families come from the same archive, and the downstream NIST family holds BCSSTK FEM matrices. Chemical-process flowsheet Jacobians are a different generation process. Strict v2 places all three series away from every wired family, with verdict STRONG.

## Source and rights

- **Source:** SuiteSparse Matrix Collection, groups Grund, Zitney and VanVelzen. Tarballs come from `https://sparse.tamu.edu/MM/<Group>/<name>.tar.gz`, which 301-redirects to the collection's R2 bucket.
- **Population:** `ssstats.csv` (31-Oct-2023) lists 70 matrices of this kind, which I re-checked. The recipe pins 25 of them: all 8 Zitney matrices, the 5 non-`_db` VanVelzen matrices and 12 of the 16 Grund matrices.
- **Excluded upfront:**
  - VanVelzen `*_db`: diagonal-block extracts of the kept Jacobians.
  - Grund b1_ss, d_ss, d_dyn and d_dyn1: 15 to 238 entries each.
  - HB impcol/west and Bai bwm: tiny, and from the Harwell-Boeing/NIST lineage.
  - Mallya: an earlier build of this recipe produced a Strict v2 clone of `robomimic_v15_mujoco_sim_states_f64:can_states_f64`.
- **Download:** 25 tarballs, 111,878,711 bytes. Each one's exact size and R2 ETag are pinned, and the observed SHA-256s go to `SHA256SUMS.observed`.
- **License:** CC BY 4.0. https://sparse.tamu.edu/about says "The matrices themselves are under the CC-BY 4.0 License" and permits modification as long as the changes are stated.
- **Attribution:** the manifest carries the Davis & Hu (2011) and Kolodziej et al. (2019) citations, the per-group contributor credits and a modification statement.
- **Group pages:** all three carry only technical contributor e-mails. None has research-only, non-commercial or no-redistribution wording, unlike the blocked Schenk groups.

## Shape and conversion

- **Natural record:** one `.mtx` matrix, or one `<seq>_A_<kk>.mtx` member of a Newton sequence, is one sample. The sample holds every stored entry value in Matrix Market column-major file order.
- **Decoding:** each value token goes through `float()` to binary64 and is written little-endian. Build asserts that every token re-renders exactly (repr, `%.16g` or `%.17g`).
- **Explicit stored zeros:** kept as stored, in line with the TSOPF and Sandia ASIC policy. Grund bayer03..10 are 26-48% zeros; the top value never reaches 80%.
- **Sequences:** members store no zeros in the source, and build asserts this. Each sequence's top-level `.mtx` is checked to equal A_01 and is not emitted.
- **Not emitted:** row and column indices, headers, RHS `_b.mtx` members and the Zeros/S pattern members.
- **Rules:** applied in pinned order and implemented independently in build and verify.
  1. Float32 precision: exclude a record when ≥ 0.50 of its non-trivial values are float32-precision. This dropped b2_ss and b_dyn, both at share 1.00.
  2. Identical streams: drop byte-identical value streams. This dropped none.
  3. Containment: drop a record when ≥ 0.50 of its nonzero-value multiset is contained in an earlier kept record of the same group. This dropped 44 records: extr1b_A_01, hydr1c_A_01, extr1b A_09..A_16, and 34 further successive-iteration members.

## Accepted output

| series | samples | values | bytes | median values | aggregate SHA-256 |
|---|---|---|---|---|---|
| grund_bayer_flowsheet_jacobian_values_f64 | 10 | 783,697 | 6,269,576 | 56,196 | `15cf384453bfbfbd1f95d762c39659ea8c9094a341b119937d031f13ac10b717` |
| zitney_cray_flowsheet_jacobian_values_f64 | 82 (6 singles + 29 extr1b + 47 hydr1c) | 1,586,922 | 12,695,376 | 19,503 | `72d7d0d70c5aaa3d4e64d024e864e2be7b7fca26ba3bba1ebccd549979299cf9` |
| vanvelzen_ethylene_plant_jacobian_values_f64 | 5 | 7,975,547 | 63,804,376 | 1,642,833 | `7f1bde9c7a2e6f9f4874b41a0a58fd264f37c14e7e61eed20da676ef97e2f01e` |
| total | 97 | 10,346,166 | 82,769,328 | 19,510 | |

- **Sample sizes:** 9,052 values (smallest extr1b member) to 1,916,152 values (Zd_Jac3).
- **Distinct values per sample:** Grund 3,833-118,176; Zitney 3,704-94,104; VanVelzen 1.01M-1.60M.
- **Top-value fill:** Grund ≤ 0.48 (the explicit zeros of bayer03), Zitney ≤ 0.21, VanVelzen ≤ 0.01.
- **Value ranges:** Grund -1.9e12..6.5e9, Zitney -2.4e6..1e6, VanVelzen -2.8e11..8.9e11.
- **Float32-precision share of kept records:** ≤ 0.26 (bayer10, from exact constants such as 0.01). All other kept records are ≤ 0.08.

## Judge checks

1. **Gate:** `gate.py` passes with no warnings: 97 samples, median 19,510 values, widths [64].
2. **Verify:** I ran `verify.sh` myself (verify_ok, 46.6 s). It re-derived all 143 records and both drop rules independently, and matched every per-sample and aggregate SHA-256. `build.sh` uses only local files.
3. **Independent decode:** my own tarfile + `float()` + `struct` decoder in `/tmp` reproduces radfr1, hydr1c_A_36, bayer03 and Zd_Jac6 byte for byte. All four carry the `coordinate real general` banner and the expected name, id and kind headers.
4. **Bytes:**
   - I inspected 14 samples with `struct`. Bit patterns are LE IEEE-754 binary64, signs are mixed, and magnitudes span many decades.
   - Zitney tokens carry 11-13 significant digits and the others 15-17. float32 cannot hold them, so float64 is the honest width.
   - The repeated constants (±1 incidence coefficients, ±0.01 and ±1e-05 parameters) are natural structure of flowsheet Jacobians.
5. **Interleave advisory (Grund, lag 2):** this is a verified false positive. In bayer01, 27,631 of 57,735 columns hold exactly 2 entries, typically a pair such as -1 / -1.000000000000002e-05. Column lengths vary (1, 2, 3, 7, 9, ...), so the column-major stream repeats with period 2, but the series is one scalar quantity. De-interleaving does not apply.
6. **Near-duplicates:**
   - No kept consecutive sequence pair reaches 50% exact multiset containment.
   - At 6 significant digits, only 4 of 46 consecutive kept hydr1c pairs reach ≥ 0.50; the worst is A_09 vs A_08 at 0.85.
   - Conditional zstd: hydr1c_A_09 still adds 57% of its own size after A_08. bayer07 adds 69% after bayer05, and bayer08 adds 101% after bayer06.
   - VanVelzen iterations share only 2.2-3.5% of their exact values, so they are distinct solver states.
7. **Rights:** I read the CC BY sentence in the downloaded about page and the full Grund and VanVelzen group descriptions, and checked the Zitney page for restrictive wording. None carries a restriction. The scripts contain no credentials, and no personal data is emitted.
8. **Novelty:**
   - `novelty.py --terms` finds nothing comparable outside this candidate, locally or downstream.
   - `--type` and `--instrument` find 0 matches. `--archive` finds only PARSEC, TSOPF and Sandia (different groups and quantities).
   - `novelty.py --url` still crashes ("Invalid IPv6 URL") on another recipe's URL. I grepped manifests by hand: only those three recipes use `sparse.tamu.edu`.
   - The downstream sparse-matrix family is NIST BCSSTK FEM.
9. **Strict v2:** STRONG.

   | series | best_bf | gap | nearest family | fdist | d_bf | c_top3 | clone |
   |---|---|---|---|---|---|---|---|
   | Grund | 5.28 | -7.9% | pglib_opf_bus | 0.354 | — | — | no |
   | Zitney | 2.24 | -2.7% | Sandia xyce_seq2003 | 0.109 | 0.14 | 0.17 | no (closest call) |
   | VanVelzen | 1.34 | -10.8% | branch_power_flow | 0.152 | 0.084 | 0.147 | no |

   No redundant series, sibling clones or fill warnings.
10. **Sample count:** VanVelzen's 5 samples are its entire population (multi-MB each), as in the TSOPF and Sandia ASIC precedents. Grund exhausts the materially sized Bayer matrices, and Zitney has 82 samples.
11. **Documentation notes:**
    - The README calls its lag-2 explanation unverified. My column-count check above confirms it.
    - The manifest's Grund magnitude range ("roughly 1e-10 to 1e12") describes the bulk of the values. A few values reach down to about 1e-256.
