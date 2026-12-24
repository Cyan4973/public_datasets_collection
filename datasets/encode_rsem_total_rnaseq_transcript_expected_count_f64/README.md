# encode_rsem_total_rnaseq_transcript_expected_count_f64

Per-transcript **RSEM expected_count** from ENCODE4 uniform-pipeline total
RNA-seq transcript quantifications (GRCh38, GENCODE V29), stored as
little-endian IEEE float64. One sample per RSEM `isoforms.results` TSV (one
replicate of one experiment): 207,507 values in the fixed source row order.

## Material

- Quantity: the expected number of fragments assigned to each transcript by
  RSEM's EM over multi-mapping reads. It is fractional, printed with exactly 2
  decimals, often zero, and heavy-tailed (in probes: 50-65% zeros, maxima
  1e6-2e7).
- Source: the ENCODE portal, file class `transcript quantifications` (tsv),
  lab `ENCODE Processing Pipeline`, assay `total RNA-seq`, GRCh38, annotation
  V29, status released, analysis step
  `bulk-rna-seq-rsem-quantification-step-v-1-0` (RSEM only). Kallisto files
  have the same output_type and are excluded.
- Rows: 206,761 ENST transcripts plus 746 numeric-ID tRNA and ERCC/phiX
  spike-in rows (first and last rows of the file). All rows are kept in stored
  order. The transcript_id/gene_id sequence is pinned by sha256 and is
  identical in every file.

## Selection (frozen in `sources.tsv`, see `discover.sh`, `scripts/select_files.py`)

2,035 search records -> 1,022 RSEM files -> 673 experiments (lowest RSEM file
accession per experiment) -> 219 biosample terms (lowest experiment accession
per term) -> sorted by experiment accession, every 3rd kept -> **73 files**
(31 primary cell, 23 tissue, 12 cell line, 7 in vitro differentiated;
2,293,548,586 bytes downloaded). The stride is there to keep the download near
2.3 GB. Downstream sub-samples about 100 MB per family, and 73 x 1.66 MB =
121 MB.

## Conversion

`float(expected_count)` -> `struct.pack('<d')`. No scaling and no reordering.
Other columns (TPM, FPKM, IsoPct, posterior summaries, lengths) are not
emitted.

## Validation

- `download.sh`: checks that the ENCODE data-use policy sentence is present.
  Each file must match its pinned size and md5 and pass a full parse (exact
  header, 207,507 rows, 19 fields, pinned id order, every token
  `^(0|[1-9][0-9]*)\.[0-9]{2}$`).
- `build.sh`: repeats the same checks, then writes samples, `samples.jsonl`
  and `filtered/<id>/transcript_order_gencode_v29.tsv`.
- `verify.sh`: re-derives every sample with an independent byte parser
  (integer cents / 100.0) and compares bytes. It also checks the 0.01 lattice,
  non-negativity, index min/max/zero/distinct counts, duplicates, degeneracy
  (<1,000 distinct values or >90% zeros), and the manifest totals.

## Strict v2 pre-check (author phase)

The expected_count vectors of 3 selected files (ENCFF423VRD, ENCFF003XBN,
ENCFF680TGB) were compared with the width-64 Strict v2 library. The nearest
family was `gdc_tcga_star_gene_expression_tpm_f64` at fdist 0.247 (the clone
threshold is 0.15). The next nearest were CTSM LAI (0.313) and ERCOT SCED
(0.325).

## License

ENCODE Data Use Policy for External Users: "External data users may freely
download, analyze and publish results based on any ENCODE data without
restrictions." (https://www.encodeproject.org/help/citing-encode/). Cite the
file accessions in `sources.tsv`.
