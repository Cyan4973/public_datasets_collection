# UCSC galGal3 assembly consensus quality uint8 development

## Outcome

Accepted `ucsc_galgal3_quals_assembly_consensus_quality_u8`. It holds per-base consensus quality scores of the May 2006 WUGSC chicken draft assembly (galGal3, Chicken Genome Assembly 2.1, built with PCAP), as UCSC distributes them in `galGal3.quals.fa.gz`.

This is a new quantity in the corpus. It is not the same as:
- read-level base quality (`ena_fastq_quality_phred`, downstream `fastq_phred_u8`);
- per-read mapping quality (`bam_read_mapq_u8`);
- the UCSC hg38 conservation or GC wib codes.

Those are other files, other assemblies and other generation processes.

## Source and rights

- Source: https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/galGal3.quals.fa.gz
  - Last-Modified 2009-06-09
  - 130,659,267 bytes
  - upstream MD5 `0ae45eff68c4179c71ff52729057442e` (bigZips/md5sum.txt)
  - SHA-256 `4b3c9e16ff6fca66f27ac24ecff3c5a9751c745ac4551c8c783a6059dea0de2a`
- Support files:
  - `database/chromInfo.txt.gz`: record lengths, SHA-256 pinned
  - `bigZips/chromAgp.tar.gz`: gap and finished-clone layout, used for validation only; MD5 and SHA-256 pinned
  - `md5sum.txt`
  - `README.txt` (sha256 `97f94a91…`)
- License: the WUGSC free-use notice in the bigZips README, which lists `galGal3.quals.fa.gz` among its files. The notice says:
  - "The data may be freely downloaded, used in analyses, and repackaged in databases."
  - Users must cite the International Chicken Genome Sequencing Consortium (Nature 2004, 432:695-716).
  - "Any redistribution of the data should carry this notice."
- The recipe README carries the notice verbatim, and `download.sh` re-checks its key phrases.
- This is the same UCSC-hosted free-use basis already accepted for the hg38 phyloP, phastCons and gc5Base recipes.

## Shape and conversion

- **Natural record:** one record of the quality FASTA, i.e. one assembled chromosome, kept whole. Sample length equals the chromInfo chromosome length.
- **Conversion:** one pure-Python streaming pass over the gzip text. Each decimal token goes through a 0..99 lookup table and is written unchanged as one uint8. There is no remap, offset or clipping (`native_numeric`).
- **Selection:** a pinned name rule, `^chr([0-9]+|E22C19W28_E50C23|E64)$`, which keeps all placed autosomes and the two placed autosomal linkage groups.
- **Excluded:**
  - chrZ (74.6 M values) and chrW: keeping them would exceed the 1 GB cap;
  - chrM;
  - all unplaced `*_random` records.
- **Upstream gap:** chrUn_random is in chromInfo but has no record in the quals file. Build and verify pin it as the only absent record.
- **Checks during the pass:** all 56 quals records are parsed, range-checked and length-checked against chromInfo.
- **Value semantics:**
  - 0 = assembly gap (N). Every AGP gap base is 0, plus 11,757 isolated zero-quality calls inside contigs.
  - 1..97 = whole-genome-shotgun consensus quality, capped at 97.
  - 99 = finished BAC clone bases. The 99 count equals the AGP F-component base count on every record.
  - 98 never occurs.

## Accepted output

| | |
|---|---|
| Primary samples | 31 |
| Primary values / bytes | 957,966,592 |
| Minimum sample | chr32, 1,028 values |
| Median sample | chr15, 12,968,165 values |
| Maximum sample | chr1, 200,994,015 values |
| Distinct values | 99 (0..97 and 99) |
| Share of 97 | 86.20% |
| Share of 0 | 4.18% |
| Share of 99 | 1.81% (on 14 placed autosomes plus chrE22C19W28_E50C23) |
| AGP gap bases | 40,007,628, all 0 |
| Strict v2 | OK, not redundant |

Strict v2 detail:
- best_bf 14.62, top op `zl.delta_int`, gap_pct 8.57.
- Nearest family: `gnomad_v21_exomes_coverage_median_depth_u8`, with fdist 0.39, d_bf 0.98, c_top3 0.99.
- The fill warning (mode share 0.93) is the native PCAP cap at 97 and is documented in the README.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0 (`verify_ok samples=31 total_bytes=957966592 distinct=99`). It re-derives every sample with separate line-based `int()` code, matches SHA-256, and re-checks:
  - chromInfo lengths
  - AGP gap zeros
  - index min/max
  - manifest totals
- **Local build:** `build.sh` and both scripts contain no network calls (no curl, http or urllib) and no credentials.
- **Bytes:** I wrote a separate stdlib parse of the raw gzip text. It matches chr16, chr32 and chrE64 in full and the first 300,000 values of chr1, byte-for-byte.
- **Distributions** (chr1, chr16, chr25, chr32, chrE64):
  - 87-99 distinct values per record;
  - the value changes at 9.5-29% of positions;
  - plateaus at 97 broken by multi-valued stepwise valleys, plus 0 gap runs and 99 finished-clone runs.
  - This is natural assembler output, not concatenated, degenerate or proxy material.
- **License:** I read the downloaded bigZips README.txt myself. The WUGSC notice covers the directory's data, and the README lists the quals file.
- **Novelty:**
  - `novelty.py --terms` (galGal3, quals.fa, consensus_quality, assembly_quality, PCAP, chicken) finds no match in recipes, the registry, the ledger or downstream.
  - `--type`, `--instrument` and `--archive` return 0 matches.
  - `--url` crashed on an unrelated malformed URL elsewhere in the corpus, so I grepped manifests for the hgdownload host instead. Only the three hg38 wib recipes match, and they use other files.
  - The downstream 8-bit families nearest by name are read-level FASTQ phred and MAPQ, a different quantity.
- **Homogeneity:** one assembly, one assembler, one quality scale. Other UCSC quals assemblies use different caps and are not mixed in.
