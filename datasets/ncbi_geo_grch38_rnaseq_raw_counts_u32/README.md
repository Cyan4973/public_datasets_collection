# ncbi_geo_grch38_rnaseq_raw_counts_u32

NCBI GEO re-processes the SRA runs behind human RNA-seq series with one uniform
pipeline: alignment to GRCh38.p13 and read counting on 39,376 NCBI genes. It
publishes a `GSE<n>_raw_counts_GRCh38.p13_NCBI.tsv.gz` matrix per series under
<https://ftp.ncbi.nlm.nih.gov/geo/rnaseq_counts/>. This recipe takes one matrix
per FTP directory and writes every GSM column as one sample: 39,376 raw read
counts in the fixed GeneID row order, little-endian `uint32`.

## Source and selection

- Tree on 2026-12-16: 263 `GSE<k>nnn/` directories (GSE11nnn..GSE275nnn) and
  `annot/`, holding 27,714 raw_counts matrices (about 21.4 GB, median 448 KB).
  Each matrix has `norm_counts_FPKM` and `norm_counts_TPM` siblings, which are
  never used.
- Rule (`scripts/discover.py`, metadata requests only): for each directory in
  numeric order, take the lowest-numbered raw_counts matrix whose listed size and
  exact HEAD size are both 200,000-800,000 bytes. This gives 262 matrices
  (GSE14nnn has none in the window), 109,463,681 bytes and 1,983 GSM columns
  (2-24 per matrix). The window keeps the download near 100 MB. It spreads the
  selection over the whole GSE accession range (2008-era Illumina GA series up
  to 2024 submissions), so many labs, tissues and depths are covered, and no
  single big series can dominate.
- `sources.tsv` pins filename, exact size, Last-Modified, header GSM count and
  first/last GSM and sha256 (recorded from the first full download on
  2026-12-16; enforced by download, build and verify, and echoed in
  `download_plan.tsv` and the index `source_sha256`).
- `annot/Human.GRCh38.p13.annot.tsv.gz` (4,417,321 bytes, sha256 pinned) is
  fetched as the row-order reference. Its GeneID column is identical, in
  order, to the matrices' GeneID column (sha256 of the newline-joined IDs:
  `454511bd3fda79fc846d197e654ff94946ab45d2bdce6bf6ea07d550558e2299`).

## Conversion

1. Strict validation of each matrix (download, build and verify):
   - exact size; complete gunzip
   - header `GeneID` plus unique `GSM\d+` ids, equal to the pin
   - exactly 39,376 rows, no ragged rows, GeneID order hash equal to the pin
   - every count matches `^(0|[1-9][0-9]*)$` and is at most 4,294,967,295

   Anything else is fatal.
2. Column selection, in `sources.tsv` order:
   - at most the first 50 GSMs per matrix (never binds; the maximum is 24)
   - skip GSM ids already kept (SuperSeries overlap)
   - drop near-empty columns: fewer than 1,000 nonzero genes or fewer than
     100,000 total reads (failed or empty runs)
   - drop columns byte-identical to an earlier kept column

   Every skip is logged in `filtered/<id>/ingest_stats.json`.
3. Each kept column is written as `samples/<id>/rnaseq_gene_read_counts_u32/<GSM>.bin`:
   39,376 × uint32 LE, 157,504 bytes. GeneIDs are not emitted.

`verify.sh` re-parses every matrix with a separate byte-level streaming parser
and de-interleaves it by stride. It re-applies the selection rules, compares
every sample byte for byte, recomputes index statistics, rejects degenerate
samples (fewer than 50 distinct values, or constant), and checks the manifest
totals and the samples directory exactly.

## Width

Read counts have no fixed upper bound. Realized build (1,959 samples,
77,137,584 values): 1,892 samples (96.6%) have a maximum above 65,535, so
uint16 storage would overflow. Per-sample maxima range from 1,540 through a
median of 402,225 to 17,330,990. Low-depth runs (2008-era and a few shallow
series) peak below 65,535 and are kept as they are. Only 0.0785% of all values
exceed 65,535, one value exceeds 2^24, and 41.2% of values are zero.
`ingest_stats.json` records these figures.

## Realized scope

262 matrices downloaded (109,463,681 bytes, plus the 4.4 MB annotation),
1,983 header GSMs. All 24 GSMs of GSE38003 were dropped as near-empty (at
most 7,633 reads each), so 1,959 samples from 261 series are kept:
308,550,336 bytes of uint32 counts. No duplicate-GSM or byte-identical
drops occurred.

## License

The data sit on ftp.ncbi.nlm.nih.gov, whose `README.ftp` reads: "NOTE: ALL
DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG
SCIENTIFIC COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC." `download.sh`
re-checks that sentence on every run. The matrices are NCBI-generated
(`_NCBI.tsv.gz`, geo/rnaseq_counts tree), not submitter uploads. The GEO pages
`geo/info/rnaseqcounts.html` and `geo/info/disclaimer.html` returned a
reCAPTCHA browser check to this environment, so their text could not be quoted
here. The same basis was used for the accepted `ncbi_geo_gpl5423_scanarray_cdna_scan_u16`
and `ncbi_geo_mm285_methylation_idat_mean_u16` recipes.

## Running

```
bash staging/ncbi_geo_grch38_rnaseq_raw_counts_u32/download.sh   # ~114 MB
bash staging/ncbi_geo_grch38_rnaseq_raw_counts_u32/build.sh
bash staging/ncbi_geo_grch38_rnaseq_raw_counts_u32/verify.sh
```

`DATA_DIR` defaults to `.data`. Logs go to `$DATA_DIR/logs/ncbi_geo_grch38_rnaseq_raw_counts_u32/`.
To re-resolve the selection (metadata only), run
`python3 scripts/discover.py --out sources.tsv`.
