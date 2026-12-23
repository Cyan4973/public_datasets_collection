# 1000 Genomes Phase 1 OMNI LDhat genetic maps: recombination rate (cM/Mb, float64)

Fine-scale, population-specific recombination rates from the 1000 Genomes
Phase 1 phased OMNI haplotypes, estimated by Adam Auton with LDhat and
released on the IGSR FTP in May 2013
(`technical/working/20130507_omni_recombination_rates`). For each of the 20
populations and each of the 22 autosomes, one map file lists every phased
OMNI SNP with `Position(bp)`, `Rate(cM/Mb)`, `Map(cM)` and `Filtered`. This
recipe emits only the `Rate(cM/Mb)` column, one float64 sample per map file.

- Source: https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/technical/working/20130507_omni_recombination_rates/
- Data date and assembly: **2013 release, GRCh37 coordinates**. The positions
  are not emitted, but the SNP grid is the GRCh37 Phase 1 OMNI panel.
- Scope: the whole release, 20 populations (ACB ASW CDX CEU CHB CHS CLM FIN
  GBR GIH IBS JPT KHV LWK MKK MXL PEL PUR TSI YRI) x 22 autosomes = 440
  samples. About 485 MB to download.

## License

There is no formal license text. The basis is the one used by the accepted
`igsr_1kg_grch38_strict_accessibility_mask_codes_u8`,
`igsr_1kg_nygc30x_vcf_genotype_pl_u16` and `bam_read_mapq_u8` recipes. The
IGSR disclaimer (https://www.internationalgenome.org/IGSR_disclaimer) says:
"Data from the 1000 Genomes Project is now available without embargo,
following the final publication from the project. Use of the data should be
cited in the usual way". The map README adds no restriction. The maps are
population-level summaries and contain no individual-level data.

Cite: A. Auton, `README_omni_recombination_20130507` (IGSR, 2013); the 1000
Genomes Project Consortium, Nature 491:56-65 (2012); Auton & McVean, Genome
Res 17:1219 (2007) for the LDhat interval method; Kong et al., Nature
467:1099 (2010) for the pedigree map used for scaling.

## Method, from the README

LDhat `interval` was run on each population separately: 2000-SNP windows
overlapping by 200 SNPs, block penalty 5, 22.5 M MCMC iterations sampled
every 15,000 with 7.5 M burn-in, and windows spliced at overlap midpoints.
LDhat estimates rho = 4Ner. Rates were binned at 5 Mb and regressed against
the Kong et al. (2010) pedigree map. The slope gives 4Ne (Ne ranges from
8,316 for PEL to 18,861 for LWK), which converts rho to per-generation
cM/Mb.

This is **model output** (an MCMC posterior-mean rate field), not a direct
measurement. It is the project's published product and is used directly by
phasing and imputation tools.

## Homogeneity

One estimation pipeline, one SNP panel source (Phase 1 OMNI), one unit
(cM/Mb), one text format (12 significant digits) and one assembly. The 20
populations differ in their SNP sets (CDX chr1 has 100,992 rows, CEU chr1
119,839), in their fitted 4Ne and in biology. They are separate natural
records, not resamplings of one array. build.sh reports for each population
the distinct-value share, the repeat-previous share, the share of interval
starts shared with CEU and the share of identical rates at those shared
starts. verify.sh rejects byte-identical samples.

## Record boundary and conversion

- Natural record: one map file `./<POP>/<POP>-<chr>-final.txt.gz` inside
  `<POP>_omni_recombination_20130507.tar`. One sample per file, named
  `samples/<id>/rate_cm_per_mb_f64/<POP>_chr<NN>.f64`.
- Rows are tab-separated. The position is right-justified with leading
  spaces. Rates are parsed with `float()` on the exact decimal text, with no
  rounding, then written as little-endian IEEE-754 binary64 in file order. In
  CDX chr1, `repr()` of every parsed rate reproduces the source text exactly.
- Missing-value policy, enforced by both build and verify:
  - `Filtered == 1` rows hold the placeholder rate `0.0`. In CDX chr1 that is
    2,770 of 100,992 rows, in runs. They are dropped. A non-zero rate on a
    filtered row is fatal.
  - The final row of each file is dropped. `Rate` on row i describes the
    interval [pos_i, pos_{i+1}): the Map(cM) increments equal Rate x interval
    length to within about 3e-9 cM, and build checks this within 1e-4. The
    last SNP therefore has no interval, and its rate is 0.0 in CDX chr1.
  - NaN, inf, negative or malformed values are fatal. No sentinel is written.
- In the probed file, no zero rate is left after this policy.
- Not emitted: `Position(bp)` (coordinates), `Map(cM)` (the cumulative
  integral of Rate, a dense monotone curve) and `Filtered` (a flag).

## Probe (CDX chr1, a 1.5 MB range GET)

100,992 rows, 98,221 kept rates, range 6.1e-5 to 301.43 cM/Mb, 50,727
distinct of 100,992 raw values, about 20% equal to the previous value
(block-penalty plateaus). On the kept float64 bytes, zlib-9 gives 1.36x and
xz 2.00x.

## Realized output (build 2026-12-23)

- 440 samples (20 populations x 22 autosomes), 30,941,308 float64 values,
  247,530,464 bytes. Values per sample: 18,209 to 160,313, median 67,478.
- All 20 tars held exactly the 22 autosome members; every Filtered=1 row
  (415,353 in total) carried rate 0.0. After the policy no zero rate is left
  in any sample, and `repr(float(text))` reproduced the source text for every
  kept rate. Global range: 2.03e-5 to 305.51 cM/Mb.
- Distinct-value share per population: 0.549 (FIN) to 0.677 (LWK).
  Repeat-previous share: 0.107 to 0.175 (block-penalty plateaus).
- Near-duplicate probe against CEU: 70-97% of interval starts are shared (the
  OMNI panels overlap heavily, most of all among European populations), but the
  share of identical rates at shared starts is 0.0 for every population. The
  populations are independent LDhat runs, not rescaled copies of one array.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict STRONG, no
  redundancy, no fill or interleave warnings. The nearest neighbour is
  hmda2023_lender_credits_f64 (fdist 0.231, d_bf 0.025, c_top3 0.50, so not a
  clone). Best bruteforce ratio is 3.72 with top op `zl.tokenize_numeric_sorted`;
  the production gap is -25.0%.

## Files

- `scripts/populations.tsv`: the 20 populations, the README Ne values, and
  each tar's size and md5 (from the IGSR `current.tree` inventory), plus its
  sha256, recorded by the first download (2026-12-23, md5 matched) and now
  enforced by download.sh.
- `scripts/omni_map.py`: stdlib parser, download check (`check-tar`),
  builder and synthetic self-test.
- `scripts/omni_verify.py`: an independent verifier (raw ustar header walk,
  zlib, tab split) with a self-test.
- `download.sh`, `build.sh`, `verify.sh`: the repository script contract.
  They honour `DATA_DIR` and write logs to `$DATA_DIR/logs/<id>/`.

## Caveats

- Breadth: the rates are float64 with high-entropy mantissas. Strict v2 did not
  place them in a smooth-f64 cluster (STRONG, see above).
- The data is 2013 GRCh37 model output from a `technical/working` directory.
  It is not part of the final Phase 3 release.
