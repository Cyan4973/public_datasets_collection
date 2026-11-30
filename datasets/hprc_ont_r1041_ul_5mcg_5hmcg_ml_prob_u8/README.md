# HPRC ONT R10.4.1 ultra-long reads: per-CpG 5mC / 5hmC probabilities (BAM ML, uint8)

This recipe collects per-read base-modification calls from Oxford Nanopore
R10.4.1 ultra-long reads. While basecalling, ONT `dorado` runs a
modified-base model that scores every CpG cytosine of every read, and writes
the scores into the read's BAM record:

- `MM:Z` lists the called positions as blocks, here `C+h?,<skips...>;C+m?,<skips...>;`.
- `ML:B:C` holds one uint8 likelihood per listed position per block, in MM
  block order. A value `v` means probability in `[v/256, (v+1)/256)`.

The recipe splits each read's `ML` array at the MM block boundary and emits
the values unchanged:

- Series `ont_cpg_5mc_ml_prob_u8`: one sample per kept read. It holds the
  `C+m?` (5-methylcytosine) values, one per CpG along the read.
- Series `ont_cpg_5hmc_ml_prob_u8`: one sample per kept read. It holds the
  `C+h?` (5-hydroxymethylcytosine) values at the same CpG positions.

5mC and 5hmC are different quantities with very different distributions, so
they are separate series. Each series has exactly one source field (one MM
block of `ML`).

## Source and license

- AWS Open Data, Human PanGenomics Project, bucket `s3://human-pangenomics`
  (us-west-2), managed by the Human Pangenome Reference Consortium.
- The registry entry `awslabs/open-data-registry/datasets/hpgp-data.yaml`
  states
  `License: "[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)"`
  for resource `arn:aws:s3:::human-pangenomics`. `download.sh` re-fetches
  this entry and requires both that line and the ARN on every run. The
  accepted `hprc_revio_fiberseq_hifi_pulse_width_u8` relies on the same
  evidence.
- Submission
  `submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/`.
  An anonymous ListObjectsV2 call on 2026-11-30 returned 461 keys: 153 BAMs,
  each with a `.txt.gz` and a `.txt` sidecar, plus one other file.
  - 144 BAMs are `*_dorado0.9.1_sup5.0.0_5mCG_5hmCG.bam` and cover 66
    individuals. Another 4 are `dorado0.9.5` and 5 are `dorado1.1.1`
    re-basecalls; those 9 are excluded.
- `discover.sh` documents the resolution. For each individual it pins the
  first dorado-0.9.1 key in listing order, which is always a flowcell `_1_`
  file. Key, size and ETag go into `scripts/bams.tsv`. The pinned objects are
  20.2 to 109.3 GB each, 4.32 TB in total.
- Human-derived material: DNA from openly released 1000 Genomes / HPRC
  lymphoblastoid cell lines. Only ML values are written. Bases, qualities,
  read names, run IDs, pod5 names, channels and timestamps never reach the
  samples or the index.

## Header contract (checked for all 66 files on 2026-11-30)

I range-fetched the first 256 KiB of each pinned BAM. All 66 headers match
this contract, apart from per-run IDs, flowcell, position, date and paths:

```
@HD VN:1.6 SO:unknown
@PG ID:basecaller PN:dorado VN:0.9.1+c8c2c9f CL:dorado basecaller sup@v5.0.0,5mCG_5hmCG <path> --recursive
@RG ID:<runid>_dna_r10.4.1_e8.2_400bps_sup@v5.0.0 PL:ONT
    DS:basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.0.0 modbase_models=dna_r10.4.1_e8.2_400bps_sup@v5.0.0_5mCG_5hmCG@v3 runid=<runid>
    LB/SM:<date>_R104[1]_UL_HPRC_<individual>_1
```

- Thirteen files have 2 `@RG` lines and one has 4: one per MinKNOW run on
  the same flowcell. Every `@RG` line must carry the same model pair.
- No file has reference sequences: the reads are unaligned.
- Upstream typo: the NA18983 BAM's SM/LB say `..._HPRC_NA10983_1`. Its S3
  key, directory and run name all say NA18983, so the contract accepts that
  one alias explicitly (`SM_ALIASES`).
- `scripts/ont_modbam.py:header_problems` implements the contract.
  `download.sh` reports any file that breaks it, `build.sh` skips such a
  file, and `verify.sh` then fails the claimed 66-file scope.

## MM/ML decoding

- Blocks are parsed in the order the MM string gives them, and ML is sliced
  in that order. The order is not assumed: the index records
  `mm_block_order` per sample.
- `?` and `.` mode suffixes are both accepted. They change only what
  *unlisted* positions mean; ML always has one value per listed position.
- Skips are deltas over the C bases of SEQ.
- A read is used only if all of these hold:
  - MM has exactly one single-code `C+h` block and one single-code `C+m`
    block.
  - `len(ML)` equals the total number of MM entries.
  - `MN == l_seq`.
  - Both blocks list the same positions.
  - The listed positions fit inside the C count of SEQ.
- Any other read is skipped whole and counted by reason in
  `filtered/<id>/ingest_stats.json`. A multi-code block such as `C+hm?`,
  where ML is interleaved, would be skipped this way.
- Secondary and supplementary records (`flag & 0x900`) are skipped and
  counted. None appeared in the 4,188 distinct records probed: every one had flag 4.
- Real-data check on an 8 MiB probe of HG00408 (211 reads): all 108,208 MM
  positions decode to a C followed by G, and no CpG of any read is left
  uncalled. `verify.sh` repeats this CpG-context check on the first 3 kept
  reads of every file and requires at least 99%.

## Scope and boundaries

- Transfer: bytes `0-58720255` (56 MiB) of each of the 66 BAMs, 3,875,536,896
  bytes in total, about 0.09% of the pinned objects. This fits the driver's
  5 GB cap with headroom.
  - Before transfer, a HEAD request must return the pinned size and ETag,
    and a one-byte range GET must answer 206.
  - Transfers use offset ranges, so a partial file resumes. Only a 206 whose
    Content-Range starts at the current offset is appended. Stalls are caught
    with `--speed-limit/--speed-time`; `--max-time` is never used.
  - Prefix SHA-256s are recorded in `prefix_inventory.tsv`, and build and
    verify re-check them.
- Each prefix loses its truncated final BGZF block and its truncated final
  BAM record. Every other record is considered, in physical order.
- Natural record: one read (one BAM record) and one MM block of its ML
  array. Reads are never concatenated or split.
- **Length selection, not concatenation.** Reads are kept only if they have
  at least 1,000 CpG calls. The two blocks always have equal length.
  - The basecalled population includes many short reads: across the realized
    prefixes the median valid read has 80 calls per modification. Without a
    selection, the median sample would sit far below the 1,000-value floor.
  - The threshold keeps whole reads, and it keeps the long ultra-long
    molecules the library was built for.
  - Realized: 14,881 of 174,912 valid reads pass, carrying 50.7% of all calls.
    Kept read lengths: median 131,127 bases, minimum 7,216 bases (a CpG-dense
    read; the selection is on call count, not on bases).
- Realized yield (build of 2026-11-30): 66 files, 66 individuals, 174,912
  complete primary records, 0 malformed MM/ML pairs, 0 secondary or
  supplementary records, every read in MM order `C+h?;C+m?`.
  - Per series: 14,881 samples, 28,719,956 bytes. Sample length is 1,000 to
    41,934 values (p05 1,036, median 1,535, p95 4,091). No constant array was
    dropped.
  - Kept reads per individual: 25 to 325, median 238. The first records of
    some files are mostly short reads, so their yield is low.
  - Total primary output: 29,762 samples, 57,439,912 bytes.
- Extraction ratio: ML is about 2.6% of compressed BAM bytes, and roughly
  about 51% of it passes the length selection, so about 1.5% of the
  transferred bytes are kept (57.4 MB of 3.88 GB). No leaner source exists for per-read ML: the HPRC derived
  products are aggregated bedMethyl tables, and the BAM is the only per-read
  carrier.

## Value distributions and the dominant-value flag

Realized, over all kept samples:

- 5mC: all 256 levels are used, and the distribution is bimodal (mean
  160.1). The top values are 255 (11.8%), 254 (11.0%), 253 (6.7%) and 252
  (4.5%). 53.2% of calls are above 229 (p > 0.9) and 25.3% are below 26
  (p < 0.1), the second mode sitting near 3-6 (CpG islands).
- 5hmC: all 256 levels are used. Values concentrate near 0 (mean 16.8): 0 is
  14.8%, 1 is 14.6%, 2 is 10.1%, 3 is 7.3%, with a long tail; 84.0% of calls
  are below 26 and 0.4% above 229. 5hmC is rare in lymphoblastoid cells, so a
  near-zero likelihood is the true measurement, not fill. No single value
  reaches 50%. The two blocks are complementary parts of one 3-way
  (C / 5mC / 5hmC) softmax output, so the 5hmC series is not independent of
  the 5mC series at the same position: on a 1-in-50 subsample of kept reads
  (595,044 calls), m + h never exceeds 256 (0.6% of calls reach exactly 256,
  a quantization rounding effect).
- `verify.sh` fails if a series' spot-check top value reaches 50% or if
  fewer than 200 distinct values appear.

## Homogeneity

- One submission (UCSC HPRC Year 3, R10.4.1 ultra-long, PromethION).
- One basecaller build (dorado 0.9.1+c8c2c9f), one basecall model
  (`dna_r10.4.1_e8.2_400bps_sup@v5.0.0`) and one modbase model
  (`5mCG_5hmCG@v3`), enforced per file.
- One sample type: human LCL DNA.
- The quantity, quantizer and motif are identical across all 66 files.
  Files basecalled with dorado 0.9.5 or 1.1.1 are excluded, since their
  models could shift the score distribution.

## Novelty

- Nearest local family by type: `encode_methylation_pct_u8`. It holds
  population-level WGBS percent methylation per genomic CpG (0-100,
  genome-ordered, aggregated over many molecules). This recipe instead holds
  single-molecule basecaller likelihoods on 0-255, ordered along each read,
  for two modifications.
- Same host: `hprc_revio_fiberseq_hifi_pulse_width_u8` is PacBio pulse-width
  kinetics from a different submission and a different instrument. It is a
  different quantity.
- Breadth (`zlsim.py gate`, measured by the builder on 2026-11-30): verdict
  OK, neither series is redundant. Both series are poorly compressible (own
  OpenZL ratio 1.29 for 5mC, 1.51 for 5hmC). The nearest family for both is
  the ionosonde `foes_0p1mhz_u8` series, at feature distance 0.059 / 0.060
  with compression loss 0.015 / 0.018. That is just outside the 0.05
  redundancy distance, so this is a near neighbor, not a match.
  `encode_methylation_pct_u8` is not among the 10 nearest neighbors of
  either series.

## Parsing

- `scripts/ont_modbam.py` is a pure-stdlib reader. Its BGZF/BAM part is
  adapted from the accepted Fiber-seq recipe: it walks `BC` BSIZE, inflates
  raw deflate, checks CRC32/ISIZE, and parses every aux type. On top of that
  it adds the MM/ML splitter and a C counter that counts the 4-bit code 2
  through a translate table.
- `verify.sh` does not import it. It inflates gzip members with
  `zlib.decompressobj(31)`, checks the header at string level, walks aux
  fields skip-only, splits MM independently, and counts C by per-byte-value
  counts.
  - It re-derives every sample and compares bytes, order and index fields.
  - It checks scope (66 files and 66 individuals per series), floors,
    degeneracy and manifest totals.
  - It runs the CpG-context spot check.
  - It fails on stale files.
- Self-test, run in `/tmp` and not shipped: I ran a copy of the recipe, with
  a smaller prefix constant, on 66 synthetic prefixes. Each prefix carries
  the real header and real records from that file's first 256 KiB, plus
  synthetic long reads and edge cases:
  - secondary 0x100 and supplementary 0x800 records
  - a `C+hm?` block, ML one value short, `MN != l_seq`, and MM positions
    beyond the C count
  - reversed block order `C+m?;C+h?`, `.` mode, and a constant 5hmC array
  - reads with 999 calls, and truncated tails

  Build and verify agreed byte for byte. Every edge case was counted under
  the intended reason. Verify caught a flipped sample byte and a stale file.

## Reproduce

```
bash staging/hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8/download.sh
bash staging/hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8/build.sh
bash staging/hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8/verify.sh
```

All scripts honor `DATA_DIR` (default `.data`) and log under
`$DATA_DIR/logs/hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8/`.
