# Janelia CellMap FIB-SEM organelle ground truth, 4 nm `all` class codes (uint8)

The Janelia CellMap project team annotated small crops of enhanced FIB-SEM
volumes by hand. The annotation is dense: every voxel gets a semantic class
from the CellMap ontology. The crops are published in the COSEM / OpenOrganelle
AWS bucket, at `<dataset>/<dataset>.zarr/recon-1/labels/groundtruth/cropN/`.
Each crop has one `all` array holding the combined class-code map, plus
per-class binary or instance arrays.

This recipe collects the `all` array at pyramid level `s0` for **20 complete
crops** at **4 nm isotropic** voxels, taken from five FIB-SEM volumes. Each
sample is one crop, written as a raw **uint8** 3D volume in C order
(z, y, x).

| volume | crops | shape (z,y,x) |
|---|---|---|
| jrc_mus-kidney | crop140, 141, 147, 148, 158, 161, 162, 164 | 200³ (crop141: 300³) |
| jrc_mus-liver-zon-1 | crop266, 267, 277 | 400³ |
| jrc_mus-liver-zon-2 | crop333, 341, 342 | 400³ |
| jrc_sum159-4 | crop189, 209, 219 | 400³ |
| jrc_ut21-1413-003 | crop195, 197, 214 | 400³ |

This gives 851,000,000 primary bytes (one value per voxel), over about 32 MB of
zstd chunks.

## Code semantics (checked, not assumed)

The voxel value `k` is the **global CellMap class id** `k`, which is position
`k` (1-based) in the canonical 66-name `class_names` list. Code 0 means
unlabeled. Only atomic (leaf) classes can occur as codes:

1 ecs, 2 pm, 3 mito_mem, 4 mito_lum, 5 mito_ribo, 6 golgi_mem, 7 golgi_lum,
8 ves_mem, 9 ves_lum, 10 endo_mem, 11 endo_lum, 12 lyso_mem, 13 lyso_lum,
14 ld_mem, 15 ld_lum, 16 er_mem, 17 er_lum, 18 eres_mem, 19 eres_lum,
20 ne_mem, 21 ne_lum, 22 np_out, 23 np_in, 24 hchrom, 25 nhchrom, 26 echrom,
27 nechrom, 28 nucpl, 29 nucleo, 30 mt_out, 31 cent, 32 cent_dapp,
33 cent_sdapp, 34 ribo, 35 cyto, 36 mt_in, and also 38 vim, 39 glyco, 45 rbc,
47 perox_mem, 48 perox_lum, 56 isg_mem, 57 isg_lum, 58 isg_ins, 61 actin,
62 tbar, 63 bm.

The other 19 names are unions and never appear as codes. They are 37 nuc,
40 golgi, 41 ves, 42 endo, 43 lyso, 44 ld, 46 eres, 49 perox, 50 mito, 51 er,
52 ne, 53 np, 54 chrom, 55 mt, 59 isg, 60 cell, 64 er_mem_all, 65 ne_mem_all
and 66 cent_all. In the emitted crops the realized codes are a subset of
0–36 plus 47 and 48. Peroxisome membrane and lumen appear in 3 kidney crops
and 3 liver-zon-1 crops. The first build used a 36-code table, and code 47/48
in crop140 made it fail loudly. Code 47's count (19,506) equals `perox_mem`
`complement_counts.present`, and the table was extended to the full canonical
list.

Each crop's `cropN/.zattrs` `class_names` list records **which classes were
annotated** in that crop. It does **not** renumber the codes. Every emitted
crop's list is an order-preserving subsequence of the canonical 66-name list,
and this is checked. In the probe of jrc_sum159-4 crop186, the list omits
`ribo`, so `cyto` sits at list position 34. Yet the 45,803,609 cyto voxels
carry code 35, and every other code count matches the
`complement_counts.present` of the class with the global id. The build and
verify scripts repeat this check by class name for every emitted crop:

- the count of code `k` must equal the voxel count of atomic class `k` from
  its `complement_counts`. That is `present` for semantic classes, and
  voxels − `absent` − `unknown` for the instance-typed `vim`;
- a code of a composite class, or of a class not annotated in that crop, is
  fatal;
- the count of code 0 must equal the voxel count minus the sum of the
  annotated atomic voxel counts.

No code is remapped.

Annotation scope differs slightly between volumes. The jrc_sum159-4 and
jrc_ut21-1413-003 crops did not annotate `ribo` (code 34 never appears there;
ribosomes fall under cyto), nor `actin`, and some of them did not annotate
`vim`, `glyco`, `rbc` or `bm`. The kidney and liver crops annotate all 36 core
atomic classes.

## Selection (pinned in `scripts/crops.tsv`)

The selection was made from bucket metadata only:

1. ListObjectsV2 over the 106 dataset prefixes gives 355 groundtruth crop
   prefixes. 275 of them have `all/s0/.zarray`: 274 are `|u1` and 1 is `<u2`,
   which is excluded. The other 80 have no `all/s0` and are excluded.
2. Keep only crops whose `all` multiscale `s0` scale is exactly `[4, 4, 4]` nm
   (the other crops are at 2 nm, 1.6-2.6 × 2 × 2 nm anisotropic, or 8-64 nm)
   and that have at most 64 M voxels. This leaves 84 crops from 5 volumes.
3. The crop must annotate each of the 36 core atomic classes (only `ribo` may
   be missing).
   From the per-class `complement_counts`, it must also have unlabeled
   ≤ 5%, modal code < 80% and ≥ 5 distinct codes. This leaves 74 eligible
   crops: kidney 12, liver-zon-1 22, liver-zon-2 8, sum159-4 17, ut21 15.
4. Within each volume, take the crops with the highest zeroth-order class
   entropy: at most 8 from jrc_mus-kidney, whose crops are 8-27 M voxels, and
   at most 3 from each other volume, whose crops are 64 M voxels. Bytes are
   therefore spread across volumes: kidney 83 MB, and 192 MB for each of the
   others.

All 74 eligible crops would be about 4.4 GB, so the cap keeps the output well
under 1 GB.

## Source and license

- Bucket: `https://janelia-cosem-datasets.s3.amazonaws.com/`, anonymous
  access.
- License: **CC BY 4.0**. The AWS Open Data Registry entry
  <https://registry.opendata.aws/janelia-cosem/> (source YAML
  `awslabs/open-data-registry/datasets/janelia-cosem.yaml`) says
  `License: CC-BY-4.0` for "Raw FIB-SEM datasets and derived data"
  (`arn:aws:s3:::janelia-cosem-datasets`), managed by Janelia Research Campus.
- Cite: the registry entry; Heinrich et al., *Nature* 599:141 (2021); Xu et
  al., *eLife* 2017;6:e25916.

## Scripts

- `download.sh` does the network work in three steps:
  - Per crop, fetch the ListObjectsV2 XML of `all/s0/`, `cropN/.zattrs`,
    `all/.zattrs` and `all/s0/.zarray`.
  - `scripts/download_helper.py check-meta` checks the listing against the
    pin (object count, byte total, SHA-256 of the sorted `key\tsize\tetag`
    lines, keys inside the grid, single-part ETags). It also checks the array
    metadata: `|u1`, zstd, 64³ chunks, fill 0, `/` separator, pinned shape,
    4 nm isotropic `s0`. It also checks that `class_names` is an ordered
    subsequence of the canonical list and covers the required core atomic
    classes.
  - Fetch the `s0/.zattrs` files of every annotated atomic class (up to 47
    per crop) and the chunk objects through a
    parallel curl config. This runs for up to 4 rounds; each round re-plans
    only the missing or invalid files.
  - Finally, `validate` checks every chunk's size and MD5 (= ETag) and that it
    decodes to exactly 64³ bytes.
- `build.sh` does the decoding:
  - It runs a synthetic self-test: garbage edge padding, an absent chunk, a
    short chunk, an out-of-range code.
  - It re-validates the download.
  - It decodes each crop with `scripts/cellmap_labels.py`: each chunk goes to
    its position and the padding is trimmed. Absent chunk files would become
    the fill value 0.
  - It cross-checks the counts and applies the quality rules again.
  - It writes `samples/<id>/cellmap_organelle_class_4nm_u8/<dataset>__<crop>.u8`,
    the index, and `filtered/<id>/ingest_stats.json` (per-crop histograms).
- `verify.sh` runs `scripts/verify_cellmap_labels.py`, which does not import
  the build module:
  - It re-decodes every chunk and compares its in-bounds region byte for byte
    with the sample.
  - It recounts the codes chunk by chunk and repeats the `complement_counts`
    and quality checks.
  - It checks the sha256 values, index fields, sample set, duplicates and
    manifest totals.

Requires Python ≥ 3.14 for the stdlib `compression.zstd` module. No numpy.

## Character of the material

These are piecewise-constant nested 3D label fields. A typical crop is mostly
cyto and/or ecs, with organelles inside: mitochondria (membrane shell, lumen,
sometimes ribosomes), ER membrane and lumen, the vesicle / endosome / lysosome
families, nuclear envelope, chromatin classes, and so on. Expect very high
compressibility. That is the nature of a dense label regime, not a defect. The
per-crop modal-code share (≤ 80%) and the unlabeled share (≤ 5%) are enforced.
