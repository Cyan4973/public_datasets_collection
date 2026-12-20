# SuiteSparse Chemical-Process Flowsheet Jacobian Values (float64)

Stored nonzero entries (plus explicit stored zeros) of the equation-based chemical-process
flowsheet simulation Jacobians in the [SuiteSparse Matrix Collection](https://sparse.tamu.edu/),
kind `chemical process simulation problem`. Each kept matrix, or each kept member Jacobian of a
Newton sequence, becomes one raw little-endian IEEE-754 binary64 sample.

| series | SuiteSparse group / simulator | pinned records | notes |
| --- | --- | --- | --- |
| `grund_bayer_flowsheet_jacobian_values_f64` | Grund (Bayer AG flowsheets, F. Grund, WIAS Berlin) | b2_ss, b_dyn, bayer01..10 | b2_ss and b_dyn excluded (float32-precision) |
| `zitney_cray_flowsheet_jacobian_values_f64` | Zitney (S. Zitney, Cray Research) | extr1, hydr1, radfr1, rdist1, rdist2, rdist3a, extr1b A_01..44, hydr1c A_01..76 | sequence members are separate records |
| `vanvelzen_ethylene_plant_jacobian_values_f64` | VanVelzen (N. van Velzen, VORtech; ethylene plant) | std1_Jac2, std1_Jac3, Zd_Jac2, Zd_Jac3, Zd_Jac6 | about 8M values, the bulk of the bytes |

Realized (full build, 2026-12-20): 97 samples, 10,346,166 values, 82,769,328 bytes.

| series | samples | values | bytes |
| --- | ---: | ---: | ---: |
| grund_bayer | 10 (bayer01..10) | 783,697 | 6,269,576 |
| zitney_cray | 82 (6 singles + 29 extr1b + 47 hydr1c members) | 1,586,922 | 12,695,376 |
| vanvelzen_ethylene_plant | 5 | 7,975,547 | 63,804,376 |

Measurement type: `chemical_process_jacobian_matrix`. Archive collection:
`suitesparse_matrix_collection`. The same archive already supplies three accepted families:
`suitesparse_parsec_dft_hamiltonian_values_f64`, `suitesparse_sandia_xyce_circuit_jacobian_values_f64`
and `suitesparse_tsopf_power_network_kkt_values_f64`. This recipe takes a different problem kind and
different contributors.

## License

<https://sparse.tamu.edu/about>: "This website software (except for ssget) is under the MIT License.
The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this sentence. It
also fetches the three group pages and checks that each carries its technical description and no
research-only, non-commercial, no-redistribution or all-rights-reserved wording. That clause is
what blocked the Schenk_* groups; see `attempts/` for `suitesparse_semiconductor_device_jacobian_values_f64`.
The manifest carries the citation, the contributor credits and the CC BY modification statement.

## Scope decisions

- **Excluded upfront** (not downloaded):
  - HB `impcol_*`/`west*` and Bai `bwm*`: they overlap the downstream NIST Matrix Market family.
  - VanVelzen `*_db`: diagonal-block extracts of the kept Jacobians.
  - The whole Mallya group (`lhr*`, `lhr*c`). An earlier draft pinned the ten original lhr matrices
    as a fourth series. After the full build it kept lhr17, lhr07 and lhr01: lhr02/34/71 are
    float32-precision, and lhr04/10/11/14 are 0.70-1.00 value-contained in a larger lhr. The
    Strict v2 gate then flagged that series as a corpus clone of local
    `robomimic_v15_mujoco_sim_states_f64:can_states_f64` (fdist 0.084, d_bf 0.047, c_top3 0.076,
    all under their thresholds), so the group was removed rather than cherry-picked to pass.
  - Grund `b1_ss`, `d_ss`, `d_dyn`, `d_dyn1`: 15 to 238 stored entries each.
- **Symmetry / type**: all 25 pinned matrices are `coordinate real general` (unsymmetric real; the
  ssstats numeric symmetry is at most 0.0016). Build and verify reject symmetric, pattern and
  complex banners, so no triangle expansion is ever needed.
- **Explicit stored zeros**: kept as 0.0 in their file position, as stored, in both build and
  verify. Build asserts stored entries minus zeros = listed nnz. Grund bayer03..10 are 26-48%
  zeros (bayer03 is the maximum at 48%). The fill check (top value < 80%) still holds. Sequence
  members (`<seq>_A_<kk>.mtx`) contain no zeros in the source: SuiteSparse keeps their zero
  patterns in separate `Zeros_<kk>` pattern files, which are not numeric. Build asserts that the
  members carry no zeros.
- **Sequence top-level file**: `extr1b.mtx` / `hydr1c.mtx` equals A_01 plus Zeros_01. Build and
  verify check that its nonzero entries equal A_01 entry by entry. The file is not emitted, so A_01
  is not counted twice.

## Rules (pinned order, build and verify implement each independently)

1. **Precision**: exclude a record when at least 50% of its non-trivial values (nonzero, |x| != 1)
   equal the binary64 decoding of the shortest decimal that round-trips float32(x). Such values are
   float32-precision data, and storing them as float64 would be gratuitous widening (screener
   rule 5).
   - Realized exclusions: b2_ss and b_dyn (all tokens at most 7 digits, share 1.00).
   - Every kept record is at or below 0.26 (bayer10); all others are at or below 0.08.
2. **Identical**: drop a record whose `<d` stream is byte-identical to an earlier kept record.
   Realized: nothing dropped.
3. **Containment**: drop a record when at least 50% of its *nonzero* values, as a multiset of
   binary64 bit patterns, are contained in the nonzero-value multiset of one earlier kept record of
   the same group.
   - Explicit zeros are left out of this rule only; they stay in the samples. A shared structural
     zero is not a duplicated value. With zeros counted, the 45%-zero bayer09 scored 0.66 against
     bayer04 (and was dropped in the first build), although only 0.38 of its nonzero values occur in
     bayer04 and its same-position agreement is 0.19.
   - The rule uses multisets, not positions, so permuted copies are also caught.
   - The 50% threshold is stricter than the 80% same-position rule of the Sandia recipe, so every
     kept sequence member contributes mostly new values.

Realized decisions (full build; per-record detail in `filtered/<id>/ingest_stats.json`):

- 143 records decoded: 97 kept, 46 dropped (2 precision, 44 containment).
- Grund: all ten bayer matrices are kept. The highest containments are bayer02 in bayer01 (0.386)
  and bayer09 in bayer04 (0.384).
- extr1b keeps 29 of 44 members:
  - A_01 is 0.53 contained in extr1.
  - A_09..A_16 are 0.85-1.00 copies of A_08 (the converged iterations).
  - A_23, 28, 33, 36, 39 and 44 are 0.60-0.71 contained in their predecessor.
- hydr1c keeps 47 of 76 members:
  - A_01 is 0.55 contained in hydr1.
  - 28 more members are 0.62-0.84 contained in a recent kept member.
- The six Zitney single matrices are all kept.
- VanVelzen: all five are kept. The highest containment is 0.035 (std1_Jac3 in std1_Jac2). The
  successive solver iterations share their sparsity pattern but not their values (screener note 2).

## Conversion

Every value token is decoded with `float()` to binary64. Build asserts each token equals the
shortest-repr, `%.16g` or `%.17g` rendering of the decoded double, so the decode is exact. Values of
one record are written in file order (Matrix Market column-major, strictly increasing, which build
asserts) as `<suitesparse_id>_<name>.f64` or `<suitesparse_id>_<seq>_A_<kk>.f64`. There is no
scaling, rounding, reordering, symmetrization or zero padding.

## Scripts

- `download.sh`: selftest, then the license and group-page checks. It then fetches the 25
  tarballs (resumable curl, stall-based abort, `-L` through the 301 redirect to the R2 mirror). It
  checks each tarball's pinned size and R2 ETag, its member list (sequences: exactly the pinned
  `A_<kk>` set), the banner, the `% name:`, `% id:` and `% kind:` headers and the size line, then
  writes `SHA256SUMS.observed`. Total: 111,878,711 bytes of tarballs plus about 90 kB of pages. (The
  driver's first download run also fetched the 10 Mallya tarballs and their group page, 28.7 MB, which
  were deleted after Mallya was removed.)
- `build.sh`: works from local files only. It runs selftest, check-download, then `chem_mtx.py
  build` to write the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent decode through a text-mode/struct path, plus independent rule
  implementations (a Decimal/`array('f')` float32 test and Counter multiset containment). It then
  checks the index, the sample SHA-256s, the per-series manifest totals, fill, distinct counts,
  mixed signs and pairwise-distinct hashes.
- `scripts/chem_mtx.py selftest`: synthetic single and sequence tarballs. It checks exact decode,
  explicit-zero handling, the sequence top-level = A_01 check, agreement of the two
  implementations of each rule, and the rejection of bad order, bounds, NaN/inf, nnz mismatch,
  non-round-tripping tokens, symmetric/pattern/complex banners, wrong name/id/kind headers and
  wrong counts.

## Known limitations

- Sample sizes are very uneven: VanVelzen records hold 1.2-1.9M values, while Zitney sequence
  members hold 9-24k values.
- Within the Zitney sequences, kept members may still share up to 50% of their values with an
  earlier member (successive Newton iterations of one model).
- Strict v2 (`zlsim.py gate`, full build, 2026-12-20): **STRONG**. No redundant series, no
  sibling clones, no fill warnings.
  - Grund: nearest is tr_train `pglib_opf_bus_f64_interleaved` at fdist 0.354. Its own gap is -7.9%.
  - Zitney: nearest is Sandia `xyce_seq2003` at fdist 0.109. That is under the 0.15 bound, but d_bf
    0.14 and c_top3 0.17 are above theirs (0.05 and 0.10), so it is not a clone. Its own gap is
    -2.7%. This is the closest call.
  - VanVelzen: nearest is tr_ood `branch_power_flow_f64` at fdist 0.152 (d_bf 0.084, c_top3 0.147).
    Its own gap is -10.8%.
  - Advisory interleave warning on Grund (lag 2, ratio 0.27). The samples are single stored-value
    columns, not interleaved tuples. The lag-2 correlation presumably comes from the column-major
    entry order of the Bayer flowsheet matrices (repeating coefficient patterns within a column).
    This explanation was not verified.
