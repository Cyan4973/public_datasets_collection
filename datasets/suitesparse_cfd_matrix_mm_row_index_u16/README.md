# SuiteSparse CFD Matrix Stored-Entry Row Indices (uint16)

This recipe collects the sparsity-pattern row indices of the computational-fluid-dynamics (CFD)
discretization matrices of the [SuiteSparse Matrix Collection](https://sparse.tamu.edu/) whose order
fits in 16 bits. For every stored entry of `<Name>.mtx`, the 1-based row index `i` is written exactly
as it appears in the Matrix Market coordinate file. One matrix is one raw little-endian uint16 sample
in the single primary series `cfd_matrix_stored_entry_row_index_u16`.

SuiteSparse writes entries column by column, with rows ascending inside each column. The stream is
therefore a sawtooth of per-column ascending runs. Each run's start, span and offsets follow the mesh
numbering, element connectivity and stencil of the discretization: banded, block-structured or
multi-field. Symmetric matrices store only the lower triangle (`i >= j`), so their runs start at the
diagonal. That is the file's own storage convention, and nothing is expanded.

Realized scope (build 2026-12-21): 80 samples kept out of 84 pinned matrices, 30,425,207 values,
60,850,414 bytes. The largest sample is Bova/rma10 at 2,374,001 entries; the smallest is FIDAP/ex32
at 6,251 entries. Four duplicates were dropped:

- GHS_indef/stokes64s and Bai/rdb2048_noL are byte-identical to stokes64 and rdb2048;
- HB/lnsp3937 is a relabeling of HB/lns_3937;
- HB/watt_1 is contained in HB/watt_2 (key containment 1.000, window cover 0.981).

No matrix had a column-order or triangle violation.

- Measurement type: `sparse_matrix_entries`.
- Archive collection: `suitesparse_matrix_collection`.
- Novelty kind: new content in a known modality.
  - The local SuiteSparse recipes (Goodwin, PARSEC, TSOPF, Sandia Xyce, chemical process) are all
    float64 value streams of other matrices.
  - `nist_matrix_market_sparse_matrices` (downstream, 32/64-bit) holds row/column indices of NIST
    Harwell-Boeing matrices at a hollow width.
  - The downstream 16-bit `suitesparse_bcsstk*_gap` families are delta-coded index gaps of structural
    matrices; HB/bcsstk* is excluded here.
  - No local 16-bit recipe holds sparse-matrix structure.

## License

<https://sparse.tamu.edu/about> states: "This website software (except for ssget) is under the MIT
License. The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this
sentence.

It also fetches all 22 group pages (`https://sparse.tamu.edu/<Group>?per_page=All`) and checks two
things:

- each page lists its pinned `MM/<Group>/<Name>.tar.gz` links;
- no page has research-only, non-commercial, no-redistribution, all-rights-reserved or University of
  Basel wording. That clause is what blocked the Schenk_* groups. A scan on 2026-12-21 found it on
  Schenk_ISEI (the control) and on none of the 22 pinned groups.

The manifest carries the citation, the contributor credit and the CC BY modification statement.

## Selection (pinned, never re-filtered)

The source is `https://sparse.tamu.edu/files/ssstats.csv`: header 31-Oct-2023, sha256 `9bc797ab…2aad`.
A matrix is kept when all of these hold:

- its kind is `computational fluid dynamics problem` or `computational fluid dynamics problem
  sequence`;
- nrows = ncols <= 65535;
- nnz >= 10,000.

These are excluded:

- `subsequent ...` kinds, because their pattern repeats the head of the sequence;
- the `duplicate ...` kind (GHS_psdef/copter2);
- HB/bcsstk*;
- Goodwin/Goodwin_0xx, because the accepted Goodwin recipe already downloads those files.
  Goodwin/goodwin and Goodwin/rim are not in that recipe, so they are kept here;
- any Schenk* group (none matched).

That leaves 84 matrices in 22 groups, pinned by (group, name, id, order, nnz, nentries, kind,
tarball bytes, R2 ETag) in `scripts/cfd_mtx.py`: FIDAP 33, HB 10, Bai 6, Simon 4, GHS_indef 4,
DRIVCAV 3, and 1-2 each from the others. All 84 HEADs answered 200 through the 301 redirect, for a
total of 257,384,260 bytes.

## Decode

- Stream each tarball with `tarfile` and read only `<Name>/<Name>.mtx`, selected by exact name.
  Members such as `<Name>_b.mtx` are ignored, and a member outside `<Name>/` is fatal.
- Parse the banner (`coordinate` with field `real|integer|pattern|complex` and storage
  `general|symmetric|skew-symmetric|hermitian`), the `% name:`, `% id:` and `% kind:` headers, and
  the `M N E` size line.
- Each of the `E` entry lines gives `int(first token)`, which is checked against `1 <= i <= M` and
  stored as uint16.
- Explicit zeros stored in the file count as entries. For example, HB/bcsstm13 stores 11,973
  entries = (nentries 21,943 + n 2,003) / 2.
- Order checks are counted, never "fixed": j non-decreasing, i strictly ascending within a column,
  and `i >= j` for symmetric storage. The counts go to `ingest_stats.json` per matrix. In the probe
  all counts were 0.

## Duplicate rules (build and verify implement each independently)

The rules run largest stored-entry count first.

1. **Identical:** the uint16 stream is byte-identical to a kept one. The probe shows
   GHS_indef/stokes64s = stokes64 and Bai/rdb2048_noL = rdb2048.
2. **Relabeled:** same order, same stored-entry count, and the same multisets of per-row and
   per-column stored counts as a kept matrix. This is the same pattern under another numbering. The
   probe shows HB/lnsp3937 = permuted HB/lns_3937 (their streams differ, so rule 1 misses it).
3. **Contained:** at least 90% of the candidate's canonical keys `(max(i,j), min(i,j))` lie in one
   kept matrix's key set, **and** at least 90% of that kept matrix's keys inside the candidate's
   index window are covered by the candidate.
   - The window condition was added after the probe. Without it, small narrow-band matrices look
     "contained" in any larger, wider band: Bai/rdb2048 is 71% contained in the unrelated
     GHS_indef/stokes64.
   - Comparing canonical keys makes symmetric storage and general storage comparable.

Every drop and its partner is recorded in `ingest_stats.json`.

## Homogeneity: storage types

The series mixes general (full pattern) and symmetric (lower-triangle) storage. Screener note 4 says
to keep them together unless they compress in clearly different regimes.

The full build shows the two ranges overlap almost entirely, so both storage types stay in one
series. The zlib-6 ratios for the kept samples are:

| Storage | Kept | Values | Min | Median | Max |
|---|---|---|---|---|---|
| general | 59 | 25.7M | 1.12 | 5.81 | 21.76 |
| lower-triangle | 21 | 4.7M | 1.25 | 3.71 | 16.72 |

The ratio spread follows the discretization, not the storage type. Unstructured or 3-D meshes sit
low (Szczerba/Ill_Stokes 1.12, FEMLAB/ns3Da 1.21, HB/saylr4 1.25). Regular multi-field FIDAP and
Simon meshes sit high (raefsky3 21.8, GHS_psdef/ramage02 16.7). Per-matrix ratios and the
`storage_summary` are in `ingest_stats.json`.

## Risks and open questions

- **Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-21):** the verdict is STRONG, with no
  redundant series and no clone.
  - The best depth-3 oracle ratio is 41.9 (top operation `zl.range_pack`). The production geomean is
    30.1, a gap of -27.5%.
  - The nearest families are `tr_ood:gtfs_departure_minute` (fdist 0.304, d_bf 1.31) and
    `tr_train:gtfs_arrival_minute` (fdist 0.355). The program-counter u16 families follow at fdist
    0.65.
  - Neither gltf indices nor the bcsstk gap streams rank among the nearest neighbors.
  - The mode share is 0.0034, with no interleave warning.
- **Structural indices:** these are structural positions, not physical measurements. They have real
  ordering and magnitude meaning (mesh numbering, bandwidth), and CSR/mesh indices are a wanted
  regime, but a strict judge may object.
- **Volume:** about 61 MB is the whole eligible population; nothing is subsampled.
