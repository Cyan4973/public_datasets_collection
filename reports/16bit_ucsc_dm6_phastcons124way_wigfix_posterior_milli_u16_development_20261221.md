# UCSC dm6 phastCons124way wigFix milli-unit uint16 development

## Outcome

Accepted `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16`. It holds per-base PHAST phastCons posterior probabilities that a base lies in a conserved element. The posteriors come from the UCSC multiz124way alignment of 123 insect genomes to *D. melanogaster* dm6. The values come from the published 3-decimal wigFix text and are stored as the exact milli-unit integers (0..1000) that the text denotes.

**Novelty.** This is `new_content_same_modality`.
- phastCons posteriors already exist in the corpus as the hg38 100-vertebrate 7-bit per-block-scaled `.wib` codes (`ucsc_hg38_phastcons100way_wib_conservation_codes_u8`).
- This recipe uses a different genome, alignment and source file, and keeps the exact published 0.001 lattice, which needs more than 8 bits.
- It is a different statistic from the accepted `ucsc_dm6_phylop124way_wigfix_conservation_milli_i16`, which uses the same alignment. phyloP is a signed per-site −log10 p-value; phastCons is a smoothed two-state HMM posterior. This mirrors the hg38 precedent, where phastCons was accepted next to phyloP.

**Breadth.** Strict v2 measured `STRONG`.
- Candidate: best_bf 2.26, top op `zl.delta_int`, transformer gap −2.14%.
- Nearest family: local `zenodo_sanger_abif_i16:sanger_processed_dye_trace_i16` (fdist 0.400, d_bf 0.114, c_top3 0.187). It is not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** `hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/<chrom>.phastCons124way.wigFix.gz` for chr2L, chr2R, chr3L, chr3R, chr4, chrX and chrY, all dated 2018-12-20.
- **Pinning:** 124,162,936 compressed bytes. Each file is pinned by size and by the MD5 in the directory's `md5sum.txt`, whose SHA-256 is pinned (`39306db8…328d050`). `download.sh` also runs `gzip -t`, logs each file's SHA-256, and runs a strict full parse.
- **Rights:** UCSC's free-use statements; there is no SPDX identifier.
  - `phastCons124way/README.txt`: "All the files in this directory are freely available for public use."
  - `genome.ucsc.edu/conditions.html`: the annotation data is "freely available for any use", with credit to the contributor. phastCons124way is a UCSC-generated track, not an external collaborator track.
  - This is the same basis as the accepted hg38 phyloP/phastCons and dm6 phyloP recipes.
- **Citation:** Siepel et al. 2005 (PHAST phastCons) and the UCSC Genome Browser.

## Shape and conversion

- **Natural record:** one wigFix `fixedStep chrom=<c> start=N step=1` section (optional `span=1`), i.e. one contiguous aligned stretch.
  - Sections under 1,000 bases are dropped and counted: 1,947 sections, 813,209 bases (0.67% of 121,966,505).
  - The 10 sections that begin exactly where the previous one ends are kept as separate samples, never concatenated.
- **Values:** every value line must match `^[01]\.[0-9]{3}$`. It is converted as `int*1000 + frac` by integer arithmetic and written as uint16 little-endian.
- **Fatal errors:** values above 1000, malformed headers, step or span other than 1, other chromosomes, and overlapping or empty sections.
- **Exclusions:** chrM, chrUn_* and *_random are not fetched.
- **Representation:** `native_numeric`, a lossless re-typing of the published decimals, the same scheme as the dm6 phyloP recipe.

## Accepted output

- **Samples:** 3,608 (chr2L 439, chr2R 840, chr3L 749, chr3R 642, chr4 68, chrX 500, chrY 370)
- **Primary values:** 121,153,296
- **Primary bytes:** 242,306,592
- **Sample length:** minimum 1,001, p10 1,369, median 4,763.5, p90 105,597, maximum 1,009,678
- **Values:** all 1,001 levels 0..1000 occur. Mean 532.9, median 715, 56.9% above 255.
- **Shares:** mode 1000 at 30.5%, value 0 at 16.7%. The median per-sample mode share is 20.9%. 6 samples have a mode share of 80% or more (largest: chr3L:24062551 at 93.6%). No sample is constant.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** the judge's own run of `verify.sh` returned VERIFY OK (21 s).
  - It decodes with raw zlib and `round(float*1000)` plus an exact-text round trip, sharing no code with the builder.
  - It compares all 3,608 samples byte for byte and checks the index fields, sample order, stray files and manifest totals.
- **build.sh:** it re-checks the size and MD5 of local downloads, then parses them. grep found no curl, wget, http or urllib in build.sh, verify.sh or scripts/.
- **Independent Decimal re-parse:** `Decimal(text)*1000` on 8 samples (chr4 and chrY: first, middle, last and largest) matched the stored bytes exactly.
- **Value structure:**
  - Per-sample lag-1 autocorrelation is 0.70 / 0.91 / 0.99 (p05 / p50 / p95), and the share of repeated adjacent values is 0.16 / 0.27 / 0.46. This fits a smoothed posterior.
  - Abrupt 0↔1000 jumps occur on 3.6% of adjacent pairs. They are spread evenly over genomic positions, so they are not compute-chunk artifacts. One was confirmed in the source text (chr2L 1-based 7862 = 0.040, 7863 = 0.990).
- **Width:** 56.9% of values are above 255 and all 1001 levels occur. uint16 is the smallest integer container that holds them, so the width is not hollow.
- **Not a derived view of phyloP:** 3,509 of 3,608 samples share coordinates with the dm6 phyloP recipe.
  - On 8 matching sections (23,893 bases), Pearson is 0.49.
  - One phyloP value maps to a median of 1 and a maximum of 183 distinct phastCons values, so phastCons is not a function of phyloP.
  - Strict v2 puts phyloP farther away than fdist 0.40.
- **Duplicates:** 4 byte-identical groups (11 samples, 18,073 values, 0.015%). They are the same genuine upstream tandem-repeat loci the phyloP judge documented: chrX 23.1 Mb, chr2L 23.25 Mb and chr3L 27.3–27.7 Mb.
- **Rights:** the judge read the downloaded README.txt and conditions.html. The scripts contain no credentials, and the data has no personal content.
- **Novelty:** checked with `novelty.py` (`--type`, `--instrument`, `--archive`, `--vocabulary`, `--list-width 16`) and a grep of the manifests.
  - Conservation families: hg38 u8 `.wib` codes (phyloP and phastCons), dm6 phyloP i16, and Ensembl GERP f32. Nothing matches downstream.
  - Tool issue: `novelty.py --url` crashed again on a malformed URL in another recipe (`ValueError: Invalid IPv6 URL`), so the URL check was done by grep.
- **Minor documentation note (not blocking):**
  - The README and builder summary describe section boundaries as "the same" as the phyloP recipe. That holds for chr4 and chrY. Overall, 3,509 of 3,608 coordinates match: phyloP keeps 129 abutting sections, phastCons 10.
  - The README still calls the phyloP recipe a "draft", but it is now accepted.
