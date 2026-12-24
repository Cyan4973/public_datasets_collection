# HPRC year-1 PGGB pangenome graphs: node-ID walks of embedded contig paths (uint32)

For each assembly contig embedded in a PGGB human pangenome graph, the ordered
list of graph node identifiers it traverses, as written in the step list of its
GFA v1.0 `P` line, with the `+`/`-` orientation dropped. One uint32 sample per
`P` line (one path).

- Source: Human Pangenome Reference Consortium, AWS Open Data bucket
  `s3://human-pangenomics`,
  `pangenomes/freeze/freeze1/pggb/chroms/<chrom>.hprc-v1.0-pggb.gfa.gz`
  (HPRC freeze1 `hprc-v1.0-pggb`, PGGB build wgg.88, HPRCy1v2genbank release
  candidate 2, LastModified 2021-12-03).
- License: CC0 1.0. The AWS Open Data registry entry
  (`awslabs/open-data-registry/datasets/hpgp-data.yaml`, resource
  `arn:aws:s3:::human-pangenomics`) states
  `License: "[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)"`.
  `download.sh` re-checks this on every run. Three accepted HPRC recipes rely on
  the same evidence.
- Download: chr19, chr20, chr21, chr22 and chrY graphs, 1,582,118,535 bytes,
  pinned by size and multipart ETag in `scripts/files.tsv`.

## What the numbers are

PGGB (wfmash all-to-all alignment, seqwish graph induction, smoothxg
normalization, odgi path-guided sort) builds one variation graph per
chromosome from all HPRC year-1 haplotype assemblies plus CHM13 and GRCh38.
odgi writes nodes with compact ids 1..N in its 1D layout order. Every input
contig is embedded as a path. Its `P` line lists the nodes the contig walks
through, in order. Patterns in the walks:

- forward-aligned stretches advance by +1/+2/+3 past variant bubbles
- reverse-complement contigs and inversions give descending runs (on chrY
  about 48% of steps are reverse)
- satellites and segmental duplications revisit nodes (grch38#chrY: 212,850
  steps over 68,666 distinct nodes)
- translocations, contig ends and layout breaks give large jumps

Max node id: 318,340 on chrY. On chr19-chr22 it is in the millions, so the
values need more than 16 bits.

## Selection (value-independent)

- chrM is excluded. It was built with `-s 1000`, a different parameter
  regime, and all its paths are under 1,000 steps. chr1-18 and chrX are not
  downloaded, to bound the download.
- Paths with fewer than 1,000 steps (contig fragments) are dropped whole.
- chrY: every other path is kept (266 of 307, 13,350,037 steps).
- chr19-chr22: every reference path (`chm13#`, `grch38#`) is kept, plus every
  haplotype `P` line whose 0-based stored-order haplotype ordinal is a
  multiple of K. K is the smallest integer that keeps the autosome selection
  at or under 75,000,000 node ids (300 MB). One K is used for all four graphs.
  It is computed from `downloads/<id>/paths.tsv`, which `download.sh` writes
  before any sample exists: P-line order and step counts only, never node-id
  values. Autosome step volume could not be measured before download,
  because the files are plain gzip with the `P` lines after millions of `S`
  lines. Hence this rule instead of a hard-coded stride. The realized K is
  recorded in `filtered/<id>/ingest_stats.json`.
- No path is truncated, split or merged. One `P` line is one sample.

## Realized output (build 2026-12-23)

Graph sizes from `downloads/<id>/inventory.tsv`:

| graph | S (nodes) | P lines | steps (all paths) | kept paths | kept ids |
|-------|-----------|---------|-------------------|------------|----------|
| chr19 | 3,021,157 | 1,072 | 202,662,996 | 63 | 14,919,959 |
| chr20 | 2,820,570 | 824 | 235,459,828 | 53 | 18,989,287 |
| chr21 | 2,760,531 | 3,029 | 221,498,932 | 160 | 13,321,869 |
| chr22 | 3,759,736 | 1,757 | 204,983,152 | 98 | 18,040,571 |
| chrY | 318,340 | 307 | 13,368,428 | 266 | 13,350,037 |

- K = 16, so the four autosomes hold 65,271,686 ids (budget 75,000,000).
- Totals: 640 samples, 78,621,723 uint32 values, 314,486,892 bytes.
- 9 reference paths: chm13# and grch38# on each autosome, plus grch38#chrY.
- Path length: min 1,076, p05 2,496, median 25,800, p95 620,048, max
  3,711,946 steps.
- 36,774,346 of the steps (46.8%) are reverse. The orientation is not
  emitted.
- Strict v2 (`zlsim.py gate`) verdict: OK, no sibling clones.
  - Nearest family: an SBE3 CTD temperature-frequency u32 series at
    fdist 0.395, not a clone.
  - best_bf 25.9 (top op `zl.range_pack`), production gap -5.7%.

## Conversion

- Stream the gzip line by line. `S` lines are only counted, and their ids are
  checked to be 1, 2, 3, ... `L` lines are skipped on the first byte. Record
  order in these files is H, S..., P..., L...
- For a selected `P` line, split field 3 on `,`. Every token must end in `+`
  or `-`. `int(token[:-1])` gives the node id. Ids must lie in [1, S count].
- Write `array('I')` as raw little-endian uint32, in stored step order. No
  delta coding, renumbering or reordering.
- Sample file: `samples/<id>/pggb_path_step_node_id_u32/<chrom>_p<ordinal>_<path name>.bin`.
  The index row records the PanSN path name, P ordinal, haplotype ordinal,
  reference flag, reverse-step count (metadata only), graph node count,
  min/max and SHA-256.

## Homogeneity

The files come from one build: one pggb/wfmash/seqwish/smoothxg/odgi version
set and one parameter set (`-p 98 -s 100000 -n 90 -k 311 -O 0.03`). Every
sample is the same quantity, the node id of each step of a contig walk
through a chromosome graph. The node-id range differs between graphs (chrY
~3.2e5, autosomes millions), as path lengths do, but the generation process
and the step semantics are the same. They are kept as one primary series,
not one per chromosome: the chromosome graphs are statistical siblings.

## Files

- `scripts/files.tsv`: 5 pinned keys, sizes, multipart ETags (8 MiB parts).
- `scripts/gfa_paths.py`: stdlib streaming GFA v1.0 reader with the contract
  checks, the stride rule and the selection rule (used by download/build).
- `download.sh`: CC0 check, PGGB README check, HEAD pin check, resumable curl,
  multipart-ETag recomputation, gzip magic, full contract parse of every
  path, `inventory.tsv` (SHA-256, record counts) and `paths.tsv` (per-path
  step counts).
- `build.sh`: computes K, writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent zlib reader and step parser. It re-derives every
  sample byte for byte, recomputes K and the selection from its own step
  counts, and checks index fields, manifest totals and floors. It rejects
  constant or degenerate walks.

## Caveats

- Node ids are layout ranks, not physical measurements. Their numeric
  meaning (ordering and closeness along the sorted pangenome) comes from
  odgi's path-guided sort, so deltas are meaningful. They are still
  identifiers, and the nearest corpus families are graph-topology id streams
  (OSM way node refs, SNAP road-network edges) and sorted index streams.
- Extraction ratio: about 1.58 GB of gzip for 314 MB of uint32. Most
  of the downloaded bytes are node sequences and edges, plus haplotype paths
  that the stride leaves out.
- chrY holds many short, often misassigned contigs, and about half of its
  steps are reverse.
