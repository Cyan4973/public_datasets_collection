# gnomAD v3.1.2 HGDP + 1000 Genomes per-sample read depth (FORMAT/DP), uint8

This recipe collects the per-sample **sequencing read depth** (`FORMAT/DP`) of
the gnomAD v3.1.2 HGDP + 1000 Genomes joint call set: 4,151 deeply sequenced
(about 30x) Illumina genomes from the 1000 Genomes Project (NYGC
resequencing) and the Human Genome Diversity Project. The genomes were
joint-called by gnomAD from GATK HaplotypeCaller gVCFs with Hail.

- **One sample = one VCF site record.** Each sample is a uint8 vector of
  4,151 values. Element *i* is the DP of the *i*-th sample column. All 22
  autosome VCFs share the same column order: their `#CHROM` lines are
  byte-identical, and that order is pinned by sha256 `1bd2f4cba857...3a5168`.
  Every header must list exactly 4,151 samples. Sites are never concatenated.
- **Values.** DP is GATK's approximate read depth ("reads with MQ=255 or with
  bad mates are filtered"), an integer number of reads, typically 10-100 with
  a median of about 32. A homozygous-reference call takes its DP from the
  sample's gVCF reference block, so a sample's DP often repeats across
  consecutive sites. Values 0-254 are stored unchanged.
  - A **missing** DP is stored as **255**: either the sample field has fewer
    `:` subfields than the DP position (`./.` or `.`), or the DP subfield is
    `.` or empty.
  - A DP **>= 255** is **saturated to 254** and counted (`saturated_count` per
    index row, `saturated_to_254` in `ingest_stats.json`). A record with more
    than 1% of its values saturated (more than 41 of 4,151) is skipped: in the
    stride-16 build exactly two records were like that, pericentromeric
    collapsed-repeat pile-ups (chr10:42,074,115 and chr20:31,064,065) where
    82-88% of the samples had DP >= 255, and the cap would have flattened
    them to a constant 254. The stride-8 build skips a third (chr5:21,495,818,
    127 saturated values); the emitted records have 110 saturated values in
    total. `verify.sh` applies the same skip and fails if more than 0.01% of
    the emitted values saturate.
  - Any other token is fatal in build and in verify.
  - A record with more than 50% missing values is skipped (see below).
- **DP position.** The build looks up DP in each record's FORMAT key list. A
  record whose FORMAT lacks DP is fatal. Every probed record used
  `GT:GQ:DP:AD:MIN_DP:PGT:PID:PL:SB`.
- **No identifiers are emitted.** There are no sample IDs, genotypes, allele
  depths, likelihoods, or population labels. GT is deliberately left out: it
  is about 97% `0/0`, it would be a sparse categorical stream, and it is the
  identifying part of the data. Index rows carry the site coordinate (chrom,
  pos), FILTER, ALT count and FORMAT layout as bookkeeping only. No auxiliary
  series are emitted.

## Scope and site selection

The autosome VCFs are 55-295 GB each, so the recipe never fetches one whole.
chrX and chrY are excluded so that ploidy, and with it the depth regime,
stays constant.

**Why one record per range.** The first version of this recipe took 44
contiguous 12 MB windows of about 600 adjacent sites each. Hom-ref DP is
inherited from gVCF reference blocks, so adjacent records were near-copies:
the median identical-byte fraction between consecutive samples was 0.996, 12%
of samples exactly duplicated the previous one, and the identity only decayed
to the cross-site baseline (about 0.10) after 2-5 kb. This version takes
**at most one record per tabix-located range, ranges about 131 kb apart**, so
every emitted vector is an independent site.

1. Download each `.tbi` and parse its linear index in pure Python. The index
   gives one BGZF virtual offset per 16,384 bp window.
2. Per autosome, keep entries `w = 8, 16, 24, ...` (stride 8 = one entry per
   131,072 bp). Drop an entry whose virtual offset is 0 or equals the
   previously kept entry's; centromeres and other gaps repeat offsets. This
   mechanical rule (`scripts/plan_sites.py`) gives **20,664 ranges**, from
   291 on chr22 to 1,825 on chr2. (A first stride-16 plan gave 10,347 ranges
   and only 42 MB of output; the stride was halved to reach roughly 100 MB.
   The 10,336 rows common to both plans kept their pins.) There is no hand-picking: poorly called
   regions are removed by the per-record rules below, not by choosing
   windows.
3. Fetch `bytes=(voffset>>16)-(voffset>>16)+98,303` for each entry. In the
   earlier contiguous build, the largest compressed span of a single record
   was 74,890 bytes, with a median of 29,952.
4. The build inflates every complete BGZF block (raw deflate, `wbits=-15`
   after parsing the BSIZE extra field; CRC32 and ISIZE are checked). It
   starts at the in-block offset `voffset & 0xffff`, which is checked to be a
   line start, and takes only the **first** complete record. It skips the
   range, and counts the skip by reason in
   `filtered/<id>/ingest_stats.json`, if that record:
   - is not complete within the range (`first_record_incomplete_in_range`);
   - has a POS outside the range's 16 kb tabix window
     (`first_record_outside_tabix_window`), as when an empty window inherits
     the next window's offset or a long deletion overlaps from upstream;
   - has 4,151 identical values (`constant_record`);
   - has **more than 50% missing (255)** values
     (`missing_share_above_0.5`). These are near-all-missing records at
     poorly called sites, mostly indels and repeat-adjacent records.
   - has **more than 1% of its values >= 255** (`saturated_share_above_0.01`),
     a collapsed-repeat pile-up.

   Later records in a range are never used.

**FILTER rule:** FILTER is not used. DP has the same meaning and scale in
every record, so PASS, AC0, AS_VQSR, InbreedingCoeff and their combinations
are all eligible, as are SNPs and indels, bi- and multi-allelic.

The recipe pins the following:

- `windows.tsv`: chrom, tabix window, virtual offset, compressed and in-block
  offsets, range length, first-record position and sha256 of every range.
  `download.sh` re-derives every row from the downloaded `.tbi` and checks
  each range's first-record position and sha256. The position and sha256
  were recorded from the stride-16 download and, for the
  10,328 new stride-8 rows, from the second download.
- `chromosomes.tsv`: contig length, remote object size and S3 ETag, and the
  sha256 of each `.tbi` and each header range.

## Realized output

Built from the stride-8 download (all 20,664 rows of `windows.tsv` pinned):

- **20,284 samples, 84,198,884 bytes** (84,198,884 uint8 values, 4,151 per
  sample), from 265 sites on chr21 to 1,800 on chr2.
- Skipped ranges: 305 for missing share above 50%, 71 because the first
  record was outside its window, 3 for saturation (chr5:21,495,818 with 127
  saturated values; chr10:42,074,115 with 3,646; chr20:31,064,065 with
  3,385), and 1 whose first record did not fit in the 96 KiB range
  (chr16:46,399,618, pericentromeric).
- Values: median valid DP 32; missing (255) share 0.0073, all from short
  `./.`-style fields; 110 values saturated to 254 (0.00013%); 256 distinct
  byte values; most frequent value share 0.112.
- Per-record missing share: median 0, p90 0.0026, p99 0.226; 227 records are
  more than 20% missing, and the largest kept is 0.499 (just below the skip
  rule), which is also the largest per-record dominant-value share.
- FILTER of emitted records: PASS 19,033, AS_VQSR 608, AC0 379,
  AC0;AS_VQSR 255, AS_VQSR;InbreedingCoeff 5, InbreedingCoeff 4. All records
  use the FORMAT layout `GT:GQ:DP:AD:MIN_DP:PGT:PID:PL:SB`.
- No duplicate sample sha256s. The identical-byte fraction between
  consecutive emitted sites on a chromosome has median 0.104, p90 0.144 and
  max 0.246, which is the cross-site baseline.
- Aggregate sha256 of the sample sha256s:
  `8d8a622a6eeaae53622e59aae1a864f2eb2f75b4df7a31ba41907b353b79225f`.

## Rights

The gnomAD terms of use
(https://raw.githubusercontent.com/broadinstitute/gnomad-browser/main/browser/about/policies/terms.md,
retrieved 2026-12-16) state: "The primary data from the gnomAD exomes and
genomes are available free of restrictions under the Creative Commons Zero
Public Domain Dedication." The same page asks for attribution and states that
"All users of gnomAD data agree to not attempt to reidentify participants."

The 1KG and HGDP samples are openly consented cohorts whose genomes are
already public. This recipe emits only read depth, not genotypes or IDs.

## Running

```bash
bash staging/gnomad_hgdp1kg_v312_format_dp_read_depth_u8/download.sh
bash staging/gnomad_hgdp1kg_v312_format_dp_read_depth_u8/build.sh
bash staging/gnomad_hgdp1kg_v312_format_dp_read_depth_u8/verify.sh
```

- `download.sh` uses curl only.
  - The `.tbi` files and header ranges are fetched one by one. Header ranges
    are appended to `.part` files and resumed with fresh ranged requests,
    with stall-based limits (`--speed-limit 1024 --speed-time 120`) and never
    `--max-time`.
  - The 20,664 site ranges are fetched in batches of 400 through a
    `curl --parallel --parallel-max 16 --config` file. A range is promoted
    from `.part` only at its exact length; short or failed transfers are
    dropped and refetched in the next round, for up to 8 rounds. A 96 KiB
    range is the resume unit.
  - `--max-filesize` rejects a server that ignores `Range`.
  - It starts by running the helper's synthetic self-test and removes the
    obsolete `ranges/` directory of the first recipe version. After checking
    the plan it deletes any `sites/*.bgzf` file that is no longer in
    `windows.tsv` (11 stride-16 rows dropped out of the stride-8 plan).
  - Expected download: about 2,037,237,990 bytes. That is 2,031,353,856 bytes
    of site ranges, 3,000,550 of `.tbi` files and 2,883,584 of header ranges.
- `build.sh` decodes with `scripts/gnomad_dp.py`, which is pure stdlib and
  writes no bytecode. Its self-test uses synthetic BGZF data covering:
  - a cut final block and a truncated record;
  - a first record cut by the range end;
  - a mid-line virtual offset, which is rejected;
  - the tabix window bounds;
  - two FORMAT layouts, every missing form, saturation, and fatal tokens.
- `verify.sh` re-decodes every range with its own gzip-member walk, its own
  first-record extraction and window test, and its own field parser. It then:
  - compares every sample byte for byte;
  - re-applies the missing (255), saturation (254) and skip rules, checks
    the skip counts against `ingest_stats.json`, and fails if an emitted
    record has more than 50% missing values;
  - fails if any two samples share a sha256;
  - fails if the median identical-byte fraction between consecutive emitted
    samples on the same chromosome exceeds 0.25;
  - checks the aggregate statistics: missing at most 0.10, median DP between
    15 and 60, top value share at most 0.5, at least 50 distinct values;
  - checks the index and manifest totals.
- Logs are written to `.data/logs/gnomad_hgdp1kg_v312_format_dp_read_depth_u8/`.
