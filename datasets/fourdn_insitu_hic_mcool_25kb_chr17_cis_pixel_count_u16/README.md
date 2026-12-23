# 4DN in situ Hi-C mcool, 25 kb: raw pixel counts of the chr17 x chr17 cis block (uint16)

The raw contact counts of Hi-C contact matrices. A cooler stores a matrix as
a sparse pixel table (`bin1_id`, `bin2_id`, `count`) sorted by `(bin1, bin2)`,
with a CSR row pointer `indexes/bin1_offset`. Only the symmetric upper
triangle is stored. This recipe collects `count`, the number of valid
ligation read pairs per non-zero 25 kb x 25 kb pixel. It keeps the
intra-chromosomal chr17 x chr17 block in stored order, from released 4DN DCIC
mcools of in situ Hi-C experiments selected in nine labs (46 of the 77 selected files, from seven labs, are
kept; see Realized output).

## What is collected

- **Primary series `hic_25kb_chr17_cis_pixel_count_u16`**: one sample per
  kept mcool file (one lab x biosource x condition, merged replicates). For
  each chr17 row `r` (bins 99,638..102,968), in order, the sample holds the
  counts of the row's leading pixels with `bin2_id < 102,969` (first chr18
  bin). Because `bin2_id` increases within a row, starting at or after the
  diagonal, these leading pixels are exactly the row's cis pixels. The source
  stores counts as int32 (checked); they are narrowed losslessly to
  little-endian uint16.
- Structure inside a sample: each row starts at its diagonal pixel, the
  largest value (hundreds to about 10^4 depending on depth). The counts then
  decay along a power law with genomic distance into long runs of 1s and 2s.
  Near the diagonal the row is dense; far from it, pixels thin out. The next
  row then restarts at its own diagonal. This sawtooth is the data, not iid
  counts.
- Not emitted: `bin1_id` and `bin2_id`. `bin2_id` of the same block is
  decoded for the cis cut and validation; a different block of it is already
  collected in `fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32`. Also not
  emitted: trans pixels of the chr17 rows (decoded, validated, dropped),
  balancing weights, other resolutions and other chromosomes.

## Why one chromosome's cis block

The 77 selected files total 456 GB, and their full 25 kb pixel tables hold
tens of billions of pixels. Rule 7 needs a coherent bounded subset that can
be fetched directly. The cooler format gives one natively:
`indexes/chrom_offset` maps chr17 to its bin range, `indexes/bin1_offset`
maps that to a contiguous pixel range, and within each row the cis pixels
form a prefix. The chr17 x chr17 block is therefore an addressable unit of
the stored matrix (the intra-chromosomal contact map of one chromosome). It
is not a tile cut by the recipe. The same chromosome is used for every file,
and it is the chromosome of the accepted bin2_id recipe. A saturated chr17
cis block has at most 3331 x 3332 / 2 = 5.55M pixels (11.1 MB as uint16), so
the output stays under 1 GB with every file kept.

Probe measurements (2026-12-22, metadata and a few full payloads):

| file | cooler | upstream | chr17 row pixels | cis pixels | max | share of 1s | status |
|---|---|---|---|---|---|---|---|
| 4DNFIROIPOCX (Zhong H1 ammonium acetate) | 0.9.3 | 2.5 GB | 2,178,957 | 1,069,926 | 1,623 | 0.63 | keep |
| 4DNFIRB1EYHY (Dekker K562 buffer/HindIII) | 0.8.3 | 2.1 GB | 1,873,063 | 914,683 | 1,455 | 0.61 | keep |
| 4DNFIPBKVIZY (Dekker K562 DpnII 1 h) | 0.8.3 | 1.5 GB | 1,630,674 | 657,648 | 325 | 0.73 | keep |
| 4DNFIRO3DQCO (Ren H9 cardiac mesoderm) | 0.8.3 | 12.0 GB | 12,636,501 | 3,431,038 | 9,174 | 0.37 | skip_duplicate_pixels |
| 4DNFIXVAKX9Q (Aiden GM12878 DpnII) | 0.7.6 | 3.9 GB | 2,842,782 | 1,421,119 | 4,032 | 0.63 | skip_unsorted_rows |
| 4DNFI244AS29 (Lis K562 control) | 0.7.6 | 1.5 GB | 715,711 | 404,312 | 499 | 0.65 | skip_unsorted_rows |

The fetched payload is about 1.3-1.6 MB per GB of upstream file: 3.3 MB for
a 2.5 GB file, 43 MB for the 27 GB GM12878 map, 38 MB for the 26 GB H1 map.
The realized download was 762,974,494 bytes (`download.latest.log`) for the
original 78-file selection; after the non-crosslinked file 4DNFIO7SXNA9 was
excluded and its 3,277,500 bytes of blocks removed, 759,696,847 bytes remain
in the downloads directory.

Realized output (rebuild of 2026-12-22 after the non-crosslinked exclusion,
numbers measured from `samples.jsonl`, the sample files and `inventory.tsv`):

- **46 samples** (of 77 pinned files), 64,064,418 uint16 values, 128,128,836
  bytes. Median 1,315,284.5 values per sample (middle pair 1,303,286 and
  1,327,283); range 614,410 (4DNFIFBPTHCU, Lieberman Aiden GM12878 in agar
  plugs, crosslinked) to 2,396,565 (4DNFITGIC2J8, Dekker HFFc6 FA+DSG DpnII).
- Depth: cis count sums range from 1,590,241 (4DNFIPBKVIZY, Dekker K562 DpnII
  1 h) to 61,915,467 (4DNFITGIC2J8), about 39x.
- Largest count per kept sample: 325 (4DNFIPBKVIZY) to 21,653 (4DNFITGIC2J8).
  Overall share of 1s: 0.605 (0.454-0.734 per sample). Strict v2 mode_share
  0.742, below the 0.80 fill threshold, so no fill warning.
- Skips: 24 skip_duplicate_pixels (19 of the 25 cooler 0.8.3 files, 5 cooler
  0.7.6 files), 7 skip_unsorted_rows (all cooler 0.7.6), 0 skip_overflow (the
  largest count of any file, skipped ones included, is 37,787), 0 skip_hollow.
  The skips follow the cooler version that wrote the file. Kept: 40 of the 40
  cooler 0.9.3 files and 6 of the 25 cooler 0.8.3 files; no 0.7.6 file is
  kept.
- Kept per lab: Bruneau 17, Lieberman Aiden 11, Dekker 7, Rowland 4, Zhong 4,
  Cremins 2, Huangfu 1. **Every Ren (10) and Lis (2) file was skipped**, so
  7 of the 9 selected labs contribute. 17 of the 46 samples are Bruneau
  WTC-11-derived cardiac or primitive-streak cells (different differentiation
  stages, TBX5 genotypes and dTAG conditions); this is the largest
  biosource cluster.
- Per-file decode status, counts and maxima: `inventory.tsv` in the downloads
  directory.

## Selection (scripts/selection.tsv)

The rule (`qualifies` + `group_select` in `scripts/fourdn_mcool_count.py`) is
applied to the portal search JSON of released GRCh38 in situ Hi-C mcools (485
files on 2026-12-22):

- experiment_type "in situ Hi-C" (no Micro-C, DNase Hi-C, HiChIP and so on),
  processed by "4DN DCIC, HMS"; GRCh38; file_type "contact matrix"; released;
- replicate_info "merged replicates" (no per-replicate or unreplicated
  files, so no read is counted in two samples of one condition);
- file_size >= 1 GB, so every sample is deep enough to use the upper byte
  near the diagonal;
- excluded: the Jesse Dixon lab (all its files: the RPE-1 series used by the
  accepted bin2_id recipe and patient PBMC/bone-marrow material), the
  Rafael Casellas lab and every "AID-tagged RAD21" biosource (the HCT116
  RAD21-AID series of the accepted .pairs recipe and its Aiden-lab
  counterpart), and primary donor tissue (heart left atrium/ventricle donors,
  olfactory epithelium);
- excluded: non-crosslinked Hi-C, i.e. any condition containing "w/out
  crosslinking" or "without crosslinking" (case-insensitive). This is a
  negative-control protocol with a different generation process, not standard
  crosslinked in situ Hi-C. Among otherwise selected files it removes only
  4DNFIO7SXNA9 (Lieberman Aiden GM12878, in agar plugs, w/out crosslinking),
  which an earlier build kept as a clear outlier (0.831 share of 1s, 329,953
  cis pixels). No replacement file is added;
- excluded: any accession named anywhere in the two accepted 4DN recipe
  directories. This drops 4DNFIUMP8ZZ6 (Bruneau WTC-11 undifferentiated),
  which the bin2_id recipe's README mentions as a file used only during
  scouting;
- one file per (experimental lab, biosource, condition): the most recently
  created one. Where a group has both an original merged file and a 2024
  DCIC re-processing of the same reads (hi-c-processing-pairs 0.3.0, cooler
  0.9.3), the re-processing is kept and the original is not.

This gives 77 files: Dekker 22, Bruneau 18, Lieberman Aiden 14, Ren 10,
Zhong 4, Rowland 4, Cremins 2, Lis 2, Huangfu 1. They cover 29 (lab,
biosource) pairs, with conditions such as crosslinker, enzyme, digestion
time, differentiation stage, knock-outs and drug treatments. `download.sh`
re-applies the rule with `check-portal`. It also fails if any pinned
accession appears anywhere in the two accepted 4DN recipe directories.

## Files skipped whole (never clipped, re-sorted or merged)

`inventory.tsv` records a status for every file. Four rules skip a file
whole, applied in this order:

1. `skip_duplicate_pixels`: a chr17 row stores the same `(bin1, bin2)` more
   than once. This is a coarsening artifact in some cooler 0.8.x files: a row
   appears as two ascending runs that both start at the diagonal (seen in
   4DNFIRO3DQCO, confirmed with `bin1_id`). Summing or dropping the
   duplicates would change values, so the file is skipped.
2. `skip_unsorted_rows`: a row's `bin2_id` is not strictly increasing. The
   screener asked for a non-decreasing check; strict is used because equal
   neighbours are duplicates and are caught by rule 1. The 25 kb level of
   mcools coarsened by cooler 0.7.6 (the 2018 files) stores each row as about
   25 disjoint ascending runs, so its stored order is not the cooler row
   order. Re-sorting would make those samples a permutation that no other
   file has, so these files are skipped too. A draft of this recipe
   re-sorted such rows; it was changed to skip them, to keep the screener's
   check and the stored order.
3. `skip_overflow`: any cis count > 65535 (the 25 kb diagonal of a very deep
   map). It did not fire: the largest count of any file is 37,787 (a skipped
   Dekker map) and the largest kept count is 21,653.
4. `skip_hollow`: the largest cis count is < 256, so the 16-bit width would
   be hollow.

`verify.sh` recomputes every status independently. It uses a dict-based cis
extraction with its own order check, and requires that skipped files have no
sample.

## Download (range-based, curl only)

`download.sh`:

1. runs the synthetic self-test;
2. fetches the AWS Open Data Registry entry and requires the 4DN License
   sentence;
3. fetches the portal JSON and requires every pinned file to still be the
   selected file of its group, with the same size, md5, URL, lab, biosource,
   condition and replicate_info. It also requires no overlap with the
   accepted 4DN recipes;
4. checks liveness with a one-byte range GET;
5. iterates `fourdn_mcool_count.py meta-plan`. In each round, every file's
   HDF5 walk reports the aligned 128 KiB blocks it lacks. The walk goes
   superblock → `/resolutions/25000` attributes → chroms/indexes/pixels
   dataset headers → chroms and index chunks → every missing chunk-B-tree
   node of the chr17 span (breadth-first, so deep files resolve in about 5
   rounds rather than one round per leaf) → the covering `bin2_id` and
   `count` chunk blocks. `scripts/fetch_range.sh` requires HTTP 206,
   `Content-Range: bytes a-b/<pinned size>`, the pinned S3 ETag and an exact
   length. Python never touches the network;
6. runs `fourdn_mcool_count.py inventory`, which decodes, validates and
   classifies every file and writes `inventory.tsv`. It fails if fewer than
   20 files are kept. (After the selection change only the cached portal
   JSON was re-checked and `meta-plan` / `inventory` re-run locally: no new
   block was needed.)

## Decode and validation

`scripts/mcool_h5.py` is copied unchanged from the accepted
`fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32` recipe. It is a pure-stdlib
HDF5 reader (superblock v0, v1 object headers, symbol-table groups,
attributes, v1 chunk B-trees, filters shuffle+deflate or deflate only).
`scripts/fetch_range.sh` is copied from the same recipe, and
`scripts/fourdn_mcool_count.py` is adapted from its `fourdn_mcool.py`. The
adaptations: the count column, cooler v2/v3 header variants, the cis cut,
skip classification, and a breadth-first B-tree prefetch planner.
`scripts/selftest.py` writes cooler-shaped HDF5 files byte by byte (writer
from the same recipe, two-level chunk B-trees) and checks:

- the cis extraction against an independent expectation, for both filter
  pipelines, three chunk sizes, v2/v3/v3-string headers and int32/int64
  counts;
- the BlockStore loop;
- the four skip classes;
- rejection of 15 corrupted variants, among them a float count column, a
  zero count, the lower triangle, a missing count chunk and a v2 header
  carrying storage-mode.

Checks per file, all fatal:

- Header: HDF5::MCOOL and HDF5::Cooler; format v3 with symmetric-upper, or
  v2 without storage-mode; fixed 25 kb bins; nbins 123,541; chr1-22,X,Y with
  the GRCh38 lengths.
- Lattice: chrom_offset equals the cumulative ceil(length/25000).
- CSR pointer: bin1_offset is monotone, from 0 to nnz.
- Dtypes: bin2_id is int64; count is an integer type (a float count aborts
  and is never rounded).
- Rows: the first pixel is >= the diagonal; bin2 < nbins; every count >= 1;
  the decoded span length equals the bin1_offset difference.
- Degeneracy: at least 1,000 cis values and 100 distinct values in each kept
  file.

`verify.sh` re-decodes every file from the blocks. It re-derives the cis
counts with the second method and compares the samples value for value. It
also checks the statuses, the index rows, min/max taken from the stored
uint16 values, that no sample is constant or duplicated, that the files on
disk match the kept files, and the manifest totals.

## License

The AWS Open Data Registry entry for `arn:aws:s3:::4dn-open-data-public`
says: "License: External data users may freely download, analyze, and
publish results based on any 4DN data provided here without restrictions."
The two accepted 4DN recipes rely on the same statement. 4DN asks to be
cited (see manifest).

## Relation to existing families

- `encode_hic_intrachrom_1mb_contact_counts_u32`: Hi-C counts from a
  different archive (ENCODE .hic, Juicer), at 1 Mb resolution, as dense
  matrices, uint32 with 1.2% of values above 65535. This recipe stores sparse
  upper-triangle CSR values at 25 kb, mostly small counts, in uint16.
- `fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32`: same archive and file
  format but a different column (the bin index, not counts) and disjoint
  files (the Dixon lab is excluded here).
- `fourdn_hct116_rad21aid_hic_pairs_positions_i32`: read-pair coordinates
  from .pairs files (HCT116 RAD21-AID excluded here).
- Byte-level neighbours (Strict v2 gate, `tools/autocollect/strict_v2.py`,
  build phase): verdict OK, not redundant. The nearest family is
  `tenx_chromium_3p_v3_filtered_umi_counts_u16` with fdist 0.284; the clone
  threshold is 0.15. Its compression response is close, though: d_bf 0.042
  and c_top3 0.042 are both under their thresholds (0.05, 0.10), and best_bf
  is 7.16 here against 6.87 there. Feature-space distance is what separates
  the two. The next neighbours are further away: IDEAL household mains
  power (fdist 0.445), Cloudnet LD40 backscatter (0.452). This family's
  production gap is +3.83% (best_bf 7.16 vs production geomean 7.69, top op
  `zl.range_pack`). The overall share of 1s is 0.605 (Strict v2 mode_share
  0.742), below the 80% fill threshold.

Caveats: depth differs about 39x between samples (cis sums 1.59M to 61.9M). Depth scales the
diagonal amplitude and the density of the far-from-diagonal tail; it does
not change the unit, lattice or generation process. The 4DN experiment sets
are treated as disjoint read sets. The portal does not let the recipe prove
that two experiment sets of the same lab and biosource share no library.
