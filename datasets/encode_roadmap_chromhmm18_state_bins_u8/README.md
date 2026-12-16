# Roadmap Epigenomics ChromHMM 18-state chromatin-state bins (uint8, hg19)

One whole-genome uint8 sample per Roadmap reference epigenome: the ChromHMM
state number (1..18) of the Roadmap **18-state expanded model** (H3K4me3,
H3K4me1, H3K27ac, H3K36me3, H3K27me3, H3K9me3) for every consecutive 200-bp
bin of chr1..chr22, chrX (hg19, karyotype order). 40 of the 98 epigenomes
distributed by the ENCODE portal are taken.

| | |
|---|---|
| Source | ENCODE portal, `type=Annotation`, `annotation_type=chromatin state`, `award.project=Roadmap` (98 annotations, all "ChromHMM 18-state model for ...") |
| Files | one hg19 `bigBed bed9` per annotation (`E###_18_core_K27ac_dense.bb`), status *archived* but downloadable; 40 pinned in `sources.tsv` with ENCODE md5 + size |
| Download | 308,910,183 bytes (40 files, 4.9-10.7 MB) + small JSON |
| Output | 40 samples x 15,181,508 bins = 607,260,320 bytes, series `chromhmm18_state_u8` |
| License | ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions." (checked live by `download.sh`) |

## Selection

`discover.sh` (run once, 2026-12-16) queried the search API and
`scripts/select_files.py` validated every annotation (18-state description,
exactly one bigBed, hg19, bed9, output type "semi-automated genome annotation",
Roadmap aliases), sorted them by ENCSR accession and took ranks
`round(i*97/39)`, i = 0..39. The 15-state core model, ENCODE v4 ChromHMM,
Segway and other assemblies are not in this query and would be fatal if they
were. The 40 picks span ESC/iPS (E003, E016, E020), ESC-derived cells, blood
cells (B, T, monocytes, HSC), fetal and adult tissues, primary cultures and
cancer lines (A549, HepG2).

## Conversion

1. `download.sh`: checks the ENCODE policy sentence; per file, fetches
   `/files/<ENCFF>/?format=json&frame=object` and requires assembly hg19,
   bed9 bigBed, the pinned ENCSR, alias, md5sum and file_size; downloads
   `/files/<ENCFF>/@@download/<ENCFF>.bigBed` with `curl -L` (the signed S3
   redirect is resolved fresh each run), resumable and stall-bounded; requires
   size + md5 match and a full decode (`scripts/bigbed.py check`).
2. `build.sh`: `scripts/bigbed.py` (pure stdlib: header, chrom B+ tree,
   R-tree leaves, zlib blocks; self-tested on synthetic bigBeds incl.
   negatives) decodes records `chromId, start, end, "N_Mnemonic\t0\t.\tstart\tend\tR,G,B"`.
   The state name must be one of the 18 model mnemonics (`1_TssA` ...
   `18_Quies`); its integer is the value, unchanged. Each kept chromosome must
   have the hg19 size and be tiled from 0 with no gaps or overlaps on the
   200-bp grid; the segment state is repeated `(end-start)/200` times.
   Chromosomes are concatenated chr1..chr22, chrX. chrY and chrM are validated
   but not emitted, so male and female epigenomes share one layout.
3. `verify.sh`: re-derives every sample with an independent decoder (sequential
   walk of back-to-back zlib streams in the data section, own chrom-tree
   reader, no R-tree) and requires byte identity, then checks index fields,
   value range 1..18, sha256, manifest counts, non-degeneracy (>= 12 distinct
   states, mode share < 0.95, >= 50,000 runs) and no duplicate samples.

**Bin grid (floor, not ceil).** The screener suggested ceil-to-bins for the
last partial bin. The source does not label that bin: on ENCFF863LWS every
chromosome's segmentation ends at `floor(size/200)*200` (zero gaps, every
boundary a multiple of 200), because ChromHMM bins the genome into whole
200-bp bins. Ceil would invent a label. So each chromosome contributes
`floor(size/200)` bins (15,181,508 per sample). If a final segment ever ends
exactly at the chromosome size, its sub-200-bp tail is dropped and counted as
`tail_truncations` in the index. Any other off-grid boundary is fatal. Build
and verify apply the same rule. Chromosome bin offsets are in
`filtered/<id>/build_stats.json`.

## Character of the data and caveats

- The data is long-run categorical. On the smallest file (E045 T cells, not in
  the selection), 18_Quies covers 77.0% of bins, with 326,931 runs (mean run
  of about 46 bins); xz compresses one sample 35x. In the strict_v2 windows
  (4 x 65,536 values at 1/8..7/8 of the file) its mode share is 0.782, just
  under the 0.80 fill-warning line. The least-segmented selected files (E038,
  E047, E099, E040) may come close to that line too. Larger files (more
  segments) have lower quiescent fractions.
- These are labels from a fitted HMM, not a direct measurement. The integer
  order is the model's published state order (active TSS → flanks →
  transcription → enhancers → ZNF/Het → bivalent → Polycomb → quiescent), so
  the values have an ordinal reading but no arithmetic one.
- The ENCODE file status is "archived", meaning superseded in the portal's
  view by newer ENCODE annotations. The files remain public and are pinned by
  md5.
- Nearest local families: other categorical u8 state timelines
  (`uci_mhealth_activity_state_u8`, `uci_metropt3_digital_states_u8`). This
  is a genomic segmentation with 18 levels and bursty short regulatory
  segments; Strict v2 has not been run yet.
