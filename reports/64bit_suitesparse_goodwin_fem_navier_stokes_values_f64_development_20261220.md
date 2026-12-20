# SuiteSparse Goodwin finite-element Navier-Stokes matrix values float64 development

## Outcome

Accepted `suitesparse_goodwin_fem_navier_stokes_values_f64`. It contains all ten 2018 `Goodwin_<NNN>` matrices of the SuiteSparse Matrix Collection (group Goodwin, Ralph Goodwin, UIUC; ids 2817-2826). They are finite-element discretizations of the Navier-Stokes and similar transport equations on one geometry, at ten mesh resolutions of order 1,182 to 178,437. Each matrix becomes one native little-endian float64 sample.

This is the fifth SuiteSparse sparse-matrix-values family, after PARSEC, TSOPF, Sandia Xyce and chemical-process. It is the first from finite-element CFD and the first from this contributor. Its compression regime is clearly distinct. The values are low-cardinality and mesh-regular:
- 529-4,581 distinct values per matrix;
- zlib -6 ratios of 23-32x, against about 1.5-2x for the generic full-precision Jacobian families;
- measured Strict v2 nearest fdist of 0.349.

Novelty kind: new content in a known modality (`new_content_same_modality`).

## Source and rights

- Source: https://sparse.tamu.edu/MM/Goodwin/<name>.tar.gz, which 301-redirects to the collection's Cloudflare R2 bucket (Last-Modified 2026-11-25).
- Pinned tarballs: 10, 67,077,312 bytes. Each is pinned by exact size and R2 ETag: plain MD5 for seven, and multipart `-2`/`-2`/`-4` for Goodwin_071/095/127.
- License: CC BY 4.0. https://sparse.tamu.edu/about says "The matrices themselves are under the CC-BY 4.0 License", and download.sh re-checks that sentence.
- The Goodwin group page and the `.mtx` header notes carry only the technical description. download.sh fails if research-only, non-commercial, no-redistribution or all-rights-reserved wording appears there; that is the clause that blocked the Schenk_* groups.
- The manifest carries the Davis & Hu 2011 and Kolodziej et al. 2019 citations, the contributor credit and a CC BY modification statement.

## Shape and conversion

- **Natural record:** one matrix, i.e. one `<name>/<name>.mtx` member, banner `coordinate real general`, every nonzero stored, no explicit zeros.
- **Sample content:** the value column in Matrix Market column-major file order.
- **Decoding:** each token goes through `float()` to binary64. Build asserts:
  - each token re-renders from its double at its own significant-digit count, so the decode is exact;
  - the banner and kind/id/date/author headers;
  - nnz equals the header and pinned values;
  - no stored zeros, index bounds, strict column-major order, and finite values.
- **Not emitted:** row/column indices and header metadata.
- **Deterministic drop rules** (applied largest first): float32-precision share >= 0.5, byte-identical stream, or >= 0.5 nonzero-value multiset containment in a larger kept matrix. None of them fires; the maximum containment is 0.164, Goodwin_010 in Goodwin_040.
- **Excluded by pinning, with measured reasons:**
  - 1995 `goodwin` (id 446): every value is a decimal of at most 4 significant digits, so float32 share is 1.00 and float64 would be a width mirror;
  - 1995 `rim` (id 447): a lone full-precision matrix in a different compression regime (about 2x zlib).

## Accepted output

- Primary series: `goodwin_fem_navier_stokes_matrix_values_f64` (float64, ieee754, little-endian)
- Samples: 10
- Values: 13,076,206
- Bytes: 104,609,648
- Minimum sample: 32,282 values (Goodwin_010)
- Median sample: 437,245.5 values
- Maximum sample: 5,778,545 values (Goodwin_127, 46,228,360 bytes, kept whole)
- Value range: [-0.2666666666667, 1.0] in every matrix; about 56% negative
- float32 share: 0.0168-0.0187
- Top value: 1/36 at 1.12-1.24%
- Aggregate SHA-256 of the samples concatenated in index order: `1aa126c5f24fab145c43de935368c957f91c6dd8b2ae8159f6e98c60e3a3c3c0`
- Strict v2: OK
  - best_bf 52.8x (top op `zl.tokenize_numeric_sorted`), gap -2.37%, mode share 0.012
  - nearest family: `nyc_tlc_yellow_taxi_meter_fare_distance_f64:fare_amount_usd_f64`, fdist 0.349, d_bf 1.62
  - no redundant series, no sibling clones, no fill warnings

Known limitation: all ten samples come from one geometry refined across mesh sizes, and Goodwin_095 and Goodwin_127 hold 69% of the values. Per-refinement content is still distinct: the mesh-size-dependent coefficients differ, and pairwise value containment is only 0.13-0.16. Ten is the whole natural population of the coherent family.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/suitesparse_goodwin_fem_navier_stokes_values_f64` returned PASS with no warnings.
- **verify.sh:** ran it myself; `verify_done samples=10 values=13076206 bytes=104609648`. This is an independent regex/Decimal/struct re-decode, with independent float32 and containment rule implementations and a byte-for-byte sample match.
- **Local-only build:** build.sh runs selftest, check-download and build only against `.data/downloads`. The build path makes no network calls.
- **Download log:** `license_ok`, `group_page_ok`, and `check_ok` with the pinned size and ETag for all ten tarballs.
- **Bytes** (inspected every sample with `struct`):
  - ranges, sign share, exponent spread and assembly round-off around 1e-19 look like genuine FE assembly;
  - top-100/top-1000 distinct values cover about 58%/99%;
  - the first entries differ slightly between refinements (e.g. -0.001206153659425 vs -0.00121979301273), so the samples are not copies;
  - `float_format=ieee754` is correct in both manifest and index.
- **Interleave advisory:** lag-4 correlation is about -0.01, phase-mod-4 subsets are statistically identical, and nnz per column varies (36/18/62/21). There is no component interleave, so the advisory is a false positive.
- **Rights:** read the downloaded about page (the CC BY 4.0 sentence for the matrices) and the mtx header notes (no restriction).
- **Novelty:**
  - `novelty.py` (wrapped to tolerate a malformed URL in an unrelated recipe) found no Goodwin/FIDAP matches locally, in the registry, in the ledger or downstream;
  - the NIST MM recipe covers Harwell-Boeing bcsstk structural matrices only;
  - the breadth lookup shows 0 same-type and 0 same-instrument families, plus 4 same-archive families, which Strict v2 separates on the bytes.
- **Precedent:** TSOPF was accepted with 7 samples. The economic-model rejection involved nested horizons with containment about 1.0, while Goodwin's containment is 0.13-0.16. VDOL was screened out as a generic-regime fifth SuiteSparse family; the Goodwin regime is measured distinct.
