# GIAB HG002 PacBio Revio HiFi binned consensus QV uint8 development

## Outcome

Accepted `giab_hg002_pacbio_revio_hifi_binned_qv_u8`. It holds the per-base HiFi consensus quality values of unaligned PacBio Revio reads of the NIST GIAB HG002 reference material. The values are taken unchanged from the BAM `QUAL` field, where ccs 7.0.0 (revio_v1.onnx) wrote them on the instrument, already quantized to the fixed 7-level Revio lattice {3, 10, 17, 22, 27, 35, 40}.

The family is new content in a known modality (`seq_quality_score`). The 8-bit corpus already has:
- Illumina FASTQ Phred (`ena_fastq_quality_phred`; downstream `fastq_phred_u8`, `ena_fastq_phred_u8`)
- BAM MAPQ
- ONT PromethION read Phred
- RS II DeletionQV/MergeQV

None of these is a binned modern-instrument consensus QV. On the bytes it is not close to any of them.

## Source and rights

- Source: NIST GIAB FTP (NCBI ftp-trace), `HG002_NA24385_son/PacBio_HiFi-Revio_20231031/`.
- Objects: the two unaligned `hifi_reads.bam` files, one per SMRT cell:
  - `m84039_230928_213653_s3`: 39,832,639,964 bytes, md5 `7a799b80d6ee915e75ed8a1a6535d464`
  - `m84039_231005_222902_s1`: 43,583,414,353 bytes, md5 `80986e98ddfd434fed6056440c5d4753`
  - Both are pinned by Content-Length, Last-Modified and the `checksums.md5` listing.
- Bounded selection: bytes 0–67,108,863 of each object. Prefix SHA-256 values are pinned in `scripts/sources.tsv`:
  - 01 `92c95340…3f9f`
  - 02 `2ced706a…a09f`
- The aligned 48x BAMs, which contain the same reads, are never fetched.
- License: the release README sends readers to the NIST Data Use Policy at its end:
  - 17 USC 105: works of NIST employees are not subject to US copyright.
  - A worldwide right to prepare derivative works and distribute.
  - "You may improve, modify, and create derivative works of the data … copy and distribute", with acknowledgement of NIST and a notice of change.
  - The README's file list includes both hifi_reads BAMs with the pinned md5s, so the policy covers the exact objects.
- The GIAB AWS Open Data registry entry (ManagedBy NIST) states "There are no restrictions on the use of this data." `download.sh` re-fetches and greps both texts.
- Caveat: PacBio did the sequencing for GIAB, and NIST distributes the release.
- Safety: HG002 is a PGP-consented NIST reference material (RM8392). Only quality values are emitted: no bases, genotypes or methylation calls.

## Shape and conversion

- Natural record: one unaligned HiFi read, i.e. one BAM record. One sample is that read's full `QUAL` array, in SEQ order.
- Decoding:
  - Pure-stdlib BGZF member walk with CRC and ISIZE checks, then the BAM header and records.
  - Header contract: pb:5.0.0, READTYPE=CCS, PM:REVIO, CM R/P1-C1/5.0-25M, kits 102-739-100 and 102-118-800, basecaller 5.0, ccs 7.0.0 with revio_v1.onnx, lima 2.7.1, primrose 1.4.0, zero references.
  - Record contract: flag 4, ref_id -1, the movie's RG, `<movie>/<zmw>/ccs` names, unique ZMWs, rq ≥ 0.99.
- The truncated tail of each prefix is dropped.
- Filters: 0xFF-filled QUAL arrays and single-value reads are dropped and counted (0 and 9). Any off-lattice value fails the build.
- One primary series, `hifi_read_binned_qv_u8`, with native uint8 values.

## Accepted output

- Complete records parsed: 14,358 (7,197 + 7,161)
- Primary samples: 14,349 (7,195 + 7,154); 9 constant reads dropped; 0 missing-QUAL reads
- Primary values and bytes: 239,278,738
- Read length: min 1,210, p05 10,414, median 16,029, p95 25,248, max 39,936
- QV distribution: Q40 80.97%, Q35 9.40%, Q27 3.17%, Q22 2.40%, Q17 2.03%, Q10 1.48%, Q3 0.54%; order-0 entropy 1.10 bits
- Per-read Q40 share: min 0.133, median 0.90, max 1.0; 13,773 reads use all 7 levels
- Download: 134,217,728 prefix bytes plus about 11 KB of metadata
- Strict v2: OK. Nearest is `tr_train:fastq_phred_u8` (fdist 0.339, d_bf 0.524, c_top3 0.603). Candidate best_bf 10.86, gap_pct -1.04.

## Judge checks

- **Gate:** `gate.py` gives PASS with no warnings.
- **verify.sh:** I re-ran it and got `verify=ok` with identical totals. Its decoder (`qual_walk.py`) shares no code with the build parser.
- **Third decoder:** I wrote a separate stdlib decoder (BSIZE-driven BGZF and fixed-offset records). It matched the emitted sample files byte for byte on 746 records across both prefixes.
- **Alignment:**
  - Decoded SEQ is plausible DNA.
  - Mean QV falls as homopolymer length grows (38.69 at length 1 down to 36.98 at 6–7), the expected HiFi error profile, so QUAL is aligned to the bases.
  - The per-read Q40 share tracks the `rq` tag: median 0.993 when rq ≥ 0.9999, 0.45 when rq < 0.995.
  - No kinetics tags are present, so there is no overlap with `hprc_revio_fiberseq_hifi_pulse_width_u8`.
- **Duplicates and degeneracy:**
  - No duplicate samples (hash over all 14,349).
  - The extremes are real: high-change reads (rate about 0.81) are few-pass rq≈0.99 reads, and near-constant reads are rq=1.0.
- **Fill warning:** justified. Strict v2's mode_share of 0.9926 is the maximum over 6 sampled reads; the aggregate Q40 share is 81%. Q40 is the cap of the instrument's lattice, so the dominance is the quantity itself, not a fill code.
- **Breadth:**
  - `giab_hg002_ucsc_promethion_ont_read_phred_u8` was committed at 07:13:23, after the driver's Strict v2 run at 07:08:48, so the driver could not compare against it.
  - I recomputed distances with strict_v2's own standardization and `codec_metrics` over the current 647-entry 8-bit library and the cached candidate profile.
  - Nearest is unchanged. ONT Phred: fdist 1.41, d_bf 2.11. RS II DeletionQV: fdist 0.53, d_bf 0.67. Not a clone of anything.
- **Novelty:**
  - Neither `novelty.py` term search nor a grep of `datasets/`, `attempts/` and `pipeline/` finds any other use of the PacBio_HiFi-Revio_20231031 folder.
  - `novelty.py --url` crashes on an existing recipe URL ("Invalid IPv6 URL"). This is a tooling bug unrelated to this recipe.
- **Rights:** I read the downloaded README policy section and `giab.yaml` myself.
- **Scripts:** no credentials in any script. `build.sh` reads only local files.
