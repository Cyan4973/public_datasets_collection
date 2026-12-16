# 4DN Hi-C contact coordinates, RAD21-AID HCT-116 (Casellas lab), int32

First-mate genomic coordinate (`pos1`) of every Hi-C contact (filtered,
deduplicated ligation read pair) in 4DN DCIC contact lists (`.pairs.gz`, pairs format v1.0,
GRCh38). The source is the Casellas-lab in situ Hi-C (MboI) series on
HCT-116 cells with auxin-inducible-degron-tagged cohesin (RAD21-mAID). It covers
cohesin depletion and recovery time courses, combined with ATP depletion and
transcription or replication inhibition
(Vian et al., Cell 2018, PMID 29706548). Each file gives one little-endian
int32 sample: `pos1`, the 1-based bp position in native file order. `pos2` is
parsed and validated but not emitted (see Series).

## Source and rights

- 4DN Data Portal search API (anonymous JSON) for selection metadata, and the
  anonymous `4dn-open-data-public` S3 bucket for the files themselves.
- Rights: the AWS Open Data Registry entry for the bucket
  (`awslabs/open-data-registry/datasets/4dnucleome.yaml`) states
  *"License: External data users may freely download, analyze, and publish
  results based on any 4DN data provided here without restrictions."*
  This is an explicit no-restrictions statement, not a named SPDX license.
  `download.sh` re-checks the sentence on every run. Citation of 4DN is
  requested; see `manifest.toml` `[license].citation`.
- HCT116 is a public cancer cell line, so there is no personal data. Read IDs,
  chromosome names, pos2, strands, pair types and MAPQs are dropped.

## Selection (deterministic, `scripts/select.py`)

1. Released `FileProcessed` pairs files with `file_type = contact list-replicate`,
   `genome_assembly = GRCh38`, experimental lab `Rafael Casellas, NIH`,
   biosource `HCT116 with Crispr generated mClover and AID-tagged RAD21`,
   dataset `Hi-C on RAD21-AID tagged HCT-116`, `in situ Hi-C`, `MboI`, and
   experiment bucket `HiC Processing Pipeline - v0.3.0`. This gives 168 files in 31
   conditions (17.2 GB would be all 336 Casellas copies).
   - Every replicate appears twice on the portal: an original 2018 processing
     (bucket `processed file`) and the 2024 DCIC v0.3.0 reprocessing. They are
     runs of the same reads (sizes within ~2%), so only the v0.3.0 copy is
     eligible. Taking both would add near-duplicate samples.
   - Excluded: `contact list-combined` merged files, the in situ ChIA-PET files
     of the same cell line, the Lieberman Aiden lab RAD21-AID HCT-116 series,
     and Casellas Hi-C on other biosources (activated B cells).
2. For each condition, keep the file with the smallest `(file_size, accession)`.
   This gives 31 files and 1,093,941,618 bytes, all pinned with accession, URL,
   file_size, portal md5 and pairsqc `Total reads` in `scripts/selection.tsv`.

The smallest-per-condition rule favours the lower-depth replicate of each
condition. In exchange it covers every condition of the series within a
~1.1 GB download. Taking two per condition would mean ~2.45 GB downloaded and
~1.3 GB of output, over the 1 GB cap.

## Conversion

- `scripts/pairs.py` inflates the BGZF members in sequence
  (`zlib.decompressobj(31)` looped over `unused_data`; zlib checks each
  member's CRC32/ISIZE) and streams the lines. The decompressed text is never
  stored.
- Header validation (fatal): first line `## pairs format v1.0…`,
  `#sorted: chr1-chr2-pos1-pos2`, `#shape: upper triangle`,
  `#columns: readID chrom1 pos1 chrom2 pos2 strand1 strand2 pair_type mapq1 mapq2`,
  and `#chromsize` lines that equal the 24 GRCh38 primary chromosomes with their
  GRCh38 lengths. (The file says `#genome_assembly: unknown`; the chromsizes
  are the evidence for GRCh38, matching the portal's `genome_assembly`.)
- Row validation (fatal): 10 fields; chromosomes in the 24-chromosome set;
  `1 <= pos <= chromsize(chrom)` (so `<= 248,956,422 < 2.5e8`);
  `(chrom1, chrom2)` blocks strictly increasing in byte-lexicographic order
  (`chr1, chr10, …, chr19, chr2, …, chrX, chrY`); `(pos1, pos2)` non-decreasing
  inside a block; upper triangle (`chrom1 <= chrom2` in karyotypic chr1..chr22, X, Y order, i.e.
  the `@SQ` order pairtools uses to flip mates, so `(chr2, chr10)` is valid and sorts
  after `(chr10, chr10)`; and `pos1 <= pos2` within
  a chromosome); BGZF EOF block present.
- Contig policy: **keep every row in native order**. The DCIC pipeline already
  limits contacts to chr1-22, X and Y (no chrM, unplaced or alt contigs in
  `#chromsize`), so nothing needs to be dropped. A row on any other contig
  is fatal rather than silently filtered.
- Output: `int(column 3)` goes to `hic_contact_pos1_i32`, one
  `<NN>_<condition_slug>__<accession>.i32` file per source file, as little-endian
  int32. Column 5 (`pos2`) is parsed and checked (range, upper triangle, in-block
  sort) but not written.

## Series

| series | meaning | character |
|---|---|---|
| `hic_contact_pos1_i32` | first-mate coordinate | sawtooth: non-decreasing within each of up to 300 chromosome-pair blocks, then resets |

**pos2 was dropped after measurement.** The first build emitted both `pos1` and
`pos2`. The Strict v2 redundancy check (`tools/autocollect/strict_v2.py gate`,
2026-12-16) gave the opposite of the screener's expectation:

- `pos1` is **not redundant**: nearest fdist 0.314 (`zenodo_marine_dom_mz_f32`,
  not a clone), `gdc_ssm_position_u32` at fdist 0.367 with d_bf 0.90; best
  depth-3 ratio 2.16 (`zl.delta_int`); production gap -2.55%.
- `pos2` **is a Strict v2 clone** of `eht_visibility_weight_f32` (fdist 0.096,
  d_bf 0.024, c_top3 0.024) and of `lat_photon_energy_f32`. Its native byte stream
  is nearly incompressible (best ratio 1.21, `zl.range_pack`), so by the corpus
  definition it adds nothing over existing families.

So `pos2` is not emitted. It is still parsed and validated. It could only become
distinctive through a derived transform (for example `pos2 - pos1` contact
distance), which this collection does not apply.

## Realized output (build 2026-12-16)

- 31 samples (one per file), 73,803,330 values in total
  (1,081,987 to 5,157,760 per file; median 1,853,378).
- 295,213,320 bytes primary.
- Every file has all 300 upper-triangle chromosome-pair blocks of the 24
  chromosomes. 61-81% of rows are intra-chromosomal. Pair types are only
  UU/UR/RU.
- In all 31 files the row count equals the portal pairsqc `Total reads`.
  build.sh and verify.sh treat any mismatch as fatal.

## Scripts

- `download.sh`: registry license check, then the portal JSON plus
  `select.py check` (fatal if a pinned file vanished or changed), then 31
  resumable curl downloads with size and md5 checks plus BGZF/EOF/header checks.
- `build.sh`: parser self-test on synthetic BGZF, then parse and write the
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`
  (per-file rows, blocks, intra/inter counts and pair types). A row count that differs
  from the pairsqc `Total reads` is fatal.
- `verify.sh`: re-checks the source md5s, then re-decodes with the stdlib `gzip`
  module and an independent parser. It re-checks domain, chromosome and in-block
  monotonicity, compares the bytes and sha256 of every sample, checks min/max and
  degeneracy (at least 1,000 distinct values), and matches the manifest
  sample_count and total_size_bytes.
