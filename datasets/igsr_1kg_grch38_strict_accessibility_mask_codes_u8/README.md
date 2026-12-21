# 1000 Genomes GRCh38 StrictMask accessibility status letters (uint8)

Per-base short-read accessibility status from the 1000 Genomes Project
GRCh38 accessible-genome **StrictMask** (release 20160622). The mask was
computed from the GRCh38 alignments of 2,691 phase-3 low-coverage WGS samples
(summed depth and mapping quality per reference position). One sample is one
whole chromosome: a uint8 array with one value per GRCh38 position, in
coordinate order.

## Source

- Directory: <https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000_genomes_project/working/20160622_genome_mask_GRCh38/>
- Files: `StrictMask/20160622.chr{12..22}.mask.fasta.gz` (11 files, 11,195,590
  bytes) plus `README.accessible_genome_mask.20160622` (3,020 bytes).
  No checksum file is published, so every size and sha256 is pinned in
  `chromosomes.tsv` (fetched 2026-12-20), together with each FASTA header's
  base and class counts.

## Mask letters (from the upstream README)

| byte | letter | meaning (StrictMask) |
|---:|:---:|---|
| 78 | `N` | reference base is N (gap, telomere, centromere) |
| 48 | `0` | no overlapping base was ever observed in aligned reads |
| 76 | `L` | summed depth < 10,180 (below 50% of the 20,360x mean) |
| 72 | `H` | summed depth > 30,540 (above 150% of the mean) |
| 90 | `Z` | more than 0.1% of overlapping reads have MAPQ 0 |
| 81 | `Q` | mean MAPQ at the position below 56 |
| 80 | `P` | passed all filters |

The letters are written **unchanged** as their ASCII byte values. The recipe
does not remap them to 0-6 and invents no order. The values are categorical
status codes. Only the depth axis is ordered (L < P < H). This follows the
precedent of `ncbi_refseq_viral_genomes_u8`, which keeps the source FASTA
letters.

## Scope

chr12..chr22: 11 samples, 931,233,849 bytes. **The 1 GB primary cap bounds
this set; it is not the full genome.** chr12..chr22 are the 11 smallest
autosomes, and adding the next one (chr10 or chr11) goes over the cap.
Excluded on purpose:

- chr1..chr11: size only (same regime).
- chrX and chrY: different coverage regime (hemizygous in males, so the
  summed-depth thresholds behave differently).
- PilotMask: a sibling product with a different definition (2-fold depth
  band, 20% MAPQ-0), about 89% P. It is not mixed in.

Per-chromosome P share runs from 0.497 (chr22) to 0.798 (chr12), and N share
from 0.001 (chr12) to 0.271 (chr22). `0` is very rare (52-596 bases per
chromosome) and Q is about 0.03%. The data are extremely compressible: long N
runs at telomeres and centromeres, and P/Z runs of tens to thousands of bp.

## Conversion

`scripts/mask_build.py build`: check each local gz file's size and sha256,
gzip-decode it, and parse the header
`>chrN [B bases - n are N, n are L, n are H, n are Z, n are Q, n are P]`
(the `0` count is B minus the listed counts). It then deletes the newline
bytes, rejects any byte outside `N0LPHZQ`, checks the length and every class
count against the header, and writes `samples/<id>/strict_mask_status_u8/<chrom>.u8`.
The index rows carry the chromosome, the source sha256, the per-letter counts,
min/max and the sample sha256.

## Verification

`scripts/mask_verify.py verify` re-derives each chromosome independently with
a zlib gzip-member walk and a line-by-line FASTA parse. It checks 50-column
lines with only the last one shorter, and that the sha256 of the re-derived
stream equals the stored sample's sha256. It then recounts the letters from
the stored bytes and compares them with the header and the pins, rejects any
byte outside the alphabet and degenerate samples (fewer than 5 distinct
letters, or one letter at 95% or more of a chromosome), and checks the index
fields, the exact sample file set, and the manifest `sample_count` /
`total_size_bytes`.

## Caveats

- The material is a cohort-derived QC classification, not a raw instrument
  stream, and the values are categorical letters, not magnitudes.
- Only 11 samples, because a chromosome is the natural record and the cap
  limits how many fit. Each sample is large (47-133 M values).
- Strict v2 (build of 2026-12-20): verdict STRONG, not redundant, no clone.
  Nearest neighbour `dc_lidar_2015_classification_u8` at fdist 0.44 (threshold
  0.15), d_bf 7.7. It raised a fill warning (mode_share 0.89). That figure is
  the largest single-letter share in 4×64 KiB centred windows of 6 files. Over
  whole chromosomes the top letter (P) is at most 0.798. Its bruteforce oracle
  (4 MB windows) reports a best ratio of about 28,000 with `zl.constant`, which
  reflects windows inside long runs. Whole-chromosome ratios are much lower:
  xz -9 gives 152x (chr12), 127x (chr17), 185x (chr22), and zstd -19 gives
  145x, 121x, 176x. chr17 has 342,018 runs (median 64 bp, mean 243 bp, longest
  60 kb).

## License and citation

The 1000 Genomes / IGSR data have no formal license. The IGSR disclaimer
(<https://www.internationalgenome.org/IGSR_disclaimer>) says: "Data from the
1000 Genomes Project is now available without embargo, following the final
publication from the project. Use of the data should be cited in the usual
way". The files are served by EMBL-EBI under its terms of use
(<https://www.ebi.ac.uk/about/terms-of-use>). The basis is the same as the
accepted `bam_read_mapq_u8` and `igsr_1kg_nygc30x_vcf_genotype_pl_u16`
recipes.

Cite: The 1000 Genomes Project Consortium, *A global reference for human
genetic variation*, Nature 526, 68-74 (2015); and Fairley et al., *The
International Genome Sample Resource (IGSR) collection of open human genomic
variation resources*, Nucleic Acids Res 48(D1):D941-D947 (2020).

## Run

```bash
bash staging/igsr_1kg_grch38_strict_accessibility_mask_codes_u8/download.sh   # about 11.2 MB
bash staging/igsr_1kg_grch38_strict_accessibility_mask_codes_u8/build.sh
bash staging/igsr_1kg_grch38_strict_accessibility_mask_codes_u8/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/igsr_1kg_grch38_strict_accessibility_mask_codes_u8/`.
