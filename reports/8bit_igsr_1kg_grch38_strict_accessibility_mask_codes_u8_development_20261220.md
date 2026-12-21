# 1000 Genomes GRCh38 StrictMask accessibility status uint8 development

## Outcome

Accepted `igsr_1kg_grch38_strict_accessibility_mask_codes_u8`. It holds the per-base short-read accessibility status of the 1000 Genomes Project GRCh38 accessible-genome **StrictMask** (release 20160622), one whole chromosome per sample.

This is a new quantity. The corpus has no accessibility or callability mask at any width. It differs from the accepted genome tracks:
- ChromHMM chromatin states, phyloP/phastCons conservation and gc5base GC content are different quantities.
- gnomAD coverage is per-base depth magnitude from a different cohort, at u8/u32.
- `bam_read_mapq_u8` holds per-read MAPQ from the phase-3 BAMs.

## Source and rights

- Source: IGSR / EMBL-EBI 1000 Genomes FTP over HTTPS, `data_collections/1000_genomes_project/working/20160622_genome_mask_GRCh38/`
  - `StrictMask/20160622.chr{12..22}.mask.fasta.gz`: 11 files, 11,195,590 bytes
  - `README.accessible_genome_mask.20160622`: 3,020 bytes, sha256 `d7b06475…253c`
- Pinning: upstream publishes no checksums, so every gz size and sha256, plus each FASTA header's base and letter counts, is pinned in `chromosomes.tsv`.
- Mask definition (StrictMask): summed depth across 2,691 samples must lie within ±50% of the 20,360× mean (10,180–30,540), at most 0.1% of reads may have MAPQ 0, and mean MAPQ must be at least 56.
- Rights: there is no formal license.
  - The IGSR disclaimer says: "Data from the 1000 Genomes Project is now available without embargo, following the final publication from the project. Use of the data should be cited in the usual way".
  - The EMBL-EBI terms of use apply.
  - This is the same basis as the accepted `bam_read_mapq_u8` and `igsr_1kg_nygc30x_vcf_genotype_pl_u16` recipes.
  - The data is a cohort-level per-position summary, with no individual-level content.

## Shape and conversion

- Each file is one single-record FASTA covering a whole GRCh38 chromosome.
- The build gzip-decodes the file and checks the header `>chrN [B bases - n are N, n are L, n are H, n are Z, n are Q, n are P]` against the pins. It then removes the newlines, rejects any byte outside `N0LPHZQ`, checks the length and every letter count against the header, and writes the letters unchanged as ASCII uint8: N=78, 0=48, L=76, P=80, H=72, Z=90, Q=81.
- Nothing is remapped, tiled or concatenated. It is declared `native_numeric`, following the `ncbi_refseq_viral_genomes_u8` symbol-stream precedent.
- Only chr12..chr22 fit under the 1 GB cap: they are the 11 smallest autosomes, and adding chr10 or chr11 would exceed it.
- chrX/chrY are excluded because their hemizygous depth regime differs; PilotMask is excluded because it is a different definition.

## Accepted output

| | |
|---|---|
| Series | `strict_mask_status_u8`, primary, uint8, native_numeric |
| Samples | 11 (chr12..chr22, one per chromosome) |
| Values per sample | 46,709,983 (chr21) to 133,275,309 (chr12); median 83,257,441 |
| Primary values / bytes | 931,233,849 |
| Download | 11,199,322 bytes |
| Pooled letter shares | P 68.6%, Z 18.8%, N 9.4%, L 1.8%, H 1.4%, Q 0.027%, '0' 1,914 bases |
| Per-chromosome P share | 0.497 (chr22) to 0.798 (chr12) |
| Runs per chromosome | 118,553 (chr21) to 452,672 (chr12) |
| Strict v2 | STRONG; nearest `dc_lidar_2015_classification_u8` (fdist 0.4404, d_bf 7.74, c_top3 3.12); gap_pct 0.27; fill warning justified (see below) |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/igsr_1kg_grch38_strict_accessibility_mask_codes_u8` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it succeeded.
  - All 11 chromosomes match the independent zlib-member and 50-column re-derivation by sha256.
  - Letter counts match the headers and the pins.
  - The index fields and the manifest totals (11 / 931,233,849) match.
- **Independent decode:** I decoded chr21 and chr16 with my own gzip code. Both are byte-identical to the stored samples, with no bytes outside the alphabet.
- **Bytes:** I inspected chr12, chr13, chr17, chr21 and chr22.
  - All 7 letters are present, and the lengths equal the GRCh38 chromosome lengths exactly.
  - Z runs have a median of 46–66 bp, about one short read; P runs 65–107 bp; Q runs 8–9 bp.
  - The leading transitions are P↔Z, then Z↔L and Z↔H.
  - The N runs sit at telomeres, centromeres and acrocentric p-arms (chr22: 10.5 Mb).
  - zlib-9 gives 147–198× on mid-chromosome 16 MB windows. That is long-run categorical material, not degenerate.
- **Strict v2 caveats:**
  - The reported best_bf of 28,340 with `zl.constant` is an oracle artifact. Of the 11 centred 1 MiB slices, only chr16's is constant (the 16q heterochromatin N block); the other 10 hold 1,970–4,675 runs each. best_bf is the largest per-op median, and `zl.constant` only succeeds on that one slice.
  - The NumericFeaturesV2 vector comes from chr21 alone, the only file at or under 50 MB.
  - The clone verdict is unaffected (fdist 0.44, well above 0.15).
- **Fill warning:** mode_share 0.89 is the largest share over four 64 KiB centred windows in 6 files. Over whole chromosomes the top letter (P, the source's pass class) is at most 0.798, and the upstream README gives 74.1% genome-wide. This is justified and needs no repair.
- **Rights:** I fetched the IGSR disclaimer and the /data page myself. The basis is identical to two accepted IGSR recipes. There are no credentials in the scripts.
- **Novelty:** I ran `novelty.py` on the URLs and terms, through a /tmp wrapper because one recipe URL crashes urlparse. It found only shared-host hits on different files. The type, instrument and archive lookups and the vocabulary have no accessibility-mask entry.
- **Residual caveats:**
  - The source sits under a `working/` path; it is fully pinned, but link rot is possible.
  - The values are categorical, ordered only on the depth axis (L < P < H).
  - Production OpenZL is at parity on this material (gap_pct 0.27).
