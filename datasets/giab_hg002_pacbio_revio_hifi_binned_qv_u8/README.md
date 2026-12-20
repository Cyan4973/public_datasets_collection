# GIAB HG002 PacBio Revio HiFi binned consensus QV (uint8)

Per-base HiFi consensus quality values of unaligned PacBio Revio HiFi reads
of the NIST Genome in a Bottle HG002 (NA24385, RM8392) reference material.
The values are the BAM `QUAL` field as written on-instrument by `ccs 7.0.0`
(revio_v1.onnx model). They are quantized to the fixed 7-level Revio QV
lattice **{3, 10, 17, 22, 27, 35, 40}**. Each sample is one read.

- Source: GIAB FTP `HG002_NA24385_son/PacBio_HiFi-Revio_20231031/`
  (sequenced by PacBio in 2023-09/10, released by NIST on 2024-03-15).
- Resources: a fixed **64 MiB prefix** of each of the two unaligned
  `hifi_reads.bam` files (SMRT cells `m84039_230928_213653_s3`, 39.8 GB, and
  `m84039_231005_222902_s1`, 43.6 GB). The aligned 48x BAMs contain the
  same reads and are never fetched.
- License: NIST Data Use Policy, quoted in the release README (17 USC 105;
  the right to prepare derivative works and distribute is granted; NIST must
  be acknowledged and changes noted). The GIAB AWS registry entry says
  "There are no restrictions on the use of this data". `download.sh`
  re-fetches both texts and checks them. Notice of change: only the QUAL
  bytes are extracted, unchanged, into one file per read.

## Series

| series | content |
| --- | --- |
| `hifi_read_binned_qv_u8` | QUAL of one HiFi read (first to last base), uint8, values only in {3,10,17,22,27,35,40} |

Probe of the first 4 MiB of each BAM (987 reads, 15.4 M values):

- Q40 holds about 84-85% of bases, then Q35 about 8%, Q27 2.5%, Q22 1.9%,
  Q17 1.6%, Q10 1.1% and Q3 0.4%.
- Order-0 entropy is about 0.9 bits, and the value changes at about 23% of
  base positions.
- The median read is about 15 kb (minimum about 1.8 kb).

This material has low entropy. The lower bins form short dips at hard
sequence contexts (homopolymers, tandem repeats, regions with few passes),
and **a dominant-value fill warning (Q40 above 80%) is expected**. It is the
quantity, not a defect.

Realized build (2 x 64 MiB prefixes, built 2026-12-20):

- 14,358 complete records (7,197 + 7,161). 14,349 samples were emitted and
  239,278,738 bytes (= values) written. 9 constant-QUAL reads were dropped,
  and no 0xFF QUAL was seen.
- Q40 80.97%, Q35 9.40%, Q27 3.17%, Q22 2.40%, Q17 2.03%, Q10 1.48%,
  Q3 0.54%. Order-0 entropy is 1.10 bits.
- Read length: minimum 1,210, median 16,029, p95 25,248, maximum 39,936.
- Prefix SHA-256 values are pinned in `scripts/sources.tsv`.

## Pipeline

1. `download.sh`
   - Fetches the README, `checksums.md5` and the GIAB registry entry, and
     checks the license text.
   - Checks that `checksums.md5` still lists the pinned md5 of each BAM.
   - Sends a HEAD request per BAM and requires the pinned `Content-Length`
     and `Last-Modified`. The server sends no ETag.
   - Runs a one-byte liveness GET, then fetches bytes `0-67108863` of each
     BAM with resumable offset ranges. Only 206 bodies starting at the
     current offset are appended.
   - Records each prefix's SHA-256 in `prefix_inventory.tsv`, and enforces
     the `prefix_sha256` pin in `scripts/sources.tsv` when it is set.
   - Semantic check: the header contract holds, there are no references,
     and the first records are unaligned and on the QUAL lattice.
2. `build.sh`
   - Runs `scripts/selftest.py`, a set of synthetic BGZF BAMs that exercises
     both parsers.
   - Walks complete BGZF members (CRC and ISIZE checked) and complete
     records with `scripts/revio_bam.py`.
   - Enforces the header contract: `pb:5.0.0`, `READTYPE=CCS`,
     `PM:REVIO`, `CM:R/P1-C1/5.0-25M`, kits 102-739-100 and 102-118-800,
     basecaller 5.0, ccs 7.0.0 with revio_v1.onnx, lima 2.7.1 and
     primrose 1.4.0.
   - Enforces the record contract: flag 4, ref_id -1, the movie's read
     group, `<movie>/<zmw>/ccs` names, unique ZMWs and `rq >= 0.99`.
   - Fails if any value is off the lattice. Drops and counts 0xFF-filled
     QUAL and constant reads.
   - Writes one `.bin` per read, `index/<id>/samples.jsonl` and
     `filtered/<id>/ingest_stats.json` (histogram, lengths, per-cell counts).
3. `verify.sh`
   - Re-derives every sample with `scripts/qual_walk.py`, which shares no
     code with the build parser: it uses a zlib gzip-member inflater and a
     fixed-offset record walker.
   - Compares bytes, order and index fields.
   - Checks lattice membership, at least 1000 samples per SMRT cell, a
     median of at least 1000 values, that all 7 levels occur, and that the
     top level stays below 98%.
   - Checks the manifest totals.

## Novelty (nearest families)

- `ena_fastq_quality_phred` holds Illumina FASTQ Phred scores, one sample
  per cycle, with a different level set and generation process.
- `giab_hg002_pacbio_rsii_bax_deletion_qv_u8` holds RS II pulse-level
  DeletionQV and MergeQV from bax.h5 files: a different instrument, and
  per-pulse error-mode QVs rather than consensus QVs.
- `hprc_revio_fiberseq_hifi_pulse_width_u8` holds Revio kinetics
  (pulse-width codes) from HPRC BAMs, a different quantity. The GIAB
  hifi_reads BAMs carry no kinetics tags.
- `ucsc_galgal3_quals_assembly_consensus_quality_u8` holds per-base
  assembly consensus quality (Sanger PCAP), not instrument-binned read QV.
- `bam_read_mapq_u8` holds per-read mapping quality.

No accepted or staged recipe uses the PacBio_HiFi-Revio_20231031 folder.

## Caveats

- Only the earliest reads in each cell's file order are taken (the fixed
  prefix). This is a byte-bounded selection, not a random sample.
- The sequencing was done by PacBio for GIAB. The data is distributed by
  NIST under the policy above.
- The download-to-output ratio is about 1.85 QUAL bytes per compressed BAM
  byte. The rest of each BAM is SEQ plus MM/ML methylation tags.
