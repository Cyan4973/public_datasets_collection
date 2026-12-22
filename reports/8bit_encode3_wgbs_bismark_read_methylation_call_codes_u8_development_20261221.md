# ENCODE3 WGBS Bismark per-read methylation call codes uint8 development

## Outcome

Accepted `encode3_wgbs_bismark_read_methylation_call_codes_u8`. It holds the Bismark per-base methylation call strings (BAM aux tag `XM:Z`) of ENCODE3 whole-genome bisulfite sequencing alignments, stored as uint8.

This family is distinct from the accepted `encode_methylation_pct_u8`:

- `encode_methylation_pct_u8` holds per-CpG methylation percentages, aggregated over reads, from one bedMethyl file.
- This recipe holds the raw per-read, per-base call and sequence-context codes that methylation extractors consume.

The two recipes differ in file object, quantity and representation.

## Source and rights

- Source: the ENCODE portal search (`type=File`, `assay_title=WGBS`, `file_format=bam`, `status=released`, `analyses.pipeline_award_rfas=ENCODE3`, `assembly=GRCh38`), frozen on 2026-12-21 into `sources.tsv`.
  - The search returned 203 BAMs from 112 experiments.
  - 116 BAMs from 45 experiments belong to the single-end Bismark v0.15.0 / Bowtie 1.0.1 / dme-align-se 1.1 branch.
  - The lowest ENCFF accession per experiment is pinned, with `file_size`, `md5sum`, S3 ETag and the `encode-public` S3 URL.
- Bytes fetched: one range GET of bytes 0–2,097,151 per BAM, 45 × 2 MiB = 94,371,840 bytes, out of about 4.9 TB of whole BAMs (0.13–391 GB each).
  - Every response must be HTTP 206, with `Content-Range bytes 0-2097151/<pinned size>`, the pinned ETag and the full length.
  - Every prefix must pass a full semantic decode before it is kept.
- License: the ENCODE Data Use Policy for External Users (https://www.encodeproject.org/help/citing-encode/): "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size."
  - `download.sh` re-checks the sentence on every run.
  - The same basis backs the accepted `encode_methylation_pct_u8`, `encode_rnaseq_star_bam_template_length_i32`, `encode_hic_intrachrom_1mb_contact_counts_u32` and `encode_atac_fold_change_signal_f32`.
- Safety: only the XM code string is emitted. Read names, sequences, qualities, positions and CIGARs are not. The source BAMs are themselves open-access releases.

## Shape and conversion

The natural record is one experiment's alignment BAM, read in native file order (`SO:unsorted`, Bismark output order). A sample is the concatenated XM strings of every complete read in the fixed 2 MiB prefix. A single read holds 30–108 codes, below the median floor, so the acquisition file is the record. This follows the accepted per-BAM read-stream families `ena_prjna1286176_ion_s5_zm_flow_signal_i16`, `bam_read_mapq_u8` and `encode_rnaseq_star_bam_template_length_i32`. Read boundaries are preserved in the auxiliary `xm_read_length_u16` series, which does not count toward acceptance.

Decoding uses pure stdlib Python:

1. Walk the BGZF blocks (BC subfield) and check CRC32 and ISIZE. The trailing partial block is dropped.
2. Parse the BAM header. Header pins, all fatal:
   - exactly one `@HD` with `SO:unsorted`;
   - every `@PG` is Bismark v0.15.0 `--bowtie1` with no mate files;
   - chr1 length is 248,956,422 (GRCh38).
3. Walk the records. Each one must have flag 0 or 16 and a refID/pos inside `@SQ`. Aux tags are walked by type (`A c C s S i I f Z H B`) to the record end. Exactly one `XM:Z` is required, of length `l_seq`, with every byte in `.zZxXhHuU`.
4. Copy the XM bytes unchanged (stored ASCII code points, no remap). The trailing partial record is dropped; nothing else is skipped.

The paired-end Bowtie2/trim_galore branch (67 experiments) is excluded. It differs in aligner, trimmer, read-length lattice and mate-pair layout, so including it would mix two production regimes. The README and manifest state the narrowing from the card's 112 experiments to 45.

## Accepted output

| Item | Value |
| --- | --- |
| Experiments / BAMs | 45 |
| Biosamples | 26 (36 tissue experiments, 5 cell-line experiments, 4 in-vitro differentiated) |
| Primary samples | 45 |
| Primary values (= bytes) | 60,435,439 |
| Values per sample | min 1,241,980, median 1,342,657, max 1,451,240 |
| Reads | 634,692 (12,751–16,831 per sample) |
| Read length | 30–108 (100 bp mapped for 33 experiments) |
| Auxiliary series | 45 samples, 1,269,384 bytes (uint16 per-read XM length) |
| Aggregate primary SHA-256 (concatenated in accession order) | `2675382bb1ff579de6755a074c55f4085a0ed8a56dd2f3528c9aa0d8bb815ada` |

Pooled code shares (`u`/`U` absent):

| Code | Share |
| --- | --- |
| `.` | 0.8178 |
| `h` | 0.1322 |
| `x` | 0.0403 |
| `Z` | 0.0068 |
| `z` | 0.0019 |
| `H` | 0.0007 |
| `X` | 0.0003 |

Per sample, the `.` share is 0.810–0.834, H0 is 0.855–0.914 bits and zlib -9 compresses 6.86–7.23×.

**Strict v2:** STRONG.
- Nearest neighbour: `tr_train:conf_disambig_u8` (fdist 0.76, d_bf 1.20, c_top3 1.50).
- best_bf 9.02 (top op `zl.range_pack`); production gap -0.47%.
- No redundant series and no sibling clones.

**Fill warning:** mode share 0.827 for `.`. This is native: `.` marks read bases that are not reference cytosines on the converted strand, which is about four fifths of the genome.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/encode3_wgbs_bismark_read_methylation_call_codes_u8` passed with no warnings.
- **Reproducibility:**
  - I ran `verify.sh` myself and it printed VERIFY OK.
  - I read `verify_samples.py`. It does not import `bsxm.py`, inflates each block as a gzip member with zlib checking the trailer, and has its own header, record and aux walkers. It re-derives both series and compares bytes and sha256.
  - `build.sh` reads only `.data/downloads` and checks each prefix's sha256 against its download-time `.ok`.
  - Download log: 45/45 prefixes `done`.
- **Bytes** (stdlib Python on all 45 samples):
  - The byte set is exactly {46, 72, 88, 90, 104, 120, 122}.
  - The aux lengths sum to the primary length in every sample.
  - The biology is plausible: CpG is mostly methylated; non-CpG H/X is elevated in H1, H9 and neuronal stem cells.
  - 567 of 634,692 reads repeat an XM string within a sample.
  - All 45 sha256 values and first-200-byte prefixes are distinct.
  - Pairwise zlib concatenation gain is about 0.08%, so there are no near-duplicates.
- **Categorical codes:** these are categorical codes, not magnitudes. They are acceptable under the "documented symbol stream" clause, with the same precedent as the accepted `igsr_1kg_grch38_strict_accessibility_mask_codes_u8` (ASCII per-base status letters), `pfam_seed_alignments_u8`, `ncbi_refseq_viral_genomes_u8` and the u8 class-code rasters.
- **Rights:** I fetched the citing-encode JSON live and confirmed the sentence plus "regardless of type or size". grep found no credentials in any script.
- **Novelty:**
  - `novelty.py --terms` matches no other recipe on bismark, XM:Z, methylation call or bisulfite. `wgbs` also matches `encode_methylation_pct_u8`, which is a different file and quantity.
  - The breadth-key search returned 0 matches for type, instrument and archive.
  - `novelty.py --url` crashed on an unrelated corpus URL ("Invalid IPv6 URL"), so I grepped the manifests directly. The `encode-public` host is used only by ENCODE recipes with other file types.
- **Volume:** 60 MB is under the ~100 MB guideline but within the range of comparable accepted 8-bit sequencing families (6–74 MB). It is the whole 45-experiment population of the branch with a lean 94 MB download.
- **Minor note:** the README gives single reads as "30–107 codes"; the realized maximum is 108 (H9, ENCFF528PEM). This does not block acceptance.
