# ENCODE ATAC-seq fold-change signal float32 development

## Outcome

Accepted `encode_atac_fold_change_signal_f32`. It holds 50 ENCODE ATAC-seq "fold change over control" bigWig tracks, restricted to chromosome 22, emitted as native float32 bedGraph values.

This is the first continuous genomic signal track in the corpus. The nearest local family, `encode_methylation_pct_u8`, comes from the same portal, but it holds integer per-CpG methylation percentages from WGBS bedMethyl files. This recipe holds MACS2 fold enrichment of Tn5 insertion pileup over the local-lambda control: piecewise-constant, run-merged chromatin-accessibility ratios.

## Source and rights

- Source: ENCODE portal search (2026-11-30) for released GRCh38 ATAC-seq bigWig files, output_type `fold change over control`, lab `/labs/encode-processing-pipeline/`. It returned 793 files. Filtering left 636 per-replicate tracks (step `atac-seq-signal-generation-step-v-1-0`), then 464 experiments, then 206 distinct biosample terms. 50 were taken at evenly spaced (file_size, accession) ranks.
- Hosting: anonymous HTTPS on `encode-public.s3.amazonaws.com`, with per-file `cloud_metadata.url` and the file_size and md5 pinned in `sources.tsv`.
- Whole files: 99 MB to 5.3 GB each, 62.3 GB for the 50.
- Range-fetched: 1,105,131,570 bytes, from the download log. This covers the header and chrom tree, the full-resolution R-tree and the chr22 block span for each file.
- Rights: the ENCODE Data Use Policy for External Users says: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size". `download.sh` re-fetches `help/citing-encode/?format=json` and fails if the sentence is missing. This is a policy statement, not a CC licence. It is the same basis as the accepted `encode_methylation_pct_u8` and comparable to the INSDC no-restriction precedent.

## Shape and conversion

Each sample is all full-resolution bedGraph items of chromId(chr22) in one bigWig, in genomic order. Chromosome blocks in a bigWig are contiguous and indexed by the chrom B+ tree and the R-tree.

The build zlib-decompresses each chr22 data block in offset order and reads the 24-byte section header. Only type 1 (bedGraph) is accepted; types 2 and 3 are fatal, and none occurred. The build then reads `itemCount` `<IIf` records and writes the stored binary32 value unchanged as little-endian. Start and end coordinates are validated (no overlap, inside the chromosome) but not emitted.

NaN, infinite or negative values are fatal. bigWig has no missing-value sentinel; zero-pileup intervals are explicit zero values.

The fetch is partial, so the whole-file md5 cannot check it. Validation is structural instead:

- every response is HTTP 206 with a Content-Range total equal to the pinned size;
- the data count equals the number of R-tree leaves;
- blocks tile the data section and end at `fullIndexOffset`;
- each block covers a single chromosome, and the chr22 blocks form one consecutive run;
- each section's chromId, type, `24 + 12*itemCount` length, and bounds match its R-tree leaf.

`verify_samples.py` re-derives every sample through a separate path: a top-down R-tree overlap query and `struct.iter_unpack`.

MACS2 writes 5-decimal text, which `bedGraphToBigWig` parses into float32, so the mantissas carry decimal structure. This is the native storage.

## Accepted output

- Primary series: `atac_fold_change_chr22_f32` (float32 LE, ieee754)
- Samples: 50 (31 cell lines, many of them 1000 Genomes LCLs; 14 tissues; 4 primary cell types; 1 in-vitro differentiated sample)
- Primary values: 154,623,699
- Primary bytes: 618,494,796
- Sample size range:
  - minimum: 279,708 values (ENCFF743VUH)
  - median: 1,761,536 values (gate)
  - maximum: 14,321,255 values (ENCFF138FYP)
- Value range: 0 to 47.00. Per-sample medians are 0.59 to 1.83.
- Zero fraction: 1.35% over all values; per sample, 0.03% to 12.6%.
- Largest mode fraction in any sample: 18.9% (ENCFF890LTR). In most samples the mode is a non-zero background-lambda multiple.
- Distinct values per sample: 11,092 (ENCFF474BDV) to 607,201 (ENCFF138FYP). The README's "14,318 to 498,810" is a cosmetic mis-statement; the index and the bytes agree on 11,092 to 607,201.
- Coverage: every track covers chr22 contiguously, about 50.81 Mb of 50,818,468 bp.
- Pipeline releases: ENCODE4 v1.9.1 (44), v1.10.0 (4), v1.8.0 (2). All use the same signal-generation step.

## Judge checks

- `python3 tools/autocollect/gate.py staging/encode_atac_fold_change_signal_f32`: PASS, no warnings.
- `bash staging/encode_atac_fold_change_signal_f32/verify.sh`: passed in 77 s, `verify ok samples=50 values=154623699 bytes=618494796`.
- A second decode, with no R-tree: I read the `chr22.bin` zlib streams back to back for ENCFF743VUH, ENCFF291ANY, ENCFF962MQX and ENCFF426GUD.
  - Every section had chromId 37, and in the chrom tree id 37 is `chr22` (size 50,818,468).
  - Every section was type 1, and there were 0 interval gaps.
  - The decoded values match each sample byte for byte.
- Byte inspection of 7 samples:
  - 100% of values round-trip from a 5-decimal value, versus 10 to 39% from a 4-decimal one;
  - no sign bits, exponents 123 to 130, 0 adjacent repeats;
  - the triangular Tn5 pileup steps (0, q, 2q, q, 0) appear with a depth-dependent per-file quantum;
  - the v1.8.0 and v1.10.0 samples look statistically like the v1.9.1 samples.
- Rights: I read the fetched citing-encode JSON myself. The sentence is present and covers "all datasets, regardless of type or size". A credential grep over the scripts found nothing.
- Novelty:
  - `novelty.py --url` matches the host only (`encode_methylation_pct_u8`);
  - searches for bigwig, fold change, MACS2, bedgraph, accessibility, coverage, pileup, dnase and chip-seq find nothing locally or downstream;
  - `--type/--instrument/--archive` returns 0, 0 and 0;
  - `--list-width 32` has no genomic signal track;
  - zlsim measured OK, with nearest family downstream `h1_cpvtx_d._0` at 0.1073.
- Homogeneity: one assay, output type, step, assembly and chromosome; one dimensionless FE unit on one scale. The per-file count quantum varies with depth, but magnitudes do not, so this is not a tick-lattice mix.
