# HPRC PGGB pangenome-graph path node-id walk uint32 development

## Outcome

Accepted `hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32` from the immutable
HPRC freeze1 `hprc-v1.0-pggb` per-chromosome pangenome graphs.

This is the first variation-graph material in the corpus. It is distinct from
the accepted HPRC recipes, which cover HiFi pulse widths, ONT
modification probabilities, ONT read lengths and Bionano label positions.
Those recipes use read and optical-map files from the same bucket. This one
uses the PGGB graph builds, which no recipe has touched. The
graph-topology id modality already exists locally (OSM way references i64,
SNAP road-network edges i32, SuiteSparse SNAP column pointers u32), so the
novelty is a new source rather than a new modality. Strict v2 places it far from
all of these.

## Source and rights

- Source: `s3://human-pangenomics/pangenomes/freeze/freeze1/pggb/chroms/{chr19,chr20,chr21,chr22,chrY}.hprc-v1.0-pggb.gfa.gz`,
  anonymous HTTPS, LastModified 2021-12-03
- Compressed bytes: 1,582,118,535. Pinned by size and multipart S3 ETag
  (8 MiB parts) in `scripts/files.tsv`, recomputed at download. SHA-256
  values are recorded in `inventory.tsv` and re-checked by `build.sh`.
- Build: pggb 0.2.0 wgg.88 (wfmash 0.6.0, seqwish 0.7.1, smoothxg 0.6.0,
  odgi 0.6.2), `-p 98 -s 100000 -n 90 -k 311 -O 0.03` for chr1-22, X and Y.
  The README is pinned by MD5.
- License: CC0 1.0. The AWS Open Data registry entry `hpgp-data.yaml`
  states `License: "[Creative Commons CC0 1.0 Universal](...)"` for
  resource `arn:aws:s3:::human-pangenomics`, the whole bucket. `download.sh`
  re-checks this on every run. Five accepted `aws_human_pangenomics_hprc`
  recipes rely on the same evidence.

## Shape and conversion

Each natural record is one GFA v1.0 `P` line: one assembly-contig path, either
a CHM13 or GRCh38 chromosome or an HPRC haplotype contig. A sample holds the node
id of every step in stored order. The trailing `+`/`-` orientation is validated
on every step and then dropped as a separate boolean component; its count
appears only as index metadata. Node ids are odgi's compact 1..N
ranks in the path-guided 1D layout, so their deltas are meaningful: forward
stretches advance by +1/+2, reverse contigs descend, satellites and segmental
duplications loop, and translocations and contig ends jump. No delta coding,
renumbering, truncation or merging is applied.

The selection never looks at id values:

- paths under 1,000 steps are dropped whole
- chrY: every remaining path is kept (266 of 307)
- chr19-22: both reference paths, plus every 16th haplotype P line in stored
  order. K=16 is the smallest stride that keeps the autosomes at or under 75M
  ids, computed from step counts only.

chrM (`-s 1000`) is excluded.

## Accepted output

- Graphs: chr19 (3,021,157 nodes, 1,072 P lines), chr20 (2,820,570 / 824),
  chr21 (2,760,531 / 3,029), chr22 (3,759,736 / 1,757), chrY (318,340 / 307)
- Samples per graph: chr19 63, chr20 53, chr21 160, chr22 98, chrY 266
- Stride K: 16 (autosome ids 65,271,686 of a 75,000,000 budget)
- Reference paths: 9 (chm13# and grch38# on each autosome, grch38#chrY)
- Primary samples: 640
- Primary values: 78,621,723
- Primary bytes: 314,486,892
- Sample length: min 1,076, p05 2,496, median 25,800, p95 620,048,
  max 3,711,946 steps
- Reverse steps: 36,774,346 (46.8%; not emitted)
- Largest node id: 3,759,736
- Strict v2: OK. The nearest family is the r2r SBE3 CTD temperature-frequency
  u32 series at fdist 0.395 (d_bf 1.58, c_top3 1.87). best_bf is 25.9 with top
  op `zl.range_pack`; the production gap is -5.68%. No redundant series,
  sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge, exit 0 in 68 s. Its independent zlib reader
  and parser re-derived all 640 samples byte for byte and recomputed K=16 and
  the selection. Index fields, manifest totals and floors all matched.
- Locality: `build.sh` and `verify.sh` make no network calls and read only
  `.data/downloads/<id>/`. No script holds credentials.
- Bytes: read with stdlib `array('I')`.
  - chm13#chr19: 2,660,668 steps over 1,296,625 distinct ids; 98.8% of values
    exceed 65535; top deltas are +1, +2, +3, -1, -2.
  - Reverse contigs are almost purely descending.
  - No exact-duplicate samples.
  - Per-graph haplotype statistics: reverse fraction 0.42-0.63, |delta|<=3
    share 0.66-0.91, revisit fraction 0.44-0.56 on the autosomes and 0.80 on
    chrY.
  - On chr20, 15 contigs (and the chm13#chr20 reference) show 16-38% jumps
    larger than 1000, with very few distinct ids, in the centromeric satellite
    layout range. This is genuine repeat structure.
- Near-duplicates: measured as orientation-agnostic step-bigram containment.
  19/264 chrY, 2/155 chr21 and 1/88 chr22 samples have at least 99% of their
  bigrams inside another walk, and the median sample is 87-94% contained.
  This is inherent to haplotypes of one species, is limited by the autosome
  stride, and is not disqualifying.
- Rights: read the downloaded registry YAML in full. The CC0 line and the
  bucket ARN are present.
- Novelty: `novelty.py --terms` found no pangenome, pggb or odgi material
  locally or downstream. `--type` found 0 same-type and 0 same-instrument
  families. `--url` crashes on an unrelated bracketed URL in the corpus, so
  the URLs were grepped manually: no existing recipe uses the pggb/ keys.
- Homogeneity: one build and one parameter set, as shown by the README command
  line. One quantity, one component, one series.

## Caveats

- Node ids are layout ranks, not physical measurements. They are kept as a
  native, ordered index stream with meaningful deltas, like accepted families
  such as the 4DN `bin2_id`, EER event addresses and ATLAS channel idx.
- chrY supplies 42% of the samples but only 17% of the values. It comes from
  18 individuals and holds many short, sometimes misassigned contigs.
- Extraction ratio is about 20%, because the P lines are only reachable by
  decompressing the whole plain-gzip graph.
