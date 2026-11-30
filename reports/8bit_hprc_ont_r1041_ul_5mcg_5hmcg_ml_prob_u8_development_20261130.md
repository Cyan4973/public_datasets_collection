# HPRC ONT R10.4.1 ultra-long 5mC / 5hmC ML probability uint8 development

## Outcome

Accepted `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8`. It holds per-read, per-CpG base-modification likelihoods written by the Oxford Nanopore `dorado` basecaller into the BAM `ML:B:C` tag. The source is the UCSC HPRC Year-3 R10.4.1 ultra-long submission on the CC0 AWS Open Data bucket `s3://human-pangenomics`.

This family is new to the local corpus. The nearest local methylation family is `encode_methylation_pct_u8`: population WGBS percent methylation per genomic CpG (0-100, aggregated over many molecules, genome-ordered). This recipe instead holds single-molecule model likelihoods on 0-255, ordered along each read, for two modifications. The same-host recipe `hprc_revio_fiberseq_hifi_pulse_width_u8` is PacBio polymerase kinetics, a different quantity.

## Source and rights

- Submission: `submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/`.
  - It holds 153 BAMs; 144 of them are `dorado0.9.1_sup5.0.0_5mCG_5hmCG`, covering 66 individuals.
  - The 4 dorado 0.9.5 and 5 dorado 1.1.1 re-basecalls are excluded.
- Pinned objects: the flowcell-1 modBAM of each individual (66 objects, 20.2-109.3 GB each, 4.32 TB total). Key, full size and S3 ETag are pinned in `scripts/bams.tsv`. `download.sh` HEAD-checks size and ETag before each transfer.
- Transfer: bytes 0-58,720,255 (56 MiB) of each object, 3,875,536,896 bytes in total, fetched with resumable offset ranges. Per-prefix SHA-256s are recorded in `prefix_inventory.tsv` and re-checked by build and verify.
- License: CC0 1.0. The AWS Open Data registry entry `hpgp-data.yaml` states `License: "[Creative Commons CC0 1.0 Universal](...)"` for `arn:aws:s3:::human-pangenomics`. `download.sh` re-fetches it and requires that line and the ARN on every run. This is the same evidence as the accepted Fiber-seq recipe.
- Safety: the DNA comes from openly released 1000 Genomes / HPRC lymphoblastoid cell lines. Only ML probabilities are emitted; no bases, qualities, read names, run IDs or timestamps.

## Shape and conversion

- Header contract, enforced per file:
  - a single `@PG` dorado `0.9.1+c8c2c9f` with `basecaller sup@v5.0.0,5mCG_5hmCG`;
  - every `@RG` with `PL:ONT`, `basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.0.0` and `modbase_models=..._5mCG_5hmCG@v3`, and SM/LB naming the individual's flowcell 1;
  - no reference sequences.
  - One upstream typo is whitelisted: the NA18983 file's SM/LB say NA10983.
- Natural record: one BAM record (one read). `MM:Z` lists `C+h?` and `C+m?` blocks over the same CpG positions. `ML` holds one uint8 per listed position per block, in MM order.
- Each block's ML slice is copied unchanged into one raw uint8 file:
  - `C+m?` goes to `ont_cpg_5mc_ml_prob_u8`;
  - `C+h?` goes to `ont_cpg_5hmc_ml_prob_u8`.
- Value `v` encodes probability in `[v/256, (v+1)/256)`. The two blocks are outputs of one 3-class (C / 5mC / 5hmC) model, so `m + h <= 256`. 5hmC is not derivable from 5mC.
- Length selection keeps whole reads with at least 1,000 CpG calls. Reads are never concatenated or split. This follows the accepted Pfam precedent of excluding natural records shorter than 1,000 values. The basecalled population's median read has 80 calls per modification; the kept long reads carry 50.7% of all calls.
- Reads with malformed MM/ML pairs or secondary/supplementary flags would be skipped and counted. None occurred.

## Accepted output

- Files / individuals used: 66 / 66; files skipped: 0
- Complete records walked: 174,912; valid MM/ML reads: 174,912; malformed: 0; secondary or supplementary: 0
- MM block order: `C+h?;C+m?` for all 174,912 reads
- Kept reads: 14,881 (25-325 per individual, median 236)
- Kept read length: minimum 7,216 bases, median 131,127, maximum 990,008
- Per series: 14,881 samples, 28,719,956 values/bytes. Sample length: minimum 1,000, p05 1,036, median 1,535, p95 4,091, maximum 41,934.
- Total primary: 29,762 samples, 57,439,912 bytes
- 5mC: all 256 values used; mean 160.1; top value 255 at 11.8%; 53.2% above 229; 25.3% below 26
- 5hmC: all 256 values used; mean 16.8; top value 0 at 14.8%; 84.0% below 26; 0.4% above 229
- Breadth (zlsim, measured by the driver): OK.
  - Nearest family for both series: `ncei_idd_ionosonde_hourly_critical_frequency_u8:foes_0p1mhz_u8`.
  - Distance 0.0596 / 0.0604, compression loss 0.015 / 0.018.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: exit 0, `verify ok files=66 samples=29762 primary_bytes=57439912`. CpG spot check: 293,701/293,701.
- Separate decoder written in /tmp (gzip-member inflate, manual aux scan):
  - Scope: first 12 MB of HG00140 and 6 MB of NA18983.
  - All 30 reads with at least 1,000 calls matched the 5mC and 5hmC sample files byte for byte. All shorter reads were correctly absent.
  - 100% of MM positions are C followed by G, and call counts equal the read's CpG dinucleotide counts. All flags are 4.
- Bytes:
  - no exact or prefix duplicates across 29,762 samples;
  - `m + h <= 256` holds on 500 random reads;
  - 5mC lag-1 autocorrelation along reads: median 0.30;
  - 325 CpG-dense reads (more than 0.05 calls per base) hold mid-range values, a natural basecaller output.
- Rights: fetched `hpgp-data.yaml` myself; it is identical to the downloaded copy, with CC0 1.0 for `arn:aws:s3:::human-pangenomics`. No credentials in any script.
- `build.sh` reads only local prefixes and re-checks the SHA-256s.
- Novelty:
  - `novelty.py --url` finds the same host only (Fiber-seq).
  - Term matches are limited to aggregated WGBS percent (`encode_methylation_pct_u8`), MM285 IDAT u16 and nanopore raw signal i16, all different quantities.
  - `--type base_modification_probability` finds 0 recipes, and `--instrument` finds 0.
  - Labelled `new_quantity`.
- Minor: the README states the median kept reads per individual as 238. The exact median is 236 (the two middle values are 234 and 238). This does not affect scope or acceptance.
