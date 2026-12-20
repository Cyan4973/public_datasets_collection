# GIAB HG002 UCSC ultra-long ONT PromethION: per-read Phred quality scores (uint8)

Per-base basecaller quality scores of individual Oxford Nanopore reads of the
Genome in a Bottle reference sample HG002 (NA24385 / GM24385). The reads were
sequenced at UCSC in January 2019 on three PromethION FLO-PRO002 (R9.4.1)
flowcells from one SQK-LSK109 ultra-long library (190122DNA1) and basecalled
with Guppy using the `dna_r9.4.1_450bps_flipflop` config.

- Source: NIST GIAB FTP,
  `.../HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/`
- License: CC0. The README states "CC0, full NIST data use policy", and under
  17 USC 105 works of NIST employees carry no US copyright. download.sh
  re-checks both lines.
- One series: `ont_read_phred_u8`, with one raw uint8 file per read. Each value
  is the Phred score of one base, in read order.

## Selection

- Only the three UCSC per-flowcell FASTQs are used: `GM24385_1.fastq.gz`
  (PAD29338, 27 GiB), `GM24385_2.fastq.gz` (PAD28937, 73 GiB) and
  `GM24385_3.fastq.gz` (PAD28926, 59 GiB). The GIAB "guppy-3.4.5" combined ONT
  files elsewhere in HG002 are not used: they merge 2017-2019 MinION runs with
  mixed kits.
- A fixed prefix of 96 MiB (100,663,296 gzip bytes) is fetched from each file
  by HTTP range requests, about 302 MB in total. Each prefix inflates to about
  175 MB of FASTQ text.
- Every complete record in the prefix is parsed, and reads of at least 1,000
  bases are kept. This length threshold is a selection rule: the dropped short
  reads are about 50-75% of records but only about 1-2.5% of bases. There is no
  quality-based filtering.
- Realized output: 16,528 reads (5,775 / 5,252 / 5,501 from flowcells 1/2/3,
  out of 12,555 / 18,368 / 15,481 complete records), 273,685,060 bytes, median
  read 5,928 bases, longest 244,510 bases. Per-flowcell counts are also in
  `filtered/<id>/ingest_stats.json`.
- The prefix holds the reads Guppy wrote first in each flowcell FASTQ. It is
  not a time-uniform sample of each 3-day run.

## The value distribution looks unusual, but it is real

- **Mass at Q1-Q5.** These combined FASTQs contain Guppy's pass and fail reads
  together, plus low-quality stretches inside reads. Q1 holds 6.6% / 10.3% / 17.1% of
  values in flowcells 1/2/3, and mean-Q per read is bimodal: 9% / 19% / 38% of
  kept reads have mean Q below 10. These reads are kept on purpose.
- **Spike at Q90.** This is the ceiling emitted by this Guppy flip-flop quality
  calibration, at 4.7% / 3.3% / 1.6% of values in flowcells 1/2/3. It is not a sentinel
  and not corruption.
- All 90 levels from 1 to 90 occur, with H0 of about 5.9 bits. This contrasts
  with the binned Illumina qualities of `ena_fastq_quality_phred`.

## Decoding

`scripts/ont_fastq.py` streams each prefix through `zlib.decompressobj(31)`,
a gzip wrapper that handles multiple members. It splits the text into 4-line
records and keeps a record only when all four lines end in a newline, so the
truncated final record is dropped. It also requires:

- the header starts with `@`;
- the third line starts with `+`;
- `len(seq) == len(qual)`;
- the header `sampleid` names the flowcell. Upstream spells it `GM24185_<n>`
  or `GM24185_<n>_<k>` after a flowcell restart; this is a typo in the
  original, not a different sample.

Any structural violation aborts the build. Each value is
`value = ord(c) - 33`.

`verify.sh` re-derives everything with a separate one-shot inflate and line
split. It requires byte-identical sample files, matching index rows, no
unindexed files, non-constant samples, values of 93 or less, at least 40
distinct values, no value at 80% fill or more, the floors, and manifest totals
that match the output.

## Pinning

`sources.tsv` pins each full object by Content-Length, Last-Modified and the
SHA-256 of its first 16 MiB. download.sh records the SHA-256 of each full
96 MiB prefix in `downloads/<id>/prefix_inventory.tsv`, and build.sh and
verify.sh re-check it. The metadata csv is pinned by SHA-256. The README is
checked by content, not by hash.

## Caveats

- The basecaller version is inconsistent upstream. The metadata csv names
  `guppy-v2.3.5-dna_r9.4.1_450bps_flipflop.cfg`, while the README says Guppy
  3.2.5 (and 3.2.4 for the BAM read groups) with
  `dna_r9.4.1_450bps_flipflop_prom.cfg`. The FASTQ headers carry no version.
  All three flowcells were basecalled with the same configuration either way.
- Novelty: within seq_quality_score at 8 bits, the corpus holds Illumina
  per-cycle Phred (`ena_fastq_quality_phred`), BAM mapping quality
  (`bam_read_mapq_u8`), PacBio RS II DeletionQV/MergeQV
  (`giab_hg002_pacbio_rsii_bax_deletion_qv_u8`) and assembly consensus quality
  (`ucsc_galgal3_quals_assembly_consensus_quality_u8`). The HPRC ONT recipes
  hold modification probabilities and read lengths, not base qualities. This
  recipe is new content in a known modality: a different instrument line and
  basecaller.
