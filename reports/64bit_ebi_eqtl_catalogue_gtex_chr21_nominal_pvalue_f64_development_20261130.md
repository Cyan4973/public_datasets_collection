# EBI eQTL Catalogue GTEx v8 chr21 nominal cis-eQTL p-value float64 development

## Outcome

Accepted `ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64` after one repair cycle.

The family holds genetic association statistics: the nominal cis-eQTL p-value of each distinct tested (gene, variant) pair. No eQTL, GWAS or summary-statistics family exists locally or downstream at any width. The driver's similarity measurement (zlsim) rated it novel (OK); the nearest family is `mdpl2_nbody_dm_particle_xyz_f64` at distance 0.0869.

The first judge pass asked for one repair. The upstream all-pairs table repeats a (molecular_trait_id, variant) test once per dbSNP rsID, and those copies were inflating the output by 3.3–3.8%. The repair removes them in both build and verify and documents the removal.

## Source and rights

- Source: EBI eQTL Catalogue release 7 summary statistics, study QTS000015 (GTEx v8), gene-expression (`ge`) datasets QTD000116 … QTD000356 (step 5, 49 tissues), selected from `dataset_metadata_r7.tsv` (sha256 `70b0b6ea…`) and pinned with exact file and index sizes in `scripts/gtex_ge_datasets.tsv`.
- Files: `QTDxxxxxx.all.tsv.gz` (BGZF, tabix-indexed, 2.6–4.0 GB each, 168 GB total) and `.tbi` indexes (2023-04-06).
- License: CC BY 4.0. The eQTL Catalogue License page states: "All eQTL Catalogue code is distributed under Apache 2.0 license and all its data is distributed under Creative Commons Attribution 4.0 International License." `download.sh` re-checks this sentence on every run.
- Attribution: Kerimov et al., Nat Genet 2021, and PLoS Genet 2023; GTEx Consortium, Science 2020.
- Safety: aggregate per-test summary statistics only; no individual-level genotypes or expression values.

## Shape and conversion

One natural record is the chromosome-21 block of one tissue's all-pairs table. Its BGZF virtual-offset range comes from the tabix index, after checking the preset, the pseudo-bin agreement and that no other contig overlaps. `download.sh` fetches only `[start block, end block + 65535]` with resumable range requests and checks the HTTP status and Content-Range total.

`build.sh` does the following:

- inflates every block, checking CRC32 and ISIZE;
- slices the text exactly at the virtual offsets;
- requires 19 fields, chromosome `21` and non-decreasing position in every row;
- requires the raw row count to equal the TBI mapped count;
- emits column 9 `pvalue` as `<d`.

Rows are processed in this order: structural checks, then rsID duplicate removal, then the NA check. A repeated (molecular_trait_id, variant) key at the same position is skipped, and a repeat that differs in any of columns 1–18 is fatal. The invariant `value_count == tbi_rows − rsid_duplicate_rows_skipped − na_pvalues_skipped` is enforced.

`verify.sh` re-decodes with a separate path (per-member gzip, offset arithmetic, and duplicate detection against the previous row only). It compares the output bytes, index fields, counts, totals and the size-cap policy.

Float64 is required by the tail. The source prints 6 significant digits, so the bulk would round-trip through float32, but 15,402 values lie below the float32 minimum normal (1.18e-38), down to 1.42329e-173.

## Accepted output

- Samples: 49 (all GTEx v8 `ge` tissues, none dropped for the cap)
- Raw chr21 rows: 100,035,758
- rsID duplicate rows removed: 3,402,539 (3.40%; 3.27–3.77% per tissue)
- NA p-values: 0; exact zeros: 0
- Primary values: 96,633,219
- Primary bytes: 773,065,752
- Minimum sample: 1,349,931 values (blood)
- Median sample: 1,965,117 values
- Maximum sample: 2,867,541 values (testis)
- Values below the float32 minimum normal: 15,402 (40 of 49 tissues)
- Global range: [1.42329e-173, 1.0]
- Download: 2,301,526,065 bytes (2,190,719,153 B of chr21 ranges, 107,467,627 B of tabix indexes, 3,211,264 B of header blocks, plus metadata and the license page)

## Judge checks

- `gate.py`: PASS with no warnings (values 96,633,219; bytes 773,065,752; 49 samples; median 1,965,117).
- I re-ran `verify.sh`: exit 0, `selftest_ok`, all 49 tissues byte-identical to the separate decoder, `verify_ok samples=49 total_bytes=773065752 dropped=[]`. `build.sh` uses only local `.data/` files; the download log has no warnings or curl retries.
- Duplicate removal, checked a third way: my own decoder (zlib wbits=31 member walk, global per-tissue (gene, variant) set, no adjacency assumption) reproduces the stored bytes exactly for QTD000116, QTD000261 and QTD000336:

  | Tissue | Raw rows | Duplicates removed | Disagreeing copies | Non-adjacent copies |
  |---|---|---|---|---|
  | QTD000116 | 2,182,559 | 72,157 | 0 | 0 |
  | QTD000261 | 1,732,482 | 65,352 | 0 | 0 |
  | QTD000336 | 2,966,249 | 98,708 | 0 | 0 |

  At most 6 copies of one test appear, and the kept count equals the number of distinct keys.
- Value checks with `struct` on 7 samples:
  - all values lie in (0, 1];
  - each tenth above 0.1 holds about 9.3–10.3%, and the excess below 0.1 is 10.8–14.2%;
  - −log10 p at q99.9 runs from 3.8 (kidney, n=73) to 24 (blood, n=670);
  - the top value's share is at most 1e-4, and the back-to-back identical fraction is now about 0.1%;
  - 200k of 200k values round-trip at 6 significant digits, and only 6–22 per 200k are exactly representable in float32.
- Repeated p-values: the remaining distinct fraction of 0.33–0.50 is genuine LD. In kidney, all 233,768 within-gene repeated-p groups are distinct variants, 99.6% share `ma_samples` and 95% share beta/se.
- Rights: I read the downloaded license page and the CC BY 4.0 data grant is present. No credentials are in any script.
- Novelty: `novelty.py` (URL, terms, `--type`, `--instrument`, `--archive`, `--vocabulary`) finds no comparable recipe, registry, ledger or downstream entry. The only same-host hits are unrelated EBI datasets (Pfam, MetaboLights, EMPIAR).
