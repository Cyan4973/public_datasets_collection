# SuiteSparse CFD matrix stored-entry row index uint16 development

## Outcome

Accepted `suitesparse_cfd_matrix_mm_row_index_u16`. It is the sparsity-pattern row-index stream of the computational-fluid-dynamics (CFD) discretization matrices in the SuiteSparse Matrix Collection whose order fits in 16 bits, with one matrix per sample.

How it differs from existing material:
- **Local SuiteSparse recipes** (PARSEC, TSOPF, Sandia Xyce, chemical process, Goodwin_0xx): all are float64 value streams of other matrices. None of the 84 pinned matrices appears in any of them.
- **Local `nist_matrix_market_sparse_matrices`**: row and column indices of Harwell-Boeing bcsstk01-24 at a hollow uint32 width. Those matrices are excluded here.
- **Downstream 16-bit `suitesparse_bcsstk*_gap`**: delta gaps of structural matrices, a different representation of different matrices.

Novelty kind: new content in a known modality. This is the first 16-bit raw sparse-matrix row-index stream.

## Source and rights

- **Source:** SuiteSparse Matrix Collection, `https://sparse.tamu.edu/MM/<Group>/<Name>.tar.gz`. These URLs 301-redirect to the collection's public Cloudflare R2 bucket.
- **Selection:** pinned from `ssstats.csv` (header 31-Oct-2023, sha256 `9bc797ab…2aad`).
  - Kept: kind `computational fluid dynamics problem` (79) or `... problem sequence` (5, the sequence heads), with nrows = ncols <= 65535 and nnz >= 10,000.
  - Excluded: the `subsequent` and `duplicate` kinds, HB/bcsstk*, Goodwin/Goodwin_0xx (already in the accepted Goodwin f64 recipe) and any Schenk* group.
  - Result: 84 matrices in 22 groups.
- **Download:** 84 tarballs totalling 257,384,260 bytes, each pinned by exact size and R2 ETag (plain MD5, or multipart MD5-of-8-MiB-parts).
- **License:** CC BY 4.0. https://sparse.tamu.edu/about says: "This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License."
  - `download.sh` re-checks that sentence.
  - It also fetches all 22 group pages and fails on research-only, non-commercial, no-redistribution, all-rights-reserved or University of Basel wording. That clause is what blocked the Schenk groups.
- **Attribution:** the manifest carries the Davis & Hu 2011 and Kolodziej et al. 2019 citations, the contributor credits and a CC BY modification statement.

## Shape and conversion

**Record and decode**
- One natural record is one `<Group>/<Name>.tar.gz`. Only the member `<Name>/<Name>.mtx` is read, selected by exact name.
- The parser checks the banner, the `% name:`/`% id:`/`% kind:` headers and the `M N E` size line.
- For each of the E entry lines, `int(first token)` is written unchanged (1-based) as little-endian uint16, in file order.

**What the stream is**
- SuiteSparse writes entries column-major with rows ascending, so each sample is a sawtooth of per-column ascending runs.
- Symmetric, skew-symmetric and pattern-symmetric files keep their lower-triangle storage. Nothing is expanded or re-sorted.
- Column indices (a run-length proxy) and values are not emitted.

**Checks counted per matrix**
- Column-order and triangle-convention violations are counted, never "fixed": 0 for all 84 matrices.

**Duplicate rules** (largest first; build and verify implement each independently)
1. **Identical stream:** stokes64s = stokes64, and rdb2048_noL = rdb2048.
2. **Relabeled:** same order, entry count and degree multisets. lnsp3937 is a relabeling of lns_3937.
3. **Contained:** at least 0.90 canonical-key containment and at least 0.90 window cover. watt_1 is contained in watt_2 (1.000 containment, 0.981 cover).

**Kept despite high containment**
- Bai/olm5000 has 0.9986 key containment in raefsky3 but 0 window cover: a narrow band inside a wider band of an unrelated matrix.

**Storage types**
- General (59) and lower-triangle (21) storage stay in one series because their compression features overlap almost entirely (see the table under Judge checks).

## Accepted output

| Item | Value |
|---|---|
| Series | `cfd_matrix_stored_entry_row_index_u16` (primary, native_numeric, uint16 LE) |
| Matrices pinned / kept | 84 / 80 |
| Duplicates dropped | 4 |
| Primary values | 30,425,207 |
| Primary bytes | 60,850,414 |
| Sample size (values) | min 6,251 (FIDAP/ex32), median 70,893, max 2,730,600 (Grueninger/windtunnel_evap3d) |
| Value range | 1 to 62,424 (Simon/venkat01) |
| Groups | FIDAP 33, HB 8, Bai 5, Simon 4, DRIVCAV 3, GHS_indef 3, 16 others 1-2 each |
| Storage split | general 59 samples / 25,716,882 values; lower-triangle 21 samples / 4,708,325 values |

Strict v2 verdict: STRONG.
- best_bf 41.92 (top operation `zl.range_pack`) against a production geomean of 30.1, a gap of -27.5%.
- Nearest family: tr_ood:gtfs_departure_minute at fdist 0.304, d_bf 1.31.
- Mode share 0.0034.
- No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/suitesparse_cfd_matrix_mm_row_index_u16` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself: exit 0 in 82.8 s, ending `verify_ok samples=80 values=30425207 bytes=60850414`.
- **Local-only scripts:** build.sh and verify.sh read only `.data/` and make no network calls. There are no credential patterns in any script.
- **Independent decode:** my own stdlib parser (tarfile + str.split) re-decoded FIDAP/ex32, HB/saylr4, Rothberg/3dtube, Bai/olm5000, Simon/raefsky1, Grueninger/windtunnel_evap2d and FIDAP/ex7. All 7 match the sample bytes exactly.
- **Byte statistics:**
  - Distinct values = n for every matrix except coater2 (9,476 of 9,540).
  - Top-value fill is at most 1.1%.
  - The number of negative steps is columns - 1, confirming one ascending run per column.
  - Delta-zlib ratio median is about 29.
- **Storage homogeneity**, recomputed from the samples:

  | Feature | General | Lower-triangle |
  |---|---|---|
  | zlib-6 ratio | 1.12-21.8 | 1.25-16.7 |
  | delta-zlib ratio | 1.4-348 | 2.1-124 |
  | +1-step share | 0.01-0.96 | 0.18-0.89 |
  | mean run length | 4-91 | 3.7-86 |

  The ranges overlap, so this is one regime.
- **Rights:** I read the downloaded about.html license sentence myself. A regex scan of all 22 group pages and of all 84 .mtx header comments found no restrictive wording.
- **Novelty:** I ran novelty.py with terms, `--type`/`--archive` and `--vocabulary`. The URL mode crashes on an unrelated bracketed URL in another manifest. A pinned-name cross-check against every local SuiteSparse recipe and the NIST MM recipe found 0 overlapping matrices. The Goodwin recipe does not pin goodwin or rim.
- **Documentation error (non-blocking):** the README and card call `nist_matrix_market_sparse_matrices` downstream-only, but it is also a local accepted recipe (`datasets/`). It holds bcsstk matrices at u32, so the novelty conclusion is unchanged.
