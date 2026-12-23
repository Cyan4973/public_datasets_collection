# SuiteSparse SNAP directed-graph RB column-pointer uint32 development

## Outcome

Accepted `suitesparse_snap_digraph_rb_column_pointer_u32`. It collects the native CSC column-pointer array (`colptr`) of every eligible directed graph in the SNAP group of the SuiteSparse Matrix Collection. Each array is taken from the graph's Rutherford-Boeing (RB) `pua` file and written unchanged as little-endian uint32, one graph per sample.

This is the first corpus family whose primary payload is a sparse-matrix or graph offset array:

- The existing `suitesparse_*` recipes are f64 value streams.
- `suitesparse_cfd_matrix_mm_row_index_u16` and `nist_matrix_market_sparse_matrices` hold coordinate row and column indices.
- `snap_roadnet_edges_i32` holds edge-endpoint IDs.
- The only CSR offset arrays elsewhere are the cellxgene `indptr_i64` series, which are auxiliary.

`pipeline/priorities.md` explicitly names "CSR/graph/mesh/genomic offsets" as a 32-bit priority regime. Novelty kind is `new_quantity`. Strict v2 verdict is OK.

## Source and rights

- Source: SuiteSparse Matrix Collection, `https://sparse.tamu.edu/RB/SNAP/<Name>.tar.gz`. The host 301-redirects to the collection's Cloudflare R2 bucket.
- Selection: pinned from `ssstats.csv`, header 31-Oct-2023, sha256 `9bc797ab…2aad`. A matrix qualifies if its group is SNAP, its kind is `directed graph` or `directed graph with communities`, and nnz <= 100M.
  - This yields 31 matrices.
  - email-Enron is excluded because its RB file is `psa`, a symmetric lower triangle.
  - soc-Pokec is excluded because its tarball carries user-profile data.
  - That leaves 29 graphs.
- Download: 29 tarballs, 495,862,405 bytes. Each is pinned by exact size and R2 ETag (MD5, or the multipart MD5-of-MD5s), plus first-member size and RB header values.
- License: CC BY 4.0. `https://sparse.tamu.edu/about` states: "The matrices themselves are under the CC-BY 4.0 License." It also says modification is permitted under CC BY with a statement of changes.
  - The SNAP group page carries no research-only or University of Basel clause, unlike the blocked Schenk groups.
  - `download.sh` re-checks both pages.
  - The manifest carries the SuiteSparse, SNAP and graph-author citations and the modification statement.

## Shape and conversion

Each natural record is one RB file, `<Name>/<Name>.rb`. Its colptr section holds `ncol + 1` integers, with `colptr[0] = 1` and `colptr[ncol] = nnz + 1`. Consecutive differences are per-node in-degrees, because SuiteSparse stores edge i->j as A(i,j).

Decode steps:

1. The build streams the tar.gz (`r|gz`) without extracting to disk.
2. It validates the 4-line RB header against the pins.
3. It slices exactly `ptrcrd` lines by the declared Fortran `(nIw)` format. Fields may touch, so the build never splits on whitespace.
4. It asserts length, endpoints and monotonicity.
5. It writes the values unchanged: 1-based, with no delta coding or degree derivation.

Row indices are a different quantity and are not emitted. The matrices are pattern-only, so there are no values.

## Accepted output

- Primary series: `snap_digraph_rb_column_pointer_u32` (uint32 LE, native_numeric)
- Samples: 29
- Values: 17,257,578
- Bytes: 69,030,312
- Minimum sample: 1,006 values (email-Eu-core)
- Median sample: 77,361 values (soc-Slashdot0811)
- Maximum sample: 4,847,572 values (soc-LiveJournal1, 19.4 MB)
- Largest value: 68,993,774 (27 bits)
- Samples whose maximum fits in 16 bits: 93,075 values (0.54%), from seven Gnutella graphs and email-Eu-core
- zlib-6 ratio per sample: 2.46-7.64, typically 2.8-3.3. The top-value share is at most 0.0046.

| Class | Graphs |
|---|---|
| web | web-Google, web-BerkStan, web-NotreDame, web-Stanford |
| citation | cit-Patents, cit-HepPh, cit-HepTh |
| social / trust / vote | soc-LiveJournal1, soc-Epinions1, soc-Slashdot0811/0902, wiki-Vote |
| communication | wiki-Talk, email-EuAll, email-Eu-core |
| co-purchase | amazon0302/0312/0505/0601 |
| peer-to-peer | p2p-Gnutella04/05/06/08/09/24/25/30/31 |
| hyperlink with communities | wiki-topcats |

## Judge checks

- **Gate:** `gate.py` passes with no warnings. Primary totals match the manifest exactly.
- **verify.sh, re-run by me:** passed (exit 0, about 55 s).
  - Decoder B re-derived every colptr independently.
  - It scanned the entire row-index section of every graph: count == nnz, rows within [1, n], and rows strictly ascending inside each column delimited by colptr.
  - It re-checked sample bytes and SHA-256, index fields, distinctness and totals.
- **Third parse:** a separate whitespace-split parse of the email-Eu-core, wiki-Vote and p2p-Gnutella31 colptr sections, read from the tarballs, matches the stored samples exactly.
- **Bytes:** I read all 29 samples with `array('I')`.
  - Every sample starts at 1, ends at nnz+1 and never decreases.
  - Increments are heavy-tailed and graph-class specific. Zero shares run from 0 (BFS-crawled amazon and Slashdot) through 0.22 (web-Google) to 0.71 (wiki-Vote, email-EuAll).
  - The amazon max in-degree of 420, against SNAP's cap of 5 out-links, confirms the in-degree orientation.
- **Near-duplicates:** the snapshot series are not duplicates.
  - Per-position in-degree equality between consecutive snapshots is 8-31%.
  - Joint xz compression saves 0.2-0.3% for the amazon and Slashdot pairs and 1.7-3.4% for the Gnutella pairs.
- **"Dense cumulative curve" objection:** I considered it and do not uphold it. The array is the native stored CSC offset structure, explicitly requested by the campaign priorities, not a locally derived statistic. Its information content lies in the per-graph in-degree sequences, and Strict v2 confirms it is distinct from every existing family.
- **Novelty:**
  - `novelty.py` URL and term checks return no matches beyond the auxiliary cellxgene indptr series and the screened-out row-index candidate.
  - `--type`, `--instrument` and `--archive` show no same-type or same-line family.
  - Strict v2: nearest family is `tr_ood:falcon4i_eer_event_index_u32` (fdist 0.346, d_bf 0.84, c_top3 0.84, best_bf 10.58 vs 4.58). Gap is -2.69%. No redundant, sibling, fill or interleave flags.
- **Rights and safety:**
  - I read the about-page CC BY 4.0 sentence and the SNAP group page text in the downloaded copies myself.
  - The scripts contain no credentials.
  - Tarball members hold adjacency data, README text and public node, page and category names. The only tarball with personal data, soc-Pokec, is excluded.
  - build.sh and verify.sh make no network calls.
