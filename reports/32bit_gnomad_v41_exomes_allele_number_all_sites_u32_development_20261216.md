# gnomAD v4.1 exomes allele number (AN) uint32 development

## Outcome

Accepted `gnomad_v41_exomes_allele_number_all_sites_u32`. It holds the AN column of the official gnomAD v4.1 exomes `allele_number_all_sites` table: one native uint32 per-site track per whole autosome, chr8..chr22.

AN is the number of called alleles at a genomic position across the 730,947 exomes of the v4.1 joint callset, which makes it the denominator of allele frequency. It follows capture design and coverage:
- 0 outside the callable region of both capture kits;
- small even values at target edges;
- plateaus up to 1,461,894 (= 2 × 730,947) on target, with base-to-base fluctuation.

No gnomAD material, and no per-base population callability track, existed in the local or downstream corpus. Strict v2 measured the family STRONG: nearest fdist 0.49 and a production Transformer gap of -16.6%.

## Source and rights

- Object: `s3://gnomad-public-us-east-1/release/4.1/tsv/exomes/gnomad.exomes.v4.1.allele_number_all_sites.tsv.bgz`, served over anonymous HTTPS (AWS Open Data, not requester-pays).
- Pins: 1,149,738,480 bytes, ETag `"cec6eec6e09f9497d8c33ba8b2280a07-69"`, Last-Modified 2024-04-17.
- Format: BGZF-compressed TSV with columns `locus AN outside_broad_capture_region outside_ukb_capture_region outside_broad_calling_region outside_ukb_calling_region`. No tabix index is published.
- License: CC0 1.0. The gnomAD terms of use (`broadinstitute/gnomad-browser` `browser/about/policies/terms.md`, sha256 `d04bcf050eed4f4d78c571b59670d446bdae793c2d14d269dd6030ffba5e27ec`) state that "the primary data from the gnomAD exomes and genomes are available free of restrictions under the Creative Commons Zero Public Domain Dedication".
- The AWS registry's "MIT" refers to the gnomad_methods code and links to the same terms page for the data.
- Attribution ("gnomAD v4.1") is requested but not required.
- The output contains only cohort-level counts.

## Shape and conversion

Each natural record is one complete autosome: the AN of every listed site in coordinate order. Listed sites are per-base positions within about 3,500 callable intervals per chromosome (chr21: 99.9% of locus gaps equal 1).

`discover.py` located the chromosome boundaries with small range probes. `chromosomes.tsv` pins 15 byte ranges that are BGZF-block aligned and overlap by 2–3 blocks, together with the boundary-locus transitions, the range sha256s and the row counts.

How each script handles the data:
- **build.sh** inflates every block with stdlib zlib, checking CRC32 and ISIZE. It parses `chrN:pos<TAB>AN<TAB>4 flags` and writes `int(AN)` as `<I`. It rejects:
  - non-increasing loci;
  - non-integer, odd, negative or above-ceiling AN;
  - bad flags;
  - missing neighbouring chromosomes;
  - boundary loci that differ from the pins.
- **Excluded material:** the locus column and the four region flags are validated but not emitted. chrX/chrY are excluded because hemizygous ploidy changes the scale. The genomes AN table (a different cohort, max about 152k) is not mixed in. chr1–chr7 are omitted to keep output near 0.5 GB; all 22 autosomes would come to about 0.88 GB.
- **verify.sh** re-derives every sample independently (gzip multi-member reader plus a regex parser) and compares bytes. It also checks the pins, the index and the manifest totals.

## Accepted output

- Download: 626,676,407 range bytes plus an 84-byte header block (626,679,048 B on disk with `ranges.sha256`).
- Primary samples: 15 (chr8..chr22).
- Primary values: 121,149,427.
- Primary bytes: 484,597,708.
- Sample size: minimum 2,888,577 values (chr21), median 8,669,833 (chr9), maximum 12,235,774 (chr12).
- Value range: 0..1,461,894, all even. Every chromosome reaches the ceiling and has 522,814–727,075 distinct values.
- Zero fraction: 3.18% (chr19) to 15.94% (chr21), 6.93% overall.
- Values above 65535: 45.8%–63.5% per chromosome, 56.84% overall.
- Aggregate SHA-256 of sample SHA-256s: `ebe00cb24186697359995faf75991144deb9c8c26d29f955f843ce413b6e59bb`.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: it passed in 20 s and was byte-exact on all 15 samples. build.sh, verify.sh and the helper contain no network calls or credentials.
- A live HEAD request confirmed the pinned object size and ETag. I fetched terms.md, its sha256 matches the manifest, and I read the CC0 clause. The AWS registry YAML points its data terms to the same page.
- Byte inspection (stdlib `array('I')`) on chr13, chr19 and chr21:
  - the data is little-endian;
  - the distribution is bimodal (chr21 p50 = 9,220, p75 = 996,970);
  - equal-neighbour share is 13.5–29.7%, run-length p99 is 4–7 and the longest run is 48,283 zeros;
  - zlib-6 compresses 8 MB mid windows only 1.8–2.4x;
  - the top byte is never set, as expected for a 21-bit quantity, while byte 3 carries 57% of values, so the 32-bit width is honest.
- No 1 MB window repeats across chromosomes. The chr21 source decode gives 2,888,577 rows (matches the pin). The region flags behave as capture/calling masks (AN ≈ 0 outside both captures; plateaus near the ceiling inside both), which supports leaving them out of the primary series.
- novelty.py on the URL and on the terms `gnomad allele_number exome callable` matched only the recipe itself. `--type`, `--instrument` and `--archive` each returned 0. The nearest genomics families (`encode_atac_fold_change_signal_f32`, `encode_hic_intrachrom_1mb_contact_counts_u32`, `gdc_ssm_position_u32`) are different quantities. Strict v2 reported no redundant series, sibling clones, fill warnings or interleave warnings.
- Minor, not blocking: one README paragraph still describes the `-` placeholders that were used before pinning, which are now filled in. It gives a full-autosome estimate of about 0.9 GB, against my estimate of about 0.88 GB.
