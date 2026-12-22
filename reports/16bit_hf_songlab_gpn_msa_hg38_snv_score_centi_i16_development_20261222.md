# GPN-MSA hg38 SNV variant-effect score int16 development

## Outcome

Accepted `hf_songlab_gpn_msa_hg38_snv_score_centi_i16`: GPN-MSA variant-effect scores for every scored single-nucleotide variant inside 208 human gene loci, stored as exact int16 centi-units.

GPN-MSA (Benegas et al., *Nature Biotechnology* 2025) is a DNA language model conditioned on the 100-way vertebrate multiz alignment. Its score is log P(alt) − log P(ref) at a hg38 position. Negative values mean the alternate allele is disfavoured, i.e. predicted deleterious.

This is the corpus's first variant-effect prediction family. The nearest local material is the per-base conservation tracks: `ucsc_hg38_phylop100way`/`phastcons100way` (u8 WIB codes), `ucsc_dm6_phylop124way_wigfix_conservation_milli_i16` and the Ensembl GERP f32. Those give one phylogenetic-model value per base. GPN-MSA gives three allele-specific language-model log-likelihood ratios per base. The only earlier attempt at variant-effect material, `deepmind_alphamissense_substitution_scores_f32`, is blocked on a license conflict.

## Source and rights

- Source: Hugging Face dataset `songlab/gpn-msa-hg38-scores`, pinned at repo commit `cf1718a926db35d078bcb08b9dcebc803494bf37` (lastModified 2025-01-02).
  - `scores.tsv.bgz`: 37,274,961,495 B, LFS sha256 `8ecfbc0553f5…41b4ef`. It is never fetched whole: there is one HTTP Range request per gene.
  - `scores.tsv.bgz.tbi`: 2,782,844 B, sha256 `6b5241c2…deb445`, equal to the LFS oid.
  - `README.md` (the dataset card): 2,318 B, sha256 `620b2be5…19a4`.
- License: **MIT**.
  - The card front matter at the pinned commit reads `license: mit`, and `download.sh` re-checks that line.
  - The live HF API reports `cardData.license = mit`, tag `license:mit`, not gated, not private.
  - The grant is on the dataset repository that holds the score table and index themselves.
- Auxiliary input: UCSC hg38 `database/refGene.txt.gz` (8,668,756 B, sha256 `58fbc18d…9756`).
  - It is used only to derive and re-check the committed gene list; no refGene values are emitted.
  - It is covered by the UCSC free-use statement already relied on by the accepted `ucsc_hg38_*` recipes.
- Safety: these are model predictions over the reference genome. No individuals, genotypes or personal data are involved, and no credentials are used.

## Shape and conversion

- **Natural record:** one gene locus. A sample is every scored SNV row between refGene txStart+1 and txEnd of one gene. The dataset card documents this per-region query unit ("Query a specific region (e.g. BRCA1)").
- **Gene selection** (`discover.py`, deterministic, re-derived exactly in download, build and verify):
  - transcripts on chr1–22, X and Y only;
  - transcripts grouped by symbol; symbols on more than one chromosome, or whose transcripts do not form one contiguous cluster, are dropped;
  - spans of 30 kb–1.5 Mb are kept, giving 9,581 eligible genes;
  - every 48th eligible gene in genome order, starting at index 24, is taken; picks that overlap the previous pick are skipped.
  - Result: 208 non-overlapping loci on 22 autosomes plus X. No eligible chrY gene falls on the stride.
- **Byte ranges:**
  - computed from the TBI bins and the 16 kb linear index, with a 131,072 B tail margin;
  - pinned in `genes.tsv`;
  - per-range sha256 pinned in `range_sha256.tsv`.
- **Decoding:**
  - BGZF members are walked with CRC32 and ISIZE checks; a trailing incomplete member is ignored.
  - Decoding starts at the record boundary given by the first virtual offset.
  - Rows are kept strictly when chrom equals the gene chromosome and start ≤ pos ≤ end.
- **Value:** the score text must match `-?d+.dd`. The value is sign × (integer part × 100 + fraction), packed as `<h`. The 0.01 lattice is kept exactly, with no float rounding.
- **Fatal conditions:** a score without exactly 2 decimals, int16 overflow (no clipping), a position without exactly 3 alt rows, and a range that ends inside its gene.
- **Ordering:** position-major, then the three non-reference alleles in A/C/G/T order. All three values are the same quantity (the LLR of each alt allele), so the native row order is kept.
- **Emitted series:** only the score is a series; positions, alleles and gene IDs are not emitted.

## Accepted output

- Primary samples: 208 (one per gene locus, 23 chromosomes)
- Primary values: 87,940,827
- Primary bytes: 175,881,654
- Values per sample: minimum 90,720, median 219,409.5, maximum 2,797,830
- Gene spans: 30,240 to 932,610 bp (median 72,343 bp)
- Value range: −1402 to 1109 centi (−14.02 to 11.09)
- Values outside the int8 range: 64.75%
- Scored-position fraction per locus: at least 0.996419; median 1.0
- Download: 454.7 MB in total (443,234,115 B of ranges plus the index, the card and refGene)

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Reproducibility:**
  - I ran `verify.sh` myself and it succeeded: 208 samples verified byte for byte by an independent zlib gzip-mode decoder and string parser.
  - `genes.tsv` re-derived exactly.
  - All 208 range sha256 values matched both `ranges.sha256` and the committed `range_sha256.tsv` (I confirmed the two files are identical with `diff`).
  - `build.sh` and `verify.sh` contain no network calls.
- **Bytes:**
  - Read 10 spread samples with `struct`. Per sample: 1,156–1,936 distinct values, mode share about 1.6%, mean −0.9 to −2.9, sd 1.2 to 2.5. Globally, 50% of values lie in [−2.00, −1.01], the neutral baseline.
  - Correlation between alt slots is 0.69–0.89, and lag-1 correlation is 0.65–0.83.
  - No duplicate sample hashes.
  - `first_pos == gene_start` and `last_pos == gene_end` for all 208 samples.
  - For PLEKHG5 I decoded the raw range with Python's `gzip` module: the text scores `0.02 1.70 0.13 -0.24 0.85 -0.30 -1.50 -1.71 -1.75` equal the stored `2 170 13 -24 85 -30 -150 -171 -175`.
- **Rights:**
  - Read the pinned card myself (sha matches; `license: mit`).
  - Probed the HF API: commit `cf1718a9`, license mit, `gated=False`.
  - Grepped the scripts: no tokens or credentials.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in an unrelated recipe, so I grepped the manifests, registry and ledger for `songlab`/`gpn-msa` directly: only this candidate appears.
  - `--terms` found nothing downstream; the only hits are an incidental "gpn" substring in an OpenNeuro EEG recipe and the blocked AlphaMissense row.
  - `--type`/`--instrument`/`--archive` all return 0.
  - The vocabulary has no variant-effect type.
- **Breadth:** Strict v2 verdict OK.
  - Nearest family: `tr_train:chbmit_f7_t7_1d_var` at fdist 0.196, d_bf 14.2%.
  - Production-model gap −0.13%.
  - No redundant, sibling, fill or interleave flags.
- **Minor notes (not blocking):**
  - Each build regenerates `scripts/__pycache__`; it is covered by `.gitignore`.
  - Gene-dense chromosomes contribute more loci because the stride runs in genome order. This is documented and keeps the samples homogeneous.
