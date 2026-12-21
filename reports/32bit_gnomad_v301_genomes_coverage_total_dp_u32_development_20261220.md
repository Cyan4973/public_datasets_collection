# gnomAD v3.0.1 genomes per-base summed read depth (total_DP) uint32 development

## Outcome

Accepted `gnomad_v301_genomes_coverage_total_dp_u32`. It holds the `total_DP` column of the official gnomAD v3.0.1 genome coverage summary: per-base read depth summed over all 71,702 PCR-free Illumina genomes (GRCh38).

This family differs from the accepted `gnomad_v21_exomes_coverage_median_depth_u8`:
- that recipe uses the v2.1 exome object (GRCh37, 125,748 exomes) and emits the per-base median capped at 100 as uint8;
- this recipe uses the v3.0.1 genome object and emits the uncapped cohort sum, which needs about 22 bits and reaches 27 bits.

It also differs from `gnomad_v41_exomes_allele_number_all_sites_u32` (called-allele number) and from `gnomad_hgdp1kg_v312_format_dp_read_depth_u8` (per-genotype DP). Novelty kind: new content in an existing modality (sequencing coverage profile).

## Source and rights

- Object: `https://gnomad-public-us-east-1.s3.amazonaws.com/release/3.0.1/coverage/genomes/gnomad.genomes.r3.0.1.coverage.summary.tsv.bgz` (AWS Open Data, anonymous, not requester-pays).
- Pins: 80,942,872,512 B, ETag `"e1f6d6b8417662cb09bb9eb44b6e6055-9650"`. Header block 0..27219 sha256 `130b8ef0fdb434b48ec9c34df7080157be39911c97001b6b0f07d947bc7afab7`. Each range has a sha256 and a row count in `windows.tsv`.
- License: CC0 1.0. The gnomAD terms (`terms.md`, sha256 `d04bcf050eed4f4d78c571b59670d446bdae793c2d14d269dd6030ffba5e27ec`, re-fetched by the judge) say: "The primary data from the gnomAD exomes and genomes are available free of restrictions under the Creative Commons Zero Public Domain Dedication". Attribution is requested, not required. The only restriction named (SpliceAI, CC BY-NC) does not apply to the coverage table.
- Safety: cohort-level sums only. No sample IDs, genotypes or phenotypes.

## Shape and conversion

- The TSV is BGZF with no tabix index. `discover.py` (documentation only) located, per chromosome, a byte range that starts one block before the row `<chrom>:31000001` and ends one block after the row `<chrom>:32250001`.
- `download.sh`:
  - checks the object size and ETag;
  - fetches 23 ranges (817,314,365 B) with resumable, stall-based curl;
  - validates exact CRC-valid BGZF block tiling and the pinned edge-row transitions;
  - enforces the per-range sha256 pins.
- Window rule, the same on every chromosome: GRCh38 31,000,001..32,250,000 on chr1–chr22 and chrX. This point is past the centromeres of the acrocentric chromosomes and of chr17, chr19 and chr20, and before the centromere on all the others. chrY is excluded because its depth is sex-dependent.
- Conversion: column 4 `total_DP`, a native integer (Hail int64 upstream), is range-checked below 2^32 and written as `<I`. On every row, `mean × 71,702` must equal `total_DP` within the 5-significant-digit rounding of `mean`. `median_approx` and `over_N` are not emitted.
- Missing values: 0 is a real value (no reads). Unlisted positions (assembly gaps) are logged in the index (`gap_count`, `missing_positions`) and never filled:

  | Chromosome | Positions absent |
  |---|---|
  | chr2 | 4 |
  | chr4 | 13,294 |
  | chr20 | 102,506 |
  | chr21 | 30 |

## Accepted output

- Primary samples: 23 (chr1–chr22, chrX)
- Primary values: 28,634,166
- Primary bytes: 114,536,664
- Sample sizes: smallest chr20 (1,147,494 values), median 1,250,000 values, largest 1,250,000 values
- Per-sample medians: 2.21–2.25M on autosomes, 1.72M on chrX
- Values above 65535: 99.65%
- Zero fraction: 0.061% overall, mostly chr6 (17,305 zeros at the C4B/RCCX duplication)
- Maximum: 131,882,077 (chr20 satellite pileup, 27 bits)
- Aggregate SHA-256 of sample SHA-256s: `a4381f648e76cf13e3c958194c9d9dc1d39fc77c7f79b13f914c2046c1f79cfb`
- Strict v2: STRONG
  - production gap −12.7%
  - best bruteforce ratio 2.71 (`zl.delta_int`)
  - nearest family `usgs_geomag_xyz_minute_f32` at fdist 0.207 (not a clone)
  - no redundant series, sibling clones, fill warnings or lag warnings

## Judge checks

- `gate.py staging/gnomad_v301_genomes_coverage_total_dp_u32`: PASS, no warnings.
- `verify.sh`, run by the judge, passed in 12 s. It re-derives all 23 samples byte-exactly with an independent gzip and regex parser, and enforces the windows.tsv sha256 and row pins, index sha256/min/max/gap fields and manifest totals.
- Provenance: download.sh (mtime 15:52) predates the driver download (15:58). The windows.tsv sha pins added afterwards match the logged `ranges.sha256` exactly. build.sh reads only local files. No credentials appear in any script.
- Raw rows: the judge decoded the edge BGZF blocks of the chr3, chr6, chr20 and chrX ranges. The header column 4 is `total_DP`, and the first stored values equal the raw tokens (1582377, 2241627, 2311235, 1739180).
- Bytes (struct, all 23 samples):
  - distributions as listed above; index min/max equal the stored values;
  - mean |lag1| < |lag2| < |lag3| everywhere, so no interleave;
  - the start of chr3 alternates between two levels, but this is real source behaviour: `over_1` alternates 0.9995/0.73 in the raw rows;
  - the chr6 zeros sit inside runs of `total_DP = 1` at 32.01–32.04 Mb;
  - all 23,042 chr20 values above 5M lie within the first 140k listed bases.
- Rights: the judge re-fetched terms.md and its sha256 matches. The CC0 sentence covers the primary genome data.
- Novelty: `novelty.py` was run through a /tmp wrapper because a malformed URL in another recipe crashes its URL parser. This object appears only in this staging recipe. The same type was found only in the u8 v2.1 exome median family, and only an ATAC fold-change float track exists downstream at 32 bits.
- Homogeneity: one quantity, unit and pipeline, and one window rule. chrX is accepted as the same quantity at a lower plateau. The chr20 pericentromeric tail is genuine data and is documented in the README.
