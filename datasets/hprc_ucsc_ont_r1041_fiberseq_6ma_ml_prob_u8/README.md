# HPRC UCSC ONT R10.4.1 Fiber-seq: per-read 6mA (m6A) probabilities (BAM ML, uint8)

This recipe collects per-read chromatin-accessibility calls from Oxford
Nanopore R10.4.1 **Fiber-seq** reads. In Fiber-seq, nuclei are treated with a
non-specific N6-adenine methyltransferase. The enzyme marks adenines that are
not covered by nucleosomes or bound proteins. The reads are then sequenced
without amplification, and ONT `dorado` scores every adenine for
N6-methyladenine (6mA) during basecalling. It writes the scores into the
read's BAM record:

- `MM:Z` holds one block, `A+a.,<skip>,<skip>,...;`: 6mA on the read strand,
  in implicit (`.`) mode.
- `ML:B:C` holds one uint8 likelihood per listed adenine, in MM order. A value
  `v` means a probability in `[v/256, (v+1)/256)`.

Series `ont_fiberseq_6ma_ml_prob_u8` stores one sample per kept read: the ML
values of its `A+a.` block, unchanged, in read order. A high value marks an
accessible base, and a low value a protected (nucleosome or factor-bound)
base. Along a read the values trace nucleosome footprints.

The MM skip counts are **not** emitted. They are a selector-gap stream
(protocol rule 2), not a measured quantity.

## Source and license

- AWS Open Data, Human PanGenomics Project, bucket `s3://human-pangenomics`
  (us-west-2), managed by the Human Pangenome Reference Consortium.
- The registry entry `awslabs/open-data-registry/datasets/hpgp-data.yaml`
  states
  `License: "[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)"`
  for resource `arn:aws:s3:::human-pangenomics`. I re-checked it on
  2026-12-21. `download.sh` re-fetches the entry and requires both that line
  and the ARN on every run. The accepted
  `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8` and
  `hprc_revio_fiberseq_hifi_pulse_width_u8` rely on the same evidence.
- Submission
  `submissions/5ECA1D3E-1C37-44B7-BA20-576417F786F0--UCSC_HPRC_ONT_YEAR1_FIBERSEQ/`.
  An anonymous ListObjectsV2 call on 2026-12-21 returned 295 keys. The BAMs
  sit in these directories:

  | Directory | BAMs | Used |
  |---|---|---|
  | `<ind>/dorado1.0.0_sup5.2.0_6mA/` | 26 | **yes** |
  | `<ind>/dorado1.1.1_sup5.2.0_5mCG_5hmCG_6mA/` | 26 | no: combined 5mC+6mA model |
  | `<ind>/dorado0.9.1_..._chromatin_stenciling_6mA_GRCh38/` | 23 | no: different model, aligned |
  | `<ind>/dorado0.8.1_sup5.0.0_5mCG_5hmCG_6mA/` | 3 | no: older combined model |
  | `<ind>/dorado1.0.0_supv5.2.0_6mA_GRCh38/` | 1 | no: aligned |
  | top level / `basecalled/` (incl. dorado 1.4.0 runs) | 41 | no |

- `discover.sh` documents the resolution. It pins all 26 keys of the 6mA-only
  directory, with size and ETag, in `scripts/bams.tsv`. They cover 23
  individuals: HG00735, HG01071 and HG01928 each have a second flowcell.
  Full objects are 21.7 to 154.5 GB, 2.88 TB in total, LastModified
  2025-06-06 to 2025-06-12. The submission is still growing (it has 2026
  dorado 1.4.0 runs), and the pins keep the recipe fixed.
- Human-derived material: DNA from openly released 1000 Genomes / HPRC
  lymphoblastoid cell lines. Only ML values are written. Bases, qualities,
  MM skips, read names, run IDs, pod5 names, channels and timestamps never
  reach the samples or the index.

## Header contract (checked for all 26 files on 2026-12-21)

I range-fetched the first 256 KiB of each pinned BAM. All 26 headers match
this contract, apart from per-run IDs, flowcell, dates and paths:

```
@HD VN:1.6 SO:unknown
@PG ID:basecaller PN:dorado VN:1.0.0+4a76f8aa CL:dorado "basecaller" "sup@v5.2.0,6mA" <path> "--recursive" ...
@RG ID:<runid>_dna_r10.4.1_e8.2_400bps_sup@v5.2.0 PL:ONT
    DS:basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.2.0 modbase_models=dna_r10.4.1_e8.2_400bps_sup@v5.2.0_6mA@v1 runid=<runid>
    LB/SM:<date>_R1041_{UL_HPRCFiberSeq|FiberSeq_HPRC}_<individual>[_<n>]
```

- Files have 1 to 4 `@RG` lines, one per MinKNOW run on the flowcell. Every
  `@RG` line must carry the same model pair. `modbase_models` lists only
  `6mA@v1`.
- No file has reference sequences: the reads are unaligned. Every probed
  record had flag 4 and MM head `A+a.`.
- Upstream naming quirk: in 5 files the SM/LB flowcell suffix disagrees with
  the key. HG00735 flowcell 2 says `..._HG00735` without `_2`. HG01106,
  HG01952, HG01978 and HG03579 say `..._1`, while their keys have no
  flowcell number. The contract therefore requires
  `SM == LB == <run date>_R1041_..._<individual>[_<n>]` and does not check
  the suffix.
- `scripts/ont_modbam.py:header_problems` implements the contract.
  `download.sh` reports any file that breaks it, `build.sh` skips such a
  file, and `verify.sh` then fails the claimed 26-file scope.

## MM/ML decoding

- A read is used only if all of these hold:
  - MM has exactly one block, and it is `A+a.`.
  - Its comma count (number of skips) equals `len(ML)`.
  - `MN == l_seq`.
  - The listed positions fit inside the A count of SEQ.
- Any other read is skipped whole and counted by reason in
  `filtered/<id>/ingest_stats.json`.
- **Any MM block other than `A+a`** (for example `C+m?` or `C+h?`) aborts
  the build, and verify fails on it too. Such a block would mean the file is
  not the pinned 6mA-only product.
- Secondary and supplementary records (`flag & 0x900`) are skipped and
  counted. None were seen in the probes or in the full build.

### Implicit mode and the value floor

dorado writes the 6mA block in implicit `.` mode with its default call
threshold of about 0.05. It lists only adenines whose 6mA probability reaches
that threshold. Unlisted adenines are implicitly "unmodified", and their
scores are not stored. As a result:

- Stored codes start at 12 (`12/256 = 0.047`). Codes 0-11 are absent **by
  design**. They are not missing data, and the recipe does not reconstruct
  them.
- About 18% of a read's adenines are listed (probe median 0.176 calls per A,
  over all reads). Among the reads kept by the full build, the median is
  0.275 calls per A.
- `verify.sh` asserts that no stored value is below 12. That is the
  documented threshold contract.

## Scope and boundaries

- Transfer: bytes `0-50331647` (48 MiB) of each of the 26 BAMs,
  1,308,622,848 bytes in total, about 0.05% of the pinned objects.
  - Before transfer, a HEAD request must return the pinned size and ETag, and
    a one-byte range GET must answer 206.
  - Transfers use offset ranges, so a partial file resumes. Only a 206 whose
    Content-Range starts at the current offset is appended. Stalls are caught
    with `--speed-limit/--speed-time`; `--max-time` is never used for BAM
    bytes.
  - Prefix SHA-256s are recorded in `prefix_inventory.tsv`, and build and
    verify re-check them.
- Each prefix loses its truncated final BGZF block and its truncated final
  BAM record. Every other record is considered, in physical (sequencing)
  order.
- Natural record: one read (one BAM record), i.e. the ML array of its single
  6mA block. Reads are never concatenated or split.
- **Length selection, not concatenation.** Reads are kept only if they have
  at least 1,000 6mA calls (the same rule as the accepted 5mC recipe).
  - On 8 MiB probes of 5 files (2,456 reads), the median read had only 386
    calls, so without a selection the median sample would sit below the
    1,000-value floor.
  - The threshold keeps whole reads: 746 of the 2,456 probe reads, carrying
    82% of all calls.
- Realized build:
  - 56,731 complete records, all primary, all with a valid `A+a.` block, and
    no MM/ML skips.
  - 18,989 reads kept (33.5%), carrying 88.6% of all calls. The median read
    has 399 calls.
  - Every one of the 26 files contributes 508-1,398 samples.
  - 18,989 samples, 76,295,993 bytes (= values).
  - Sample length: minimum 1,000, p05 1,105, median 2,804, p95 10,812,
    maximum 132,063.
  - Kept reads are 1,582-501,261 bases long, with a median of 43,935.
  - Truncated tails dropped per prefix are 0 bytes or multiples of 65,280.
    htslib flushes BGZF blocks at record boundaries, so only reads larger
    than one block span the cut.
  - Full statistics are in
    `filtered/<id>/ingest_stats.json`.

## Value distribution

Full build (76,295,993 values):

- Range 12-255, with 244 distinct codes. H0 = 6.391 bits, mean 108.3.
- Top codes: 255 (6.13%), 12 (3.62%), 254 (2.12%), then 13-19 (about 1.7-1.8%
  each).
- 39.6% of values are codes 12-47 (p < ~0.19), and 19.5% are above 229
  (p > 0.9).

Probe (2,636,320 values from 5 files), for comparison:

- Low-dominated, with a hard floor at code 12 and a spike at 255. Top codes:
  255 (6.3%), 12 (3.6%), 254 (2.3%), then 13-15 (about 1.8% each). The
  middle is broad. 236 distinct codes appeared. H0 = 6.39 bits.
- This is the opposite of the 5mC family, which is dominated by high codes
  (255 11.8%, 254 11.0%) and uses all 256 codes.
- `verify.sh` fails if one value reaches 50% or if fewer than 200 distinct
  values appear.

## Homogeneity

- One submission and assay (UCSC HPRC ONT Fiber-seq, PromethION, R10.4.1
  e8.2 400 bps). Both library styles in the directory (standard
  `FiberSeq_HPRC` runs of 2024-09 and `UL_HPRCFiberSeq` runs of 2025) were
  basecalled with the same build and models.
- One basecaller build (dorado 1.0.0+4a76f8aa), one basecall model
  (`sup@v5.2.0`) and one modbase model (`6mA@v1`), enforced per file.
- One quantity, one quantizer, one threshold. The individuals differ, but the
  measurement process is identical.
- Sibling directories with other models are excluded (see the table above),
  because their score distributions can shift.

## Novelty

- The only local family of the same measurement type is
  `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8`. It holds endogenous CpG
  5mC/5hmC scores from a different submission (Year-3 R10), so no files
  overlap. This recipe holds exogenous m6A at adenines: a different
  biological process (chromatin accessibility), a different model and a
  different distribution.
- `hprc_revio_fiberseq_hifi_pulse_width_u8` is the same assay on another
  platform. It stores PacBio kinetics (pulse widths) from raw hifi_reads
  BAMs, which carry no 6mA ML. It is a different quantity from a different
  source.
- No recipe or registry entry references the `5ECA1D3E` submission.
- Strict v2 breadth (`zlsim.py gate`), run by the builder on a probe subset
  (746 reads, 2.17 M values, from 8 MiB prefixes of 5 files):
  - Verdict: **STRONG**, not redundant.
  - Own OpenZL ratio 1.21 (top operation `zl.field_lz`). The most common
    value holds 12.8% of the probe values, so the fill check does not fire.
  - Nearest family: `zenodo_pacbio_sequel_subread_ipd_codecv1_u8`, at
    fdist 0.50.
  - The 5mC ML family is at fdist 0.89. Ionosonde `foes_0p1mhz_u8`, the 5mC
    family's nearest neighbor, is not among the closest families.
- Strict v2 re-run by the builder on the full output (18,989 samples):
  - Verdict: **STRONG**, not redundant, no sibling clones, no fill or
    interleave warnings.
  - Own ratio 1.25 (`zl.field_lz`), mode share 0.195.
  - Nearest families:
    - `local:zenodo_pacbio_sequel_subread_ipd_codecv1_u8`, at fdist 0.44.
    - `tr_ood:subread_ipd_codecv1_u8`, at fdist 0.60. It is close in
      compression terms: d_bf 0.015, c_top3 0.015, best ratio 1.235 against
      1.25 here.
    - PathMNIST, at fdist 0.77.
    - The 5mC and 5hmC ML series, at fdist 0.84-0.87.
  - The IPD neighbor is an 8-bit codec-quantized kinetic quantity. It is
    compression-adjacent here, but a different measurement and platform.

## Parsing

- `scripts/ont_modbam.py` is a pure-stdlib reader adapted from the accepted
  5mC recipe. It walks `BC` BSIZE, inflates raw deflate, checks
  CRC32/ISIZE, and parses every aux type. On top of that it has a
  single-block `A+a.` extractor and an A counter, which counts the 4-bit
  code 1 through a translate table.
- `verify.sh` does not import it. It inflates gzip members with
  `zlib.decompressobj(31)`, checks the header at string level, walks aux
  fields skip-only, splits MM independently, and counts A by per-byte-value
  counts.
- Self-test, run in `/tmp` and not shipped: I ran a copy of the recipe, with
  a smaller prefix constant, on 26 synthetic prefixes. Each prefix carries
  the real header and the real complete records from that file's first
  256 KiB, plus 90 synthetic long reads and these edge cases:
  - secondary 0x104 and supplementary 0x804 records
  - an `A+a?` block, two `A+a.` blocks, and ML one value short or one long
  - `MN != l_seq`, and positions beyond the A count
  - a constant array, and reads with 999 and 1,000 calls
  - truncated tails

  Build and verify agreed byte for byte (616 samples). Every edge case was
  counted under its intended reason. Verify caught a flipped sample byte and
  a stale file. In a second run with a `C+m?` block, build aborted and
  verify failed. The download-time validator also passed on these prefixes.

## Reproduce

```
bash staging/hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8/download.sh
bash staging/hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8/build.sh
bash staging/hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8/verify.sh
```

All scripts honor `DATA_DIR` (default `.data`) and log under
`$DATA_DIR/logs/hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8/`.
`discover.sh` re-lists the bucket. It documents how `scripts/bams.tsv` was
built and is not run by `download.sh`.
