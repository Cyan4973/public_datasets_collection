# HPRC UCSC ONT R10.4.1 Fiber-seq 6mA ML probability uint8 development

## Outcome

I accepted `hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8`. It holds per-read, per-adenine N6-methyladenine (m6A) likelihoods that ONT dorado writes into the BAM `ML:B:C` array for the single `A+a.` MM block of Fiber-seq reads.

In Fiber-seq, a non-specific m6A methyltransferase marks adenines on chromatin that are not covered by nucleosomes or bound factors. Along a read, the values therefore trace single-molecule accessibility and nucleosome footprints.

This family is distinct from the accepted `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8`:
- That recipe holds endogenous CpG 5mC/5hmC from the Year-3 R10 submission, dorado 0.9.1.
- This one holds exogenous m6A at adenines, from the Year-1 Fiber-seq submission with dorado 1.0.0 and the 6mA@v1 model.
- Its distribution has the opposite skew: low-heavy, with a hard floor at code 12.

It is also distinct from `hprc_revio_fiberseq_hifi_pulse_width_u8`, which stores PacBio kinetics from a different submission.

## Source and rights

- Source: AWS Open Data bucket `s3://human-pangenomics` (us-west-2), submission `5ECA1D3E-1C37-44B7-BA20-576417F786F0--UCSC_HPRC_ONT_YEAR1_FIBERSEQ`.
- 26 BAMs under `<individual>/dorado1.0.0_sup5.2.0_6mA/`, pinned by key, full size and S3 ETag in `scripts/bams.tsv`. Objects are 21.7-154.5 GB, 2.88 TB in total. They cover 23 individuals; HG00735, HG01071 and HG01928 have two flowcells each.
- Transfer: bytes 0-50,331,647 (48 MiB) of each BAM, 1,308,622,848 bytes in total. Each prefix's SHA-256 is recorded and re-checked by build and verify.
- License: CC0 1.0. The registry entry `awslabs/open-data-registry/datasets/hpgp-data.yaml` states `License: "[Creative Commons CC0 1.0 Universal](...)"` for its single resource, `arn:aws:s3:::human-pangenomics`. `download.sh` re-fetches it and requires that line on every run. The two accepted HPRC recipes cite the same evidence.
- Material: openly consented 1000 Genomes/HPRC cell-line DNA. Only ML values are emitted.

## Shape and conversion

- Natural record: one primary unaligned ONT read. Its sample is the ML bytes of its single `A+a.` (implicit-mode) block, unchanged, in read order.
- MM skip counts are never emitted, because they are a selector-gap stream.
- A per-file header contract is enforced:
  - one `@PG` line for dorado 1.0.0+4a76f8aa `sup@v5.2.0,6mA`
  - every `@RG` line carries the sup@v5.2.0 + 6mA@v1 model pair and PL:ONT
  - `SM == LB` names the individual and the run date
  - no reference sequences
- Any foreign MM block aborts the build.
- Per-read checks: the comma count equals len(ML), MN equals l_seq, and the listed positions fit inside the A count.
- Implicit '.' mode with dorado's ~0.05 threshold means codes 0-11 never occur. This is the producer's design, not missing data.
- Length selection keeps whole reads with at least 1,000 6mA calls, the same rule as the accepted 5mC recipe. Reads are never concatenated or split.
- The truncated final BGZF block and the truncated final record of each prefix are dropped.

## Accepted output

| Quantity | Value |
|---|---|
| Complete records examined | 56,731 (all primary, all well-formed, 0 MM/ML skips) |
| Primary samples | 18,989 (33.5% of reads, 88.6% of calls) |
| Primary values = bytes | 76,295,993 |
| Sample length (values) | min 1,000 / median 2,804 / p95 10,812 / max 132,063 |
| Per-file samples | 508-1,398 (all 26 files, 23 individuals) |
| Kept read length (bases) | median 43,935 |
| Value range | 12-255; 244 distinct; every code 12-255 present |
| H0 / mean | 6.391 bits / 108.3 |
| Top codes | 255 (6.13%), 12 (3.62%), 254 (2.12%) |
| Strict v2 | STRONG; own best ratio 1.2535 (`zl.field_lz`); gap_pct -0.03; nearest `zenodo_pacbio_sequel_subread_ipd_codecv1_u8` at fdist 0.4377; 5mC/5hmC ML at fdist 0.84-0.87; no redundant, sibling, fill or interleave flags |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` myself. It exited 0 and reported files=26, individuals=23, samples=18989, primary_bytes=76295993.
- **Independence:** `verify.sh` has its own decoder and does not import `ont_modbam.py`. Neither build nor verify uses the network.
- **Third decoder:** I parsed 10 records from files 01 (2024 FiberSeq_HPRC) and 15 (2025 UL) myself. In each, the MM head is `A+a.`, the comma count equals len(ML), and the ML bytes equal the sample file.
- **Per-file distributions:** all 26 files have min 12, max 255 and H0 6.27-6.43 bits. Means run from 80.7 to 129.3, which reflects library methylation efficiency. The 2024 standard-library files fall within the range of the UL files.
- **Duplicates and degeneracy:** no two samples share a SHA-1 hash. Per-sample mode share is at most 0.382. Per-sample distinct values run from 57 to 241. Median lag-1 autocorrelation is 0.18, i.e. real footprint structure, not concatenation.
- **Rights:** I opened the downloaded `hpgp-data.yaml`: CC0 1.0 for `arn:aws:s3:::human-pangenomics`. No script carries credentials; the only "token" is the S3 pagination continuation-token in `discover.sh`.
- **Novelty search:** `novelty.py --terms` found no recipe, registry row or downstream entry for the 5ECA1D3E submission or for 6mA ML. `--type` matches only the CpG 5mC/5hmC recipe.
- **Tool bug:** `novelty.py --url` crashes with "Invalid IPv6 URL" while parsing a corpus URL. I grepped manifests and download scripts instead; accepted recipes use only the 9C2CC113 HPRC ONT submission.
- **Strict v2 neighbor:** the `tr_ood` IPD neighbor has d_bf and c_top3 of only 0.015, but its fdist of 0.60 is far above the 0.15 clone threshold, and it is a different measurement.

Residual notes, not blocking:
- The prefix design samples only the start of each run, in sequencing order.
- The `filtering` text in the manifest quotes probe-time shares (30% of reads, 82% of calls); the realized shares are 33.5% and 88.6%, as recorded in the README and `ingest_stats.json`.
