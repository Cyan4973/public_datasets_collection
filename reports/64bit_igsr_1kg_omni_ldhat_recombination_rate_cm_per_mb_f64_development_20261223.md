# 1000 Genomes OMNI LDhat recombination-rate float64 development

## Outcome

I accepted `igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64`. It collects the whole IGSR
`technical/working/20130507_omni_recombination_rates` release, the population-specific
fine-scale genetic maps that A. Auton estimated with LDhat from the 1000 Genomes Phase 1 phased
OMNI haplotypes.

This is the first recombination-rate or genetic-map family in the corpus at any width. The
accepted IGSR recipes use different files and different quantities: accessibility-mask letters,
NYGC VCF PL, phased-panel alleles and BAM MAPQ. `wohns_unified_genealogy_node_time_f64`
holds tskit node ages, which are also a different quantity. Other genomic tracks in the corpus
(phyloP/phastCons/GERP conservation scores, GC content, coverage) are different quantities, so
the novelty is labelled `new_quantity`.

## Source and rights

- Source: https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/technical/working/20130507_omni_recombination_rates/
- Files: `README_omni_recombination_20130507` (1,721 bytes) plus 20 `<POP>_omni_recombination_20130507.tar`
  files (485,345,280 bytes). Each file is pinned by size, by the md5 in IGSR `current.tree`, and by a
  sha256 in `scripts/populations.tsv`.
- Method (from the README): LDhat `interval`, 2000-SNP windows overlapping by 200 SNPs, block penalty 5,
  22.5M iterations (sampled every 15k, 7.5M burn-in), windows spliced at overlap midpoints. rho = 4Ner was
  converted to per-generation cM/Mb with a per-population 4Ne fitted against the Kong et al. 2010 pedigree map.
- License: 1000 Genomes / IGSR open data (no SPDX). The IGSR disclaimer says the data are "available without
  embargo ... Use of the data should be cited in the usual way", and the EMBL-EBI terms of use apply. This is the
  same basis as four accepted IGSR recipes. The map README adds no restriction.
- The maps are population-level summaries with no individual-level data.

## Shape and conversion

- Natural record: one map file `./<POP>/<POP>-<chr>-final.txt.gz` per population × autosome.
  This gives 440 samples; the release has no chrX.
- Primary series `rate_cm_per_mb_f64`: the `Rate(cM/Mb)` column parsed with `float()` on the exact decimal
  text and written as little-endian IEEE-754 binary64 in file order. `repr()` reproduces the source text for
  every kept value.
- Missing-value policy:
  - All 415,353 `Filtered=1` rows carry exactly 0.0. They are dropped, and a non-zero value on such a row is fatal.
  - The terminal row of each file is dropped (440 rows) because it has no following interval.
  - NaN, inf, negative or malformed values are fatal, and no sentinel is written.
- Row accounting: 31,357,101 rows = 30,941,308 kept + 415,353 filtered + 440 terminal.
- Not emitted: Position (coordinates), Map(cM) (a cumulative curve), Filtered (a flag).

## Accepted output

- Samples: 440 (20 populations × 22 autosomes)
- Primary values: 30,941,308
- Primary bytes: 247,530,464
- Values per sample: min 18,209, median 67,478, max 160,313
- Global range: 2.02596742827e-05 to 305.50551461 cM/Mb. No zeros, negatives or non-finite values.
- Repeat-previous share per sample: 0.093 to 0.204, median 0.144 (LDhat block-penalty plateaus).
- Distinct share: 0.435 to 0.847.
- Largest single-value share: 0.45%.
- Strict v2: STRONG.
  - Nearest neighbour: `cfpb_hmda2023_lar_closing_costs_f64:hmda2023_lender_credits_f64` (fdist 0.2308, d_bf 0.0245, c_top3 0.50; not a clone).
  - best_bf 3.72 with `zl.tokenize_numeric_sorted`; production gap -25.0%.
  - No redundancy, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` re-run, PASS with no warnings.
- **verify.sh:** I ran it myself and it passed. The independent raw-ustar/zlib/tab-split parser
  re-derived all 440 samples byte for byte and checked index fields, the 20×22 scope, degeneracy
  limits, duplicates and the manifest totals.
- **Bytes:** I scanned all 440 samples with stdlib `struct`.
  - 0 float32-exact values, so float64 is the honest width for the 12-significant-digit decimals.
  - Index min/max match the stored doubles for every sample.
  - Spot distributions look like real recombination maps: CEU chr1 has median 0.33, mean 2.53, p99 53 and max 207 cM/Mb.
- **Population near-duplicates:** I parsed CEU against GBR, TSI, FIN, YRI and CHB on chr20 at shared SNP starts.
  - Log-correlation is 0.74 to 0.87 (shared hotspots), with 0 exact equal rates.
  - The 4Ne-rescaled rho ratio has an sd of log 1.05 to 1.40.
  - So these are independent LDhat runs, not rescaled copies.
- **Local-only build:** build.sh and the scripts make no network calls and contain no credentials.
- **Novelty:** `novelty.py` (run through a /tmp wrapper because an unrelated manifest URL crashes `urlparse`)
  finds no recipe, registry row or downstream entry for recombination or genetic maps. The breadth-key and
  archive queries return 0.
- **Rights:** I read the IGSR disclaimer and the downloaded README myself.
- **Caveats, acceptable:**
  - The values are MCMC posterior-mean model output: a published scientific product, not a local numericization.
  - The source is a 2013 GRCh37 `technical/working` directory, pinned by checksums.
