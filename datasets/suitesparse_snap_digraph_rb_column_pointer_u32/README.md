# SuiteSparse SNAP Directed Graph Rutherford-Boeing Column Pointers (uint32)

This recipe collects the **native CSC column-pointer array** (`colptr`) of every eligible directed
graph in the SNAP group of the [SuiteSparse Matrix Collection](https://sparse.tamu.edu/SNAP). Each
array comes straight from the graph's Rutherford-Boeing (RB) file, `<Name>/<Name>.rb`. One graph is
one raw little-endian uint32 sample in the single primary series `snap_digraph_rb_column_pointer_u32`.

In an RB `pua` file (unsymmetric pattern, assembled), the column-pointer section holds `ncol + 1`
integers:

- `colptr[j]` is the 1-based position where column `j`'s row indices start in the row-index array;
- `colptr[0] = 1`;
- `colptr[ncol] = nnz + 1`.

SuiteSparse stores a SNAP edge `i -> j` as `A(i,j)`. Consecutive differences are therefore per-node
**in-degrees**. Their distribution is heavy-tailed, with runs of zeros for nodes that have no incoming
edges and for gaps in SNAP's original node numbering. For example, wiki-Vote has 8,297 ids for 7,115
users, and only about 2,400 users ever received a vote. web-Google starts
`1, 213, 219, 263, 266, 271, 286, 286, 289, 290`.

## Why the colptr is the material (the "cumulative curve" question)

`colptr` is the cumulative sum of the in-degrees, so a judge may call it a dense cumulative curve.
It is not a statistic computed here, though: it is the **stored array** of the CSC/CSR sparse format.
SuiteSparse and the RB format, CSR/CSC graph libraries and sparse BLAS all store, transmit and
compress this offset array as is. Compressing such offset arrays is a real machine-facing task.

The recipe emits the array unchanged: 1-based, with no 0-basing, no delta coding and no degree
derivation. Turning it into degrees would be a local derivation, so no degree series is emitted.
Row indices are a different quantity (node ids) and are not emitted either. The matrices are
pattern-only, so there are no values.

## Scope (pinned, never re-filtered)

The selection comes from `https://sparse.tamu.edu/files/ssstats.csv` (header 31-Oct-2023, sha256
`9bc797ab…2aad`). A matrix is a candidate when all of these hold:

- its group is `SNAP`;
- its kind is `directed graph` or `directed graph with communities`;
- nnz <= 100M. This drops twitter7, at 1.47 billion entries.

That gives 31 candidates. Two of them are excluded:

- **email-Enron**: its RB file is `psa` (symmetric, lower triangle stored), so its column counts are
  half-degrees, a different storage semantic. The build rejects any non-`pua` file.
- **soc-Pokec**: its 410 MB tarball also carries the Pokec user-profile file (gender, age, hobbies,
  and so on). That is personal data this recipe has no reason to download.

That leaves **29 graphs** with 17,257,578 values and 69,030,312 bytes (the pinned expectation). They
are listed in `scripts/snap_rb.py`, which pins for each graph:

- the SuiteSparse id, n and nnz;
- the tarball bytes and R2 ETag;
- the size of the `.rb` member;
- ptrcrd and indcrd;
- the Fortran formats.

| Class | Graphs | Nodes |
|---|---|---|
| web | web-Google, web-BerkStan, web-NotreDame, web-Stanford | 282k-916k |
| citation | cit-Patents, cit-HepPh, cit-HepTh | 28k-3.77M |
| social / trust / vote | soc-LiveJournal1, soc-Epinions1, soc-Slashdot0811, soc-Slashdot0902, wiki-Vote | 8k-4.85M |
| communication | wiki-Talk, email-EuAll, email-Eu-core | 1k-2.39M |
| co-purchase | amazon0302, amazon0312, amazon0505, amazon0601 | 262k-410k |
| peer-to-peer | p2p-Gnutella04/05/06/08/09/24/25/30/31 | 6k-63k |
| hyperlink with communities | wiki-topcats | 1.79M |

The download is 495,862,405 bytes. The biggest tarballs are soc-LiveJournal1 (209 MB), wiki-topcats
(109 MB) and cit-Patents (76 MB). The extraction ratio is poor (about 14%) because the row indices
dominate each tarball. No leaner official source of the same arrays exists. The MM and MAT formats
carry the same row-index bulk, and the RB file is the one that stores `colptr` natively.

**Near-duplicate snapshots.** Two sets of graphs are snapshots of the same network:

- amazon0302, amazon0312, amazon0505 and amazon0601 are four crawl dates of the Amazon co-purchase
  network;
- p2p-Gnutella04 to p2p-Gnutella31 are nine crawl dates of the Gnutella overlay;
- soc-Slashdot0811 and soc-Slashdot0902 also form a pair.

SNAP and SuiteSparse publish each snapshot as a separate graph with a different node and edge set.
They are kept as published, and verify requires all sample hashes to be distinct. No graphs from
other SuiteSparse groups were added to pad the count.

## Decode

1. Stream each tarball with `tarfile` mode `r|gz`, with no extraction to disk. The first file member
   must be `<Name>/<Name>.rb`. Auxiliary members after it are never read by the build.
2. Parse the 4-line RB header:
   - line 2 gives `totcrd ptrcrd indcrd valcrd`;
   - line 3 gives the type, nrow, ncol and nnz. The type must be `pua` and nrow must equal ncol;
   - line 4 gives the Fortran formats, for example `(10I8) (11I7)`.

   Every header field is checked against the pins.
3. **Decoder A (build).** Read exactly `ptrcrd` lines. Slice each one into `min(n, remaining)`
   fields of width `w`. The fields may touch, so the build never splits on whitespace. Content beyond
   the last field, or a non-digit field, is fatal. The result must satisfy `len == ncol + 1`,
   `colptr[0] == 1`, non-decreasing order and `colptr[-1] == nnz + 1 < 2^32`. Reading stops here,
   and the row indices are never decompressed to disk.
4. **Decoder B (verify, independent).** It re-parses the header with byte regexes and takes each
   line's field count from the line length. It splits on whitespace only when the largest possible
   value has fewer digits than the field width, and cross-checks the token count; otherwise it
   slices. It then scans the **whole row-index section**:
   - the number of entries must equal nnz;
   - every row must lie in `[1, n]`;
   - every non-ascending step must fall on a column start given by `colptr`, so rows strictly ascend
     inside each column. This ties the colptr boundaries to the actual stored entries.
   - no content may follow the section.
5. The samples are written as `<id>_<Name>.u32` (`array('I')`, little-endian).

Both decoders are self-tested on synthetic RB tarballs. The tests include colptr and row-index
fields that touch (no separating space), and they check that `psa` and `rua` types, a non-monotone
colptr, `colptr[0] != 1`, a missing member and pin mismatches are all rejected. A probe on four real
tarballs (p2p-Gnutella08, email-Eu-core, wiki-Vote and cit-HepTh, 2026-12-23) passed check-download,
build and verify. On those four, zlib-6 ratios were 2.5-6.5 and top-value fill was at most 0.0045.

## License

<https://sparse.tamu.edu/about> states: "This website software (except for ssget) is under the MIT
License. The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this
sentence.

It also fetches `https://sparse.tamu.edu/SNAP?per_page=All` and checks two things:

- the page lists every pinned `RB/SNAP/<Name>.tar.gz`;
- the page has no research-only, non-commercial, no-redistribution, all-rights-reserved or University
  of Basel wording. That wording blocked the Schenk_* groups, and it was absent here on 2026-12-23.

The manifest carries the SuiteSparse and SNAP citations and the CC BY modification statement.

## Novelty

- Measurement type: `sparse_matrix_column_pointer`.
- Archive collection: `suitesparse_matrix_collection`.
- Novelty kind: new quantity.
  - The local SuiteSparse recipes (Goodwin, PARSEC, TSOPF, Sandia Xyce, chemical process) are
    float64 value streams.
  - `suitesparse_cfd_matrix_mm_row_index_u16` holds Matrix Market row indices of CFD matrices: a
    different quantity, file format and width.
  - `snap_roadnet_edges_i32` (downstream) holds raw edge-endpoint ids of undirected road networks
    from SNAP's own edge lists, not offsets. Those road networks are undirected and are not in this
    selection.
  - `nist_matrix_market_sparse_matrices` (downstream) holds row and column indices, not offsets.
  - No local or downstream family stores CSR/CSC offset (`indptr`/`colptr`) arrays.

## Risks and open questions

- **Cumulative curve objection.** See above. The series is monotone by construction. Its
  information lies in the heavy-tailed increments (zero runs, hubs), which differ by graph class:
  web graphs are bursty, and Gnutella graphs are near-uniform and low-degree.
- **Strict v2 proximity to other ascending u32 streams** (spike sample indices, 2bit block starts) is
  untested until the build.
- **Width use.** The maximum is 68,993,774, which needs 27 bits. The eight graphs with nnz < 65,535
  (p2p-Gnutella04/05/06/08/09/24/25 and email-Eu-core) stay within 16 bits, but they hold 93,075
  values, about 0.5% of the total.
- **In-degree semantics** rely on SuiteSparse's `A(i,j) = edge i->j` convention. The wiki-Vote zero
  count (5,916 of 8,297 columns empty) is consistent with it. The stored array is the material either
  way.
