# Rfam 15.2 cmsearch hit E-value float64 development

## Outcome

Accepted `ebi_rfam152_full_region_cmsearch_hit_evalue_f64`, built from the immutable official Rfam 15.2 release on EMBL-EBI. It is the first Rfam/Infernal family in the corpus. Each value is the statistical significance (E-value against Rfamseq) of one genomic hit of an RNA-family covariance model, as computed by Infernal `cmsearch` during the Rfam build.

This family is distinct from:

- `pfam_profile_hmm_match_emissions_f32`, which holds fitted protein profile parameters;
- `pfam_seed_alignments_u8`, which holds alignment symbols;
- the f64 association p-value families `ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64` and `gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64`. Those are near-uniform null-dominated p-values with 4 to 6 digits. These E-values have 2-digit mantissas over about 300 decades, a printed-underflow zero mass in the rRNA families, and values above 1.

Strict v2 does not place the p-value families among the nearest neighbours.

## Source and rights

| File | Bytes | SHA-256 | Role |
|---|---|---|---|
| `Rfam.full_region.gz` | 122,175,133 | `e398aa5dc45bc95c5bd8023a085278f1a0d1fc04649f95f1b3e891c1645404fd` | Source of the emitted column |
| `database_files/family.txt.gz` | 406,386 | `e38f4727...692423` | `num_full` cross-check only |
| `COPYING` | 601 | `7ec9566c...f9a90a` | Licence statement |

- Release directory: `http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/`
- `Rfam.full_region.gz` has no published checksum, so its hash is pinned from the first validated download.
- Licence: CC0 1.0. The release `COPYING` says: "Rfam is freely available under the Creative Commons Zero ("CC0") licence." `download.sh` checks that sentence.

## Shape and conversion

- Natural record: one Rfam family, meaning the hit list of one covariance-model search against Rfamseq.
- One sample is the `evalue_score` column (decimal `%.2g` text, a MySQL varchar) of every row of that family, in file row order. Each value is parsed with correctly rounded `float()` and written as raw little-endian IEEE-754 binary64.
- Both `full` and `seed` rows are kept. The seed rows (6,619 in the whole file) are separate hits from the same search; none duplicates a full-row region.
- `bit_score` is a deterministic sibling of the E-value and is not emitted. Neither are coordinates, flags or accessions.
- Float64 is the native-fitting width: 175,918 kept values lie below the float32 normal minimum, down to 1e-296.
- Families with fewer than 1,000 rows (3,841 families) fall below the per-sample floor and are excluded, as in the Pfam precedent. The 133 families with no hits produce nothing.

## Accepted output

- Source rows: 9,829,886 (9,823,267 `full` + 6,619 `seed`) in 4,203 families. The `full` count equals `family.txt` `num_full` for every family.
- Primary samples: 362
- Primary values: 9,393,869 (95.6 % of all hits)
- Primary bytes: 75,150,952
- Sample size: minimum 1,009, p25 1,326, median 1,991, p75 4,208, maximum 5,335,982 values. The maximum is RF00005 tRNA, 42.7 MB, kept whole.
- Value range: 0 to 1000.
  - There are no NaN, inf, negative or binary64-subnormal values.
  - 108,717 printed `0` values (Infernal underflow) are confined to RF00177, RF02541, RF01960, RF02543, RF02540 and RF02542, at most 47.8 % of any family.
- Aggregate SHA-256: `3b88f901be26d4ab8539070d036b9cda4c76b30b4b1d61630e3e5586e6f6c287`
- Strict v2: OK.
  - best_bf 4.59x, top operation `zl.tokenize_numeric_sorted`, gap_pct -3.2.
  - Nearest neighbour: `cfpb_hmda2023_lar_closing_costs_f64:hmda2023_lender_credits_f64` at fdist 0.209 (d_bf 0.23).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It re-derives all 362 family SHA-256s from the gzip with a separate bytes-level parser, checks selection both ways and the `num_full` cross-check, and checks the source and family-table hashes against the manifest.
- **Bytes:** I decoded samples with `struct`.
  - First values match the source text (1.1e-18, 2.7e-21, ...).
  - Significant digits: 8.36 M values with 2, 0.92 M with 1 (trailing zero dropped by `%.2g`), and 108,717 zeros.
  - No duplicate sample hashes.
  - The highest mode shares (RF03673 mir-2822 at 78 %) and adjacent repetition (CRISPR direct-repeat families RF01315 to RF01352, up to 95 %) come from naturally repeated identical elements, not from degeneracy.
  - The fewest distinct values is 35, in RF01352.
- **Seed rows:** I confirmed that no seed row repeats a full-row region.
- **Row order:** I checked the README's claim that rows are ordered by accession, then position. It holds except for 0.17 % of rows, which looks like a strand-coordinate effect. File order is preserved exactly.
- **Rights:** I read `COPYING` myself (CC0). The scripts contain no credentials; downloads are anonymous curl. The data contains no personal data.
- **Novelty:**
  - `novelty.py --terms` found no Rfam, Infernal or cmsearch matches in recipes, the registry, the ledger or downstream.
  - `--type`/`--instrument`/`--archive` found 0 of each.
  - `--url` crashes on an unrelated manifest URL, so I grepped the manifests for `databases/Rfam` instead and found only this staging recipe.
  - The label is `new_source` rather than `new_modality`, because f64 significance statistics (the p-value families) already exist.
