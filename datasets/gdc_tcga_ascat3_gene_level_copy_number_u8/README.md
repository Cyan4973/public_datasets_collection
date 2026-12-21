# GDC TCGA ASCAT3 Gene-Level Copy Number (uint8)

Per-gene integer total DNA copy number of TCGA tumors, as published by the NCI
Genomic Data Commons (GDC) harmonized copy-number pipeline: ASCAT3
allele-specific segmentation of Affymetrix SNP 6.0 tumor/matched-normal array
pairs, projected onto the 60,623 GENCODE v36 genes. One sample = one GDC
`*.ascat3.gene_level_copy_number.v36.tsv` file (one tumor aliquot of one case),
stored as the `copy_number` column of its 60,058 chr1..chr22, chrX genes in
fixed genomic gene order (the 565 never-called chrY rows are dropped).

- Source: https://api.gdc.cancer.gov/ (`/files` listing, `/data` download), open-access tier
- Pool at authoring time (GDC release 46.0): 10,632 open ASCAT3 gene-level
  files, all Affymetrix SNP 6.0, all TCGA, 33 projects, exactly one file per case
- Realized scope: 1,995 pinned files (all 33 projects) -> 1,886 unique samples
  after byte-identical dedup, 113,269,388 bytes of primary output (60,058 bytes each)

## License and rights

GDC open-access data, NIH Genomic Data Sharing Policy (unrestricted-access
tier). From https://gdc.cancer.gov/access-data/data-access-policies: "Any user
accessing GDC open data must adhere to the NIH Genomic Data Sharing (GDS)
Policy", i.e. investigators should "Not attempt to identify individual human
research participants from whom the data were obtained" and "Acknowledge in
all oral or written presentations, disclosures, or publications the specific
dataset(s) ... and the NIH-designated data repositories through which the
investigator accessed any data." No authentication is needed for open data.
This is the same rights basis as the accepted `gdc_somatic_mutations` recipe;
it is not a Creative Commons grant. Cite the GDC (Grossman et al., NEJM 2016),
the TCGA Research Network, and the file UUIDs in `sources.tsv`.

## Selection (pinned in `sources.tsv`)

`scripts/select_sources.py` over the `/files` listing (`discover.sh` documents
the exact query):

- filter `data_type = "Gene Level Copy Number"` and
  `analysis.workflow_type = "ASCAT3"` (excludes ASCAT2, AscatNGS WGS and
  ABSOLUTE LiftOver products); require open access, platform
  `Affymetrix SNP 6.0`, one case, one Tumor + one Normal sample
- per project: sort by `file_id` ascending, keep the first 62 files (all files
  of the 10 smaller projects), at most one file per case and per tumor sample
- result: 1,995 files ordered by `(project_id, file_id)`, 80 download batches
  of 25 (last batch 20). Tumor sample types: 1,879 Primary Tumor, 54
  Metastatic, 62 Primary Blood Derived Cancer (LAML).

The selection rule never looks at values: near-diploid tumors (mostly copy
number 2) are kept as they come. The only value-based step is the build-time
removal of exact byte duplicates (below).

## Byte-identical dedup

Some tumors have biologically empty profiles that are bit-for-bit identical
across cases (all 2; all 2 with chrX = 1; two identical KICH arm-loss
profiles). Identical files would leak across downstream train/test splits, so
the build processes files in `sources.tsv` order and does not write a file
whose emitted 60,058-byte vector has the sha256 of an already emitted vector.
The first occurrence is kept. 109 of 1,995 files are dropped, listed in
`filtered/<id>/dropped_duplicates.tsv` (`file_id`, `project_id`,
`duplicate_of_file_id`) and counted in `build_stats.json`:

THCA 28, LAML 26, PAAD 11, THYM 9, PRAD 6, KIRP 4, UCEC 4, MESO 3, DLBC 2,
KICH 2, LIHC 2, LUSC 2, SARC 2, TGCT 2, BLCA 1, BRCA 1, CHOL 1, LGG 1, LUAD 1,
STAD 1.

No other value criterion is applied; the 5 remaining single-valued (but
unique) samples stay.

## Download

`download.sh` POSTs each batch's 25 UUIDs to `https://api.gdc.cancer.gov/data`,
which returns a gzip tar of `<file_id>/<file_name>` members plus
`MANIFEST.txt`. The GET `/data/<id>` endpoint serves the uncompressed 3.45 MB
TSV (no gzip content-encoding), so bundles cut the transfer to ~1.09 MB per
file (~2.17 GB total instead of ~6.9 GB). Each bundle goes to a `.part` file,
is validated (exact member set, size and GDC md5 per member, TSV header) and
only then renamed; a `.ok` marker records size/sha256. Re-runs skip validated
bundles (POST cannot be resumed with `curl -C -`, so a broken bundle is
re-requested, up to 4 attempts). Requests are sequential with a short pause.

## Build and verify

- `build.sh`: `scripts/ascat3_cn.py build` streams each bundle (no extraction),
  checks header, row count 60,623, and the gene_id/gene_name/chromosome/start/end
  sequence against the pinned sha256 `ebf821a7...` (GENCODE v36 order taken
  from probe file `0007e9c7-...`) over all 60,623 rows, requires the chrY rows
  to be exactly the trailing rows 60,058..60,622 and all blank, then writes
  `copy_number` of the first 60,058 rows as one byte per gene and applies the
  dedup rule. Output: `samples/<id>/gdc_tcga_ascat3_gene_copy_number_u8/<project>.<file_id>.bin`,
  index `index/<id>/samples.jsonl` (with GDC UUID, md5, project, barcode,
  missing count, called min/max), `filtered/<id>/build_stats.json` (value
  histogram, share of value 2, dropped duplicates per project),
  `filtered/<id>/dropped_duplicates.tsv` and
  `filtered/<id>/gene_order_gencode_v36.tsv` (reference coordinates).
- `verify.sh`: re-derives all 1,995 vectors with an independent line-split
  parser (same chrY and blank policy), re-applies the keep-first sha256 dedup on
  its own, checks that `dropped_duplicates.tsv` and the index file_id order
  match it (hard-coded expectation 1,886 kept / 109 dropped, so release drift
  fails), compares bytes and sha256, asserts no two emitted samples are
  identical, checks index fields (value_count 60,058) and manifest totals, and
  rejects degenerate output (>5% single-valued samples or <10 distinct values,
  over the emitted samples).

### Missing values

All 565 chrY genes are blank in 1,995/1,995 files (ASCAT3 on SNP6 does not call
chrY, regardless of sex), so the chrY rows are validated but not emitted; a
called chrY cell is fatal in both build and verify. In the emitted rows, a
blank `copy_number` -> **255** (declared sentinel): ~240 genes in
centromeric/acrocentric gaps (mostly chr21p), about 0.40% of cells. The 20%
blank limit per file is applied to all 60,623 rows. Non-integer tokens,
negatives and values >= 255 are fatal (realized maximum 143). min_copy_number and max_copy_number equal copy_number on nearly every
row and are not emitted.

## Expected statistics and caveats

- Realized value shares: 2 = 54.5%, 4 = 17.5%, 3 = 13.9%, 1 = 7.1%, 5 = 2.7%,
  6 = 2.6%, long tail of focal amplicons up to 143; missing (255) = 0.40%;
  5 single-valued samples.
- Piecewise-constant multi-level tracks: tens to hundreds of runs per 60,058
  genes; near-diploid tumors are dominated by 2, whole-genome-doubled tumors sit
  at 3-8 with focal amplicons up to tens.
- Fill warning (Strict v2, one value >= 80% in a sample): in many individual
  samples 2 dominates because 2 is the diploid baseline of near-diploid tumors
  (thyroid, AML, thymoma, low-purity pancreatic), which is the real signal, not
  padding. Over the series 2 is about 55% of cells. Samples are not
  cherry-picked to avoid the warning; only exact duplicates are removed.
- Algorithmic output (segmentation projected onto genes), not a raw instrument
  reading; it is the pinned GDC analysis product that downstream users consume.

## Run

```sh
bash staging/gdc_tcga_ascat3_gene_level_copy_number_u8/download.sh   # ~2.17 GB, 80 POST bundles
bash staging/gdc_tcga_ascat3_gene_level_copy_number_u8/build.sh
bash staging/gdc_tcga_ascat3_gene_level_copy_number_u8/verify.sh
```

Logs: `${DATA_DIR:-.data}/logs/gdc_tcga_ascat3_gene_level_copy_number_u8/`.
