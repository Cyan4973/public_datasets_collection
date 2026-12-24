# SuiteSparse LAW Web-Crawl Hyperlink Graph Row Indices (uint32)

This recipe collects the sparsity-pattern row indices of the ten web-crawl hyperlink graphs in the
LAW group of the [SuiteSparse Matrix Collection](https://sparse.tamu.edu/LAW). The graphs come from
the Laboratory for Web Algorithmics, Università degli Studi di Milano.

For every stored entry `i j` of `<name>.mtx`, the 1-based row index `i` is written unchanged as one
little-endian uint32. Each graph is one sample, and all samples go into the single primary series
`law_web_crawl_hyperlink_row_index_u32`.

SuiteSparse writes the entries column by column, with rows strictly ascending inside each column. The
stream is therefore the in-neighbour lists of the pages, one list after another. Each list mixes short
runs of nearby node numbers (links within one host, which LAW's numbering keeps contiguous) with long
jumps to distant hosts. Two examples:

- eu-2005: `1, 838847, 1, 2, 838848, …`
- uk-2002: `1, 2, 11, 1, 2, 11, 18458684, 18458797, …`

Values reach n = 118,142,155 (27 bits), so uint32 is the native width.

## Population (the whole LAW web-crawl set; 10 samples)

| id | graph | n | nnz | crawl | sample |
|---|---|---|---|---|---|
| 2441 | cnr-2000 | 325,557 | 3,216,152 | UbiCrawler, Italian CNR domain | complete |
| 2442 | in-2004 | 1,382,908 | 16,917,053 | UbiCrawler, .in | complete |
| 2443 | eu-2005 | 862,664 | 19,235,140 | UbiCrawler, .eu | complete |
| 2449 | webbase-2001 | 118,142,155 | 1,019,903,190 | **Stanford WebBase** 2001 crawl, filtered and URL-normalised by LAW | leading columns |
| 2450 | uk-2002 | 18,520,486 | 298,113,762 | UbiCrawler, .uk | leading columns |
| 2451 | indochina-2004 | 7,414,866 | 194,109,311 | UbiCrawler | leading columns |
| 2452 | it-2004 | 41,291,594 | 1,150,725,436 | UbiCrawler, .it | leading columns |
| 2453 | arabic-2005 | 22,744,080 | 639,999,458 | UbiCrawler | leading columns |
| 2454 | sk-2005 | 50,636,154 | 1,949,412,601 | UbiCrawler, .sk | leading columns |
| 2455 | uk-2005 | 39,459,925 | 936,364,282 | UbiCrawler, .uk | leading columns |

webbase-2001 is not a UbiCrawler crawl. Its `.mtx` notes say it "has been obtained from the 2001 crawl
performed by the WebBase crawler". LAW then filtered it and distributed it through the same WebGraph
pipeline as the others. It is kept because it is the same material: a hyperlink graph of a web crawl,
in LAW's numbering, in the same SuiteSparse format.

These ten graphs are the entire web-crawl population of the LAW group (ssstats.csv, 31-Oct-2023).
Five LAW matrices are excluded because they are not hyperlink graphs and form different regimes:

- enron (e-mail);
- amazon-2008 (co-purchase);
- ljournal-2008 (social network);
- hollywood-2009 (co-starring, undirected);
- dblp-2010 (co-authorship, undirected).

No SNAP or Gleich matrices are mixed in.

## Bounded prefixes

The seven large tarballs total 15.7 GB, and their full row streams would be 194M–1.95G entries
each. For those graphs the recipe fetches only the leading bytes of the tarball and keeps the first
12,000,000 entries, then cuts back to the last complete column.

- **Download:** bytes `0..P-1` of the R2 object, requested as 8 MiB HTTP ranges and appended in
  order. The fetch resumes at chunk granularity.
  - Each response must be `206` with `Content-Range: bytes a-b/<pinned object size>` and the pinned
    ETag.
  - P (39–46 MiB per graph, 315.6 MB in total) is 1.5× the gzip bytes needed for 12,000,001 entries.
    The need was measured per graph from 2 MiB range probes (0.380–0.443 entries per gzip byte). On
    webbase-2001 that rate stayed constant out to 36 MiB.
- **Decode:** `zlib.decompressobj(31)` inflates the truncated stream; a prefix needs no gzip trailer.
  - The tar header walk skips the `<name>/` directory entry and reads the `.mtx` member size in octal
    or GNU base-256.
  - The member must be `<name>/<name>.mtx`, and its header must match the pins.
- **Cut:** the build reads up to entry 12,000,001. The kept stream is every entry before the first
  entry of the column that holds entry 12,000,001, so only complete columns are kept.
  - If the prefix runs out first, the build fails. The cap is never silently reduced.
  - The cut is independent of P, so the output is deterministic for any prefix long enough.
- **Coverage:** a prefix sample holds the leading in-neighbour lists of each graph (the first ~0.6–6%
  of its entries), in LAW's node order. It is not a random subsample.

The three small graphs are downloaded whole: 94.1 MB in total, checked against the R2 ETag. They are
emitted complete, including in-2004 (16.9M entries) and eu-2005 (19.2M), which are larger than the
prefix cap. The cap exists only to bound the download of the multi-GB tarballs.

Realized scope (build of 2026-12-23):

| graph | mode | values kept | last column | max value |
|---|---|---:|---:|---:|
| cnr-2000 | whole | 3,216,152 | 325,557 | 325,557 |
| in-2004 | whole | 16,917,053 | 1,382,908 | 1,382,908 |
| eu-2005 | whole | 19,235,140 | 862,664 | 862,664 |
| webbase-2001 | prefix | 11,999,559 | 1,815,661 | 113,177,932 |
| uk-2002 | prefix | 11,998,814 | 1,046,315 | 18,458,797 |
| indochina-2004 | prefix | 11,999,999 | 861,697 | 7,320,539 |
| it-2004 | prefix | 11,999,891 | 780,280 | 41,290,355 |
| arabic-2005 | prefix | 11,992,225 | 471,169 | 22,627,470 |
| sk-2005 | prefix | 11,943,530 | 320,959 | 50,633,690 |
| uk-2005 | prefix | 11,999,990 | 674,653 | 39,252,805 |

In total: 10 samples, 123,302,353 values, 493,209,412 bytes. Every prefix reached entry 12,000,001.

## Decode and verification

- `scripts/law_mm.py check-download` checks each file:
  - size and R2 ETag for whole files, or the prefix provenance for prefixes;
  - tar header checksum, member name and member size;
  - banner `%%MatrixMarket matrix coordinate pattern general`;
  - headers `% name: LAW/<name>`, `% id: <id>` and `% kind: directed graph`;
  - the size line `n n nnz` against ssstats;
  - well-formed first entry lines.
- **Decoder A (build)** uses zlib plus its own tar walker.
  - Every block of entry lines must match `<int> <int>\n`; the tokens are then split and parsed with
    `int()`.
  - These conditions are fatal: an index outside `1 <= i, j <= n`, a decreasing column, or rows that
    are not strictly ascending inside a column (which also rules out duplicates).
  - Whole graphs must give exactly nnz entries and pass the gzip CRC check.
- **Decoder B (verify)** is independent: `gzip.GzipFile`, `tarfile` stream mode, and regex `findall`
  with an exact byte-coverage check. It has its own order, bounds and cut logic.
  - The SHA-256 of the re-derived uint32 stream must equal the sample file and the index row.
  - From the sample bytes alone, verify then re-checks:
    - stored-dtype min/max and bounds;
    - at least 100 distinct values and a value range of at least 1000;
    - a top-value share bound below 0.80. Each value occurs at most once per strictly ascending run,
      so the share is at most runs/N;
    - consistency with `ingest_stats.json`;
    - pairwise-distinct samples;
    - the manifest totals.
- The self-test uses synthetic GNU and ustar tar.gz inputs, both whole and truncated at 75% and 90%.
  It also checks that each malformed case is rejected.
- A local probe ran build and verify on the complete cnr-2000 tarball, and on 2 MiB prefixes of the
  seven large graphs with a test cap of 600k. Both decoders agreed byte for byte.

## License

<https://sparse.tamu.edu/about> states: "This website software (except for ssget) is under the MIT
License. The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this
sentence. It also fetches the LAW group page and requires two things:

- the page lists all ten pinned tarballs;
- it has no research-only, non-commercial, no-redistribution, all-rights-reserved or University of
  Basel wording.

The LAW group description and each `.mtx` header ask only for citation: WebGraph, LLP, and UbiCrawler
for the UbiCrawler graphs. They point to <http://law.di.unimi.it/datasets.php> for citation
instructions. That LAW page could not be fetched when the candidate was scouted, so it is not checked
here. The manifest carries the citations and the CC BY modification statement.

## Novelty and risks

- **Novelty:** a new quantity, web-graph adjacency row indices.
  - No LAW matrix appears in any `datasets/` or `staging/` manifest.
  - The nearest local families are `suitesparse_cfd_matrix_mm_row_index_u16` (the same kind of field,
    Matrix Market row indices, but for CFD discretization matrices of order <= 65535: banded,
    mesh-local structure at 16 bits), `suitesparse_snap_digraph_rb_column_pointer_u32` (CSC column
    pointers: cumulative offsets, a different quantity), `snap_roadnet_edges_i32` (road-network edge
    endpoints, near-planar locality), and the downstream `nist_matrix_market` row/col indices (small
    Harwell-Boeing matrices).
  - The scout's Strict v2 fdist pre-screen on 2.3M-entry prefixes put the nearest family at 0.544
    (uk-2002) and 0.616 (eu-2005, argo_pressure_f32). Every graph or sparse family was beyond 0.8.
    `tools/autocollect/gate.py` passed on the realized output (2026-12-23) with no warnings.
- **Sample count:** only 10 samples. This is the whole natural population, not a sub-selection.
- **Prefixes:** seven samples are bounded leading prefixes rather than complete matrices.
  - The node order makes the leading columns a coherent slice: the first hosts in LAW's order and
    their in-links.
  - The structure of later columns, such as larger column numbers and other hosts, is not
    represented.
- **Scale:** values run from n = 325k (cnr-2000, 19 bits) to 118M (webbase-2001, 27 bits). That is the
  natural scale range of the material, not a mix of lattices.
- **Orientation:** SuiteSparse's directed-graph convention (A(i,j) = edge i → j) is stated, not
  re-checked. The stream is the row index either way.
- **Prefix integrity:** a prefix cannot be checked against the whole-object ETag. The per-chunk
  ETag/Content-Range checks tie it to the pinned object, and the strict structural checks catch
  corruption. Observed SHA-256 values are recorded.
