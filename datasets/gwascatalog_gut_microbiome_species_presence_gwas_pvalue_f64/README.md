# GWAS Catalog gut-microbiome species-presence GWAS p-values (float64)

The recipe collects per-variant association p-values from 16 deposited GWAS summary-statistics
files of the NHGRI-EBI GWAS Catalog publication **PMID 41688638**. That publication reports
gut-microbiome GWAS in the Swedish SCAPIS, SIMPLER and MOS cohorts (discovery n = 16,017). Each
selected study is a logistic presence/absence GWAS of one gut-microbial species. All selected studies
use the same 5,368,906-variant imputed Illumina panel. Each study file becomes one little-endian
float64 sample of 5,368,906 values in file row order (chromosome 1-22, 23 = X, then position).

## Source and license

- Files: `https://ftp.ebi.ac.uk/pub/databases/gwas/summary_statistics/{range}/{GCST}/{GCST}.tsv.gz`
  (GWAS-SSF v1.0, dated 2026-03-04). Each file has a pinned byte size and md5 in
  `scripts/selected_studies.tsv`. Each file's `md5sum.txt` and `-meta.yaml` (`data_file_md5sum`)
  must agree with the pinned md5.
- License: **CC0 1.0**. Every GWAS REST v2 study record carries
  `"terms_of_license":"https://creativecommons.org/publicdomain/zero/1.0/"`. At pin time all 1,572
  studies of the publication carried it. `download.sh` re-checks the record of each selected study
  and fails otherwise. The GWAS Catalog FAQ states that summary statistics are released under CC0 1.0.

## Selection

The publication has 1,572 studies. The recipe keeps only one trait level and one model: the
**679 "Gut microbiome species presence" studies** (`snp_count` 5,368,906,
GCST90670384..GCST90671291). The full list is pinned in `scripts/species_presence_accessions.txt`.
The following are excluded:

- abundance traits (linear model, 7,454,886 variants)
- presence traits at the genus, family, order, class, phylum, superkingdom and function levels

From the 679 accessions sorted in order, the recipe takes 16 evenly spaced ranks,
`round(k*678/15)` for k = 0..15. Each sample is a fixed 42.95 MB, so 16 samples give 687,219,968
bytes, well under the 1 GB cap. Study files are never split.

## Conversion

`scripts/gwas_pvalue.py build` streams each file through `zlib.decompressobj(31)` and restarts at
each member end. The files are multi-member gzip, and the first member holds only the header. The
script checks the exact 9-column header and takes the `p_value` column. It parses each token with
`float()`, including e-notation tokens such as `1e-04`, and writes binary64 little-endian.

Any of the following is fatal:

- an `NA`, empty, non-finite or out-of-[0,1] token
- a row without exactly 9 fields
- a row count other than 5,368,906

Each sample's index row records the accession, trait, md5, min and max (taken from the stored
float64), sha256, gzip member count, e-notation token count, zero count, and (chromosome, position)
order inversions. The inversions are recorded but not enforced, because the meta.yaml says
`is_sorted: false`.

`verify.sh` re-derives each sample through an independent path: `gzip.GzipFile` plus `struct`
packing. It compares bytes and sha256, re-checks the source md5, gzip member counts, min and max,
and the manifest totals. It also rejects degenerate samples: a value range under 0.5, few distinct
values, or duplicate samples.

## Novelty (honest)

This is new content in an existing modality, not a new modality. The nearest accepted family is
`ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64`, which holds association p-values stored as f64.
This family differs in four ways:

- It is a binary-trait GWAS over a genome-wide fixed panel. The eQTL family holds cis-eQTL tests
  on chromosome 21.
- Values have 4 significant digits, against 6 in the eQTL family.
- Values are near-uniform and dominated by the null, with no deep tails. The eQTL minimum is 1e-173.
- There is one value per variant. The eQTL tables repeat each variant across gene windows.

The realized per-study minima are 5.68e-09 to 3.183e-06. Every study has a maximum of exactly 1.0,
no zeros and no genomic order inversions.

Strict v2 (zlsim gate, run on the built output on 2026-12-22) returned verdict OK and found the
recipe not redundant. Its own best ratio is 4.65x. The nearest neighbour is
`oedi_tts_pv_system_size_dc_kw_f64`, at fdist 0.160 against a threshold of 0.15, so the margin is
small. The eQTL p-value family is not among the 10 nearest neighbours.

## Run

```bash
bash staging/gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64/download.sh   # ~1.48 GB
bash staging/gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64/build.sh
bash staging/gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64/verify.sh
```

The EBI FTP host often returns 000/503 through proxies. `download.sh` therefore retries heavily
and resumes partial `.part` files (`curl -C -`, stall-based abort, no `--max-time` on big
transfers).
