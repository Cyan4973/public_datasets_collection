# SuiteSparse LAW web-crawl hyperlink row-index uint32 development

## Outcome

Accepted `suitesparse_law_web_crawl_hyperlink_row_index_u32`. The recipe collects the sparsity-pattern row indices of every web-crawl hyperlink graph in the LAW group of the SuiteSparse Matrix Collection. For each stored entry `i j` of `LAW/<name>/<name>.mtx` (Matrix Market `coordinate pattern general`, column-major, rows strictly ascending within a column), the 1-based row index `i` is written unchanged as little-endian uint32. Each graph is one sample.

Novelty is new content in a known modality (`new_content_same_modality`), not the "new quantity" the card and README claim:
- Matrix Market row/column indices already exist at 32-bit downstream (`nist_matrix_market_row_index_u32`), as do graph endpoint IDs (`snap_roadnet_edges_i32`).
- Locally, `suitesparse_cfd_matrix_mm_row_index_u16` holds the same field at 16 bits, for CFD matrices.
- `suitesparse_snap_digraph_rb_column_pointer_u32` holds CSC offsets of different (SNAP) graphs, a different quantity.

The new element is web-crawl hyperlink structure: long runs of consecutive page numbers inside a host, mixed with cross-host jumps of up to 27 bits. Strict v2 measures it as STRONG: nearest fdist 0.5104 (`argo_pressure_f32`), production gap -11.54%, no redundant series, sibling clones, fill or interleave warnings.

## Source and rights

- **Source:** SuiteSparse Matrix Collection MM tarballs `https://sparse.tamu.edu/MM/LAW/<name>.tar.gz`, fetched from their official 301 target `https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/LAW/`.
- **Selection:** the 10 LAW graphs of kind `directed graph` that are web crawls, ids 2441-2443 and 2449-2455.
  - Excluded: enron, amazon-2008, ljournal-2008, hollywood-2009 and dblp-2010. These are e-mail, co-purchase, social, co-starring and co-authorship graphs, not hyperlink graphs.
  - The LAW group page lists 15 matrices; the 10 kept are the whole web-crawl population.
- **Pins:**
  - Whole files (cnr-2000, in-2004, eu-2005; 94,146,895 bytes): exact size and R2 ETag.
  - Prefixes: every 8 MiB range response must be 206, carry `Content-Range: bytes a-b/<pinned object size>` and the pinned ETag. 315,621,376 prefix bytes in total.
  - Tar member size, banner, `% name`, `% id`, `% kind` and the `n n nnz` size line are checked against `ssstats.csv` (31-Oct-2023).
- **License:** CC BY 4.0. `https://sparse.tamu.edu/about`: "The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this sentence.
  - The LAW group page and the `.mtx` headers ask only for citation (WebGraph, LLP, UbiCrawler).
  - LAW's own `law.di.unimi.it/datasets.php`, which I fetched as judge, has only an "Acknowledging data" citation request. It has no license, research-only, commercial or redistribution terms.
  - The manifest carries the citations and the CC BY modification statement.
- **Safety:** SuiteSparse did not import the node URL labels, and none are downloaded. No personal data, no credentials.

## Shape and conversion

- **Natural record:** one `.mtx` file per graph.
- **Decode:** inflate as a stream (nothing is extracted), walk the tar headers to `<name>/<name>.mtx`, skip the `%` lines and the size line, and keep the first token of each entry line.
- **Not changed:** no 0-basing, delta coding or re-sorting. Column indices are dropped; they are implied by the strictly ascending runs.
- **Bounding:** cnr-2000, in-2004 and eu-2005 are emitted complete; the count equals nnz and the gzip CRC is checked. The seven graphs with 194M-1.95G entries are bounded under protocol rule 7: the kept stream is every entry before the column holding entry 12,000,001. Each sample is therefore a deterministic leading block of complete columns, and the cap is always reached.
- **Strictness:** both decoders enforce `1 <= i,j <= n`, non-decreasing columns and strictly ascending rows (so no duplicates); any violation is fatal.

## Accepted output

- **Primary series:** `law_web_crawl_hyperlink_row_index_u32` (uint32 LE, native_numeric, role primary)
- **Totals:** 10 samples, 123,302,353 values, 493,209,412 bytes
- **Sample sizes:** minimum 3,216,152 values (cnr-2000), median 11,999,725, maximum 19,235,140 (eu-2005)
- **Largest value:** 113,177,932 (webbase-2001, 27 bits)
- **Download:** 409,768,271 bytes

| graph | mode | values kept | share of matrix | max value | zlib-6 ratio (first 16 MiB) |
|---|---|---:|---:|---:|---:|
| cnr-2000 | whole | 3,216,152 | 100% | 325,557 | 4.83 |
| in-2004 | whole | 16,917,053 | 100% | 1,382,908 | 7.86 |
| eu-2005 | whole | 19,235,140 | 100% | 862,664 | 6.59 |
| webbase-2001 | prefix | 11,999,559 | 1.18% | 113,177,932 | 6.48 |
| uk-2002 | prefix | 11,998,814 | 4.02% | 18,458,797 | 10.17 |
| indochina-2004 | prefix | 11,999,999 | 6.18% | 7,320,539 | 5.76 |
| it-2004 | prefix | 11,999,891 | 1.04% | 41,290,355 | 6.74 |
| arabic-2005 | prefix | 11,992,225 | 1.87% | 22,627,470 | 6.59 |
| sk-2005 | prefix | 11,943,530 | 0.61% | 50,633,690 | 3.83 |
| uk-2005 | prefix | 11,999,990 | 1.28% | 39,252,805 | 12.85 |

## Judge checks

- **Gate:** `gate.py` passes with no warnings. Primary totals match the manifest exactly.
- **verify.sh, re-run by me:** exit 0 in 57 s. Decoder B (`gzip.GzipFile` + `tarfile` stream + regex) gives the same SHA-256 as every sample and index row. Min/max, the fill bound (at most 0.13) and the manifest totals were re-checked.
- **Third decode, my own code:** `tar -xzOf` plus a plain line split, run from `/tmp`.
  - cnr-2000 and eu-2005: byte-identical, SHA-256 `0f441a93…` and `7fea569a…`.
  - uk-2002, sk-2005 and webbase-2001 prefixes: my parse independently found the column holding entry 12,000,001. It reproduced the kept counts (11,998,814 / 11,943,530 / 11,999,559), the last kept columns (1,046,315 / 320,959 / 1,815,661) and the stored SHA-256.
- **Bytes:** all 10 samples read with `array('I')` and `struct`.
  - First values match the source text.
  - 67-97% of values exceed 16 bits, and prefix samples put 0.9-10% above 24 bits, so the 32-bit width is honest.
  - Mean column run is 8-35 entries. 64-93% of within-column steps are +1, with a heavy tail of jumps up to 27 bits.
  - Mode share is at most 0.0015. All samples differ, including uk-2002 vs uk-2005.
- **Homogeneity:** all 10 `.mtx` headers carry the same SuiteSparse/LAW import boilerplate and kind `directed graph`. The LAW group table confirms the population and the exclusions. webbase-2001 (a WebBase crawl) is documented as the same LAW/WebGraph material.
- **Rights:** read the license sentence in the fetched `about.html` myself, and searched both the LAW group page and LAW's own `datasets.php` for restrictive wording; there is none.
- **Novelty:** `novelty.py` (URL and terms), `--vocabulary` and `--type/--instrument/--archive` checks, plus a scan of the 32-bit downstream family list.
  - No LAW matrix is in the corpus.
  - The closest families (`nist_matrix_market_row_index_u32`, `snap_roadnet_edges_i32`, `suitesparse_cfd_matrix_mm_row_index_u16`) put this in an existing modality, hence `new_content_same_modality`.
  - Strict v2 confirms the bytes are far from all of them.
- **Residual risks:**
  - Only 10 samples, but they are the whole homogeneous population.
  - Seven samples are leading column blocks (0.6-6% of each matrix) rather than whole matrices.
  - The R2 objects were re-uploaded on 2026-11-25. A future re-upload would change the ETags and make `download.sh` fail loudly rather than drift silently.
  - The README's "new quantity" wording overstates the novelty; this report and the registry record the corrected label.
