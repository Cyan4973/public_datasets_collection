# GWAS Catalog gut-microbiome species-presence GWAS p-value float64 development

## Outcome

Accepted `gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64`. It holds the per-variant association p-values of 16 deposited GWAS summary-statistics files from NHGRI-EBI GWAS Catalog publication PMID 41688638. That publication reports gut-microbiome GWAS of the SCAPIS, SIMPLER and MOS cohorts (discovery n = 16,017). Each sample is one logistic presence/absence GWAS of one gut-microbial species.

This is new content in an existing modality (`genetic_association_statistics`), not a new modality. The only family with the same measurement type is `ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64`, which has a downstream mirror `gtex_ge_chr21_nominal_pvalue_f64`. The two families differ as follows:

| | This family | eQTL family |
|---|---|---|
| Archive | GWAS Catalog summary statistics | eQTL Catalogue |
| Test | Binary-trait logistic GWAS over a genome-wide panel | QTLtools cis-eQTL on chromosome 21 |
| Precision | 4 significant digits | 6 significant digits |
| Tail | Shallow (minimum 5.68e-09) | Down to 1e-173 |

Strict v2 confirms they are distinct on the bytes.

## Source and rights

- Files: `https://ftp.ebi.ac.uk/pub/databases/gwas/summary_statistics/{range}/{GCST}/{GCST}.tsv.gz` (GWAS-SSF v1.0, dated 2026-03-04, multi-member gzip with 214 members, the first holding only the header).
- Selection: from the 679 "Gut microbiome species presence (...)" studies (GCST90670384..GCST90671291, `snp_count` 5,368,906), take ranks `round(k*678/15)` for k = 0..15.
- Pinning: each file's byte size and md5 are pinned in `scripts/selected_studies.tsv`, and each pin is cross-checked against `md5sum.txt` and the `data_file_md5sum` field of `-meta.yaml`.
- Download: 1,483,979,463 sumstats bytes plus small API/YAML/md5 files.
- License: CC0 1.0.
  - Every GWAS REST v2 study record carries `terms_of_license = https://creativecommons.org/publicdomain/zero/1.0/`. The download-time listing found this as the only value across all 1,572 studies of the publication.
  - `download.sh` fails if any selected study's record differs.
  - The GWAS Catalog FAQ (A6, H7) says summary statistics are released under CC0 1.0 unless the study page says otherwise.
- Safety: only aggregate per-variant statistics are used; there are no individual-level data.

## Shape and conversion

- Natural record: one study summary-statistics file. One sample holds all 5,368,906 variant rows in file order (chromosome 1-22, then 23 = X, then base-pair position). Zero order inversions were observed.
- Field: the native GWAS-SSF column `p_value` (column 8). The decimal text is parsed with Python `float()` (correctly rounded binary64) and written as little-endian IEEE float64.
- No other columns are emitted, and there are no auxiliary series.
- Missing-value policy: an NA, empty, non-finite or out-of-[0,1] token is fatal, as are a wrong field count and a row count other than 5,368,906. None occurred, and there are no zero p-values.
- Excluded traits, so the family stays one trait level and one model:
  - abundance traits (linear model, 7,454,886 variants)
  - presence traits at the genus, family, order, class, phylum, superkingdom and function levels
- Width: the source is decimal text with an open exponent range. Only about 0.14% of values are float32-exact. Binary64 is the conventional parse target, as in the accepted eQTL p-value family, and no narrower binary source exists.

## Accepted output

- Primary series: `species_presence_gwas_pvalue_f64` (float64, ieee754, little-endian)
- Samples: 16 (each 5,368,906 values, 42,951,248 bytes)
- Primary values: 85,902,496
- Primary bytes: 687,219,968
- Per-study range:
  - minimum between 5.68e-09 (GCST90670478) and 3.183e-06 (GCST90670617)
  - maximum exactly 1.0 in every study
- E-notation tokens per study: 489 to 1,133. Gzip members per file: 214.
- Strict v2: verdict OK, not redundant, no sibling clones, no fill warnings, no interleave warnings.
  - Own best ratio 4.65x, top operation `zl.tokenize_numeric_sorted`, gap_pct 0.14.
  - Nearest neighbour: `oedi_tts_pv_system_size_dc_kw_f64` (fdist 0.160, d_bf 0.176, c_top3 0.309).

## Judge checks

- `python3 tools/autocollect/gate.py`: PASS with no warnings. 16 samples, median 5,368,906 values.
- `bash verify.sh`, re-run by the judge: `verify_ok samples=16 total_bytes=687219968`.
  - It re-derives each sample through an independent `gzip.GzipFile` + `struct '<d'` path.
  - Bytes, sha256, stored min/max, gzip member count and manifest totals all match.
- `build.sh` reads only pinned local files under `.data/downloads` using `python3 -I`, and makes no network calls.
- Bytes, inspected with `array`/`struct` on 4 samples:
  - About 32k distinct values per 5.37M, the 4-significant-digit lattice.
  - Means 0.492-0.499. Deciles 0.098-0.110, with the first decile slightly enriched (association signal).
  - 259-284 exact 1.0 values per study. Rounding p > 0.99995 predicts about 268.
  - Lag-1 correlation about 0.42 (LD structure). Mode share 0.0003.
  - Binary64 exponent bit patterns match uniform data on (0,1].
- Cross-study check at the same 1M positions: correlation between -0.008 and 0.014, equal fraction about 1e-4 (chance level). The samples are independent, not near-duplicates.
- Source text: the first rows of GCST90671016 (0.2097, 0.2501, 0.2793, 0.236, 0.3223) match the stored values. The 276 occurrences of the `1` token equal the stored count of 1.0 values.
- Rights:
  - The judge fetched the live API record for GCST90671291 and read all 16 downloaded records; each shows `terms_of_license` = the CC0 URL.
  - The download log's listing check reports the CC0 URL as the only license across all 1,572 studies.
  - The judge fetched the GWAS Catalog FAQ, which confirms the CC0 1.0 statement.
- Novelty:
  - `novelty.py --url` for the GWAS FTP and API paths: no match.
  - `--type genetic_association_statistics`: only the eQTL family.
  - Instrument and archive: no match.
  - Registry: no earlier GWAS sumstats attempt. The removed `gwas_catalog_studies` metadata recipe is a different shape, and the case law names GWAS association statistics as valid dense material.
- Volume: 16 of 679 whole study files. The 1 GB cap allows at most 23 whole files, and the output is far above the roughly 100 MB downstream need. Files are not sharded.
