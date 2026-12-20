# SuiteSparse Goodwin Finite-Element Navier-Stokes Matrix Values (float64)

This recipe collects the stored entries of the ten 2018 `Goodwin_<NNN>` matrices from the
[SuiteSparse Matrix Collection](https://sparse.tamu.edu/Goodwin), group Goodwin (Ralph Goodwin,
UIUC). They are finite-element discretizations of the Navier-Stokes and similar transport equations
on one geometry at ten mesh resolutions, with orders from 1,182 (Goodwin_010) to 178,437
(Goodwin_127). Each matrix becomes one raw little-endian IEEE-754 binary64 sample in one primary
series, `goodwin_fem_navier_stokes_matrix_values_f64`.

Expected scope: 10 samples, 13,076,206 values, 104,609,648 bytes. Goodwin_127 alone holds 5.78M
values (46 MB) and stays one sample, per the collect-not-prepare rule.

- Measurement type: `fem_cfd_newton_matrix`.
- Archive collection: `suitesparse_matrix_collection`.
- The same archive already supplies the accepted families `suitesparse_parsec_dft_hamiltonian_values_f64`,
  `suitesparse_sandia_xyce_circuit_jacobian_values_f64`, `suitesparse_tsopf_power_network_kkt_values_f64`
  and `suitesparse_chemical_process_jacobian_values_f64`.
- None of those families comes from finite-element CFD, and none comes from this contributor.
- The 2018 matrices postdate the NIST Matrix Market, so `nist_matrix_market_sparse_matrices` cannot
  contain them.

## License

<https://sparse.tamu.edu/about> states: "This website software (except for ssget) is under the MIT
License. The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this
sentence.

It also fetches the Goodwin group page and checks two things:

- the page carries its technical description;
- it has no research-only, non-commercial, no-redistribution or all-rights-reserved wording. That
  clause is what blocked the Schenk_* groups.

The manifest carries the citation, the contributor credit and the CC BY modification statement.

## Scope decisions

- **Pinned:** Goodwin_010, 013, 017, 023, 030, 040, 054, 071, 095 and 127 (ids 2817-2826).
  - All ten carry the banner `coordinate real general` and the kind `computational fluid dynamics`.
  - The ssstats nnz equals the stored entries for each one, so none has explicit zeros.
- **Not pinned:** the two 1995 matrices of the group.
  - `goodwin` (id 446) is float32-precision. All 324,784 entries are decimals of at most 4
    significant digits (`-.1972`, `1.385`), so the float32 share is 1.00 on the full matrix and it
    fails rule 1.
  - `rim` (id 447) has 16-digit mantissas (float32 share 0.0006 on a 34,557-entry prefix), but it is
    a single matrix in a clearly different compression regime. The 1995 matrices compress about 2x
    with zlib; the mesh family compresses 23-32x. Adding it would make the series a one-sample
    mixture (screener note 3).

## Rules (build and verify implement each independently)

Rule order is largest matrix first, so every coarser mesh is tested against every finer kept mesh.

1. **Precision:** exclude a matrix when at least 50% of its non-trivial values (nonzero, |x| != 1)
   equal the binary64 decoding of the shortest decimal that round-trips float32(x).
2. **Identical:** drop a matrix whose `<d` stream is byte-identical to a larger kept one.
3. **Containment:** drop a matrix when at least 50% of its nonzero values, taken as a multiset of
   binary64 bit patterns, are contained in the multiset of one larger kept matrix. This catches
   nested refinements, as with the Hollinger horizons in the rejected economic candidate. It is
   stricter than the screener's suggested 0.95.

Realized results (build of 2026-12-20, all ten full matrices):

| matrix | values | distinct | float32 share | top share (1/36) | zlib -6 | max containment |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Goodwin_010 | 32,282 | 529 | 0.0187 | 0.0124 | 24.0x | 0.164 (in 040) |
| Goodwin_013 | 56,069 | 716 | 0.0182 | 0.0121 | 23.0x | 0.140 (in 040) |
| Goodwin_017 | 97,773 | 856 | 0.0178 | 0.0118 | 27.9x | 0.137 (in 040) |
| Goodwin_023 | 182,168 | 1,275 | 0.0175 | 0.0116 | 27.0x | 0.133 (in 040) |
| Goodwin_030 | 312,814 | 1,421 | 0.0173 | 0.0115 | 30.2x | 0.136 (in 040) |
| Goodwin_040 | 561,677 | 1,898 | 0.0171 | 0.0114 | 32.3x | 0.130 (in 095) |
| Goodwin_054 | 1,030,878 | 2,378 | 0.0170 | 0.0113 | 30.6x | 0.128 (in 071) |
| Goodwin_071 | 1,797,934 | 4,078 | 0.0168 | 0.0112 | 28.3x | 0.127 (in 095) |
| Goodwin_095 | 3,226,066 | 4,255 | 0.0168 | 0.0112 | 27.5x | 0.126 (in 127) |
| Goodwin_127 | 5,778,545 | 4,581 | 0.0168 | 0.0112 | 27.7x | - |

- **Containment:** the largest pairwise nonzero-value containment is 0.164 (Goodwin_010 in
  Goodwin_040). Every coarse mesh is about 0.13-0.16 contained in each finer one. The shared part is
  the mesh-independent element weights (1/36, ±0.05, -4/15, ...). The mesh-size-dependent
  coefficients differ between refinements. No matrix is dropped; all ten are kept.
- **Realized decisions:** build writes the decisions for all ten matrices, plus the pairwise table,
  to `filtered/<id>/ingest_stats.json`.

## Conversion

- Every value token is decoded with `float()` to binary64.
- Build asserts that each token has at most 17 significant digits. It also asserts that the token
  equals the decimal rendering of the decoded double at the token's own digit count, so the decode
  is exact.
- Values are written in file order: Matrix Market column-major, strictly increasing, which build
  asserts. Each sample is named `<suitesparse_id>_<name>.f64`.
- There is no scaling, rounding, reordering, symmetrization or zero padding.
- Index min/max are taken from the stored float64 values.

## Scripts

- `download.sh`:
  - runs the selftest, then the license and group-page checks;
  - fetches the 10 tarballs: resumable curl, stall-based abort, `-L` through the 301 redirect to
    the R2 mirror, no hard `--max-time`;
  - checks each tarball's pinned size and R2 ETag, its member list, its banner, its `% name:`,
    `% id:`, `% kind:`, `% date:` and `% author:` headers, and its size line;
  - writes `SHA256SUMS.observed`.

  Total: 67,077,312 bytes of tarballs plus about 43 kB of pages.
- `build.sh`: works from local files only. It runs the selftest, then check-download, then
  `goodwin_mtx.py build`.
- `verify.sh`:
  - re-decodes everything through an independent whole-member regex/Decimal/struct path;
  - re-implements the rules independently: a Decimal/`array('f')` float32 test and a sorted-merge
    multiset containment;
  - checks the samples byte for byte against that decode, then the index, the SHA-256 values,
    min/max, the manifest totals, fill, distinct counts, mixed signs and pairwise-distinct hashes.
- `scripts/goodwin_mtx.py selftest` runs on synthetic tarballs. It checks:
  - exact decode by both decoders;
  - multipart ETag computation;
  - agreement of the two implementations of each rule;
  - the rejection of: symmetric/pattern banners, a wrong kind or id, wrong size lines, count
    mismatches, bad order or bounds, explicit zeros, NaN, over-long tokens and extra tar members.

## Strict v2 pre-check

`tools/autocollect/strict_v2.py gate` on the full ten-sample build (2026-12-20) returned verdict
**OK**: no redundant series, no sibling clones, no fill warnings.

- The nearest family is local `nyc_tlc_yellow_taxi_meter_fare_distance_f64:fare_amount_usd_f64`
  at fdist 0.349 (d_bf 1.62, c_top3 1.62), so it is not a clone.
- The nearest SuiteSparse family is `suitesparse_tsopf_power_network_kkt_values_f64:tsopf_rs_values_f64`
  at fdist 0.434 (d_bf 2.49).
- best_bf is 52.8x (top op `zl.tokenize_numeric_sorted`). The production geomean is 49.2x, a gap
  of -2.37%.
- Mode share is 0.012, so there is no fill warning.
- Advisory interleave note: lag 4, ratio 0.0126, which is small.

(The author-phase pre-check on the 7 probe matrices gave a similar picture: nearest fdist 0.414,
best_bf 54.7x.)

## Known limitations

- **One geometry family.** All ten samples come from one geometry refined across mesh sizes, so the
  matrices are statistically similar to one another. That is the point of one homogeneous family,
  but the effective diversity is lower than ten unrelated problems. Value overlap between
  refinements is only about 0.13-0.16.
- **Uneven sizes.** Goodwin_127 and Goodwin_095 hold 69% of the values.
- **Precision below full double.** Values are printed at 13 significant digits, below full binary64
  precision. float64 is still the honest container (float32 share about 0.017).
- **Ten samples.** That is the whole natural population of the 2018 family.
