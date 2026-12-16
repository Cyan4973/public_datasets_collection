# BioImage Archive S-BIAD962: proofread 3D cell instance labels of Arabidopsis root tips (uint16)

Dense 3D cell instance-segmentation label volumes of whole *Arabidopsis
thaliana* root tips. They are the curated companion annotation deposition
(S-BIAD962) to the FLC-Venus confocal imaging study S-BIAD425 (John Innes
Centre, Ler / fca1 / fca3 lines, two experimental replicates). Each voxel holds
a native uint16 label: 0 is background, and each positive ID (up to ~2,100,
about 1.4–1.7k distinct per root) identifies one segmented region, in most
cases a single cell. The labels come from a 3D morphological watershed followed by manual
correction with [segcorrect](https://github.com/jfozard/segcorrect).

- Study: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD962
- License: **CC0**. The study JSON (`S-BIAD962.json`, section attributes) has
  `License: CC0`, and `download.sh` re-checks it on every run.
- Natural record: one whole root, i.e. one `corrected_segmentations/*.tif`
  ImageJ Z-stack, emitted whole. The volumes are not tiled.

## Scope

The deposition holds 37 TIFFs (3,330,861,538 bytes), more than the 1 GB cap.
The recipe takes a deterministic stratified subset of 9 roots. Picks are
allocated to the two replicates in proportion to their size (Venus_rep1 has 25
files and Venus_rep2 has 12, so 6 : 3). Within each (replicate, genotype) group
the recipe takes the lowest root numbers **with complete annotation**:

| replicate | genotype | roots | slices |
|---|---|---|---|
| Venus_rep1 | Ler  | 1, 3 | 55, 72 |
| Venus_rep1 | fca1 | 1, 2 | 68, 87 |
| Venus_rep1 | fca3 | 1, 2 | 110, 88 |
| Venus_rep2 | Ler  | 1 | 87 |
| Venus_rep2 | fca1 | 1 | 94 |
| Venus_rep2 | fca3 | 1 | 97 |

One file is explicitly excluded: Venus_rep1 `Ler_FLCVenus_root2.tif`. Its
deposited annotation ends at z = 55 (z = 54 still has 360 labels, z = 55 has 14,
and z = 56..77 are all zero), so 0 in those slices means "not annotated", not
background. Ler root 3 takes its place.

That gives 758 slices of 1024 x 512, which is 397,410,304 values or
794,820,608 primary bytes. The download is 794,959,822 bytes of TIFF plus about
25 KB of metadata. `discover.sh` documents the rule, re-resolves it from
`annotation_file_list.json` and range probes, and reproduces
`scripts/selection.tsv`.

Both naming patterns come from the same pipeline: `Ler_FLCVenus_rootN` in rep1
and `LerFLCvenus_rootN` in rep2. The rep1 files carry two extra tags,
NewSubfileType=0 and SampleFormat=1 (unsigned), and a 400-byte header instead
of 368 bytes. The pixel layout and label semantics are identical.

## Layout contract (checked on every IFD)

Each file must be a classic little-endian TIFF with ImageWidth 1024,
ImageLength 512, BitsPerSample 16, Compression 1 and SamplesPerPixel 1.
SampleFormat must be absent or 1. Each IFD must hold exactly one 1,048,576-byte
strip, and StripOffsets[i] must equal StripOffsets[0] + i·1 MiB. No IFD or tag
data may sit inside the pixel block. In the ImageJ description, `images=N` and
`slices=N` must both equal the IFD count. The file size must equal the pinned
size from the file list.

## Missing-value and completeness policy

0 is the native background label and is kept; there is no other sentinel. An
all-zero Z slice anywhere in a volume is a fatal build and verify error,
because it signals that the deposited annotation stops partway through the
root, where 0 would mean "not annotated" rather than background. The build
also fails on more than 80 % zero voxels, fewer than 50 distinct labels, or
duplicate volume content.

## Scripts

- `download.sh` fetches the study JSON and checks the accession, title and
  CC0. It then fetches `annotation_file_list.json` and checks that it lists 37
  files totalling 3,330,861,538 bytes, with the pinned sizes. Finally it
  fetches the 9 TIFFs, each resumably (`curl -C -` into `.part`, with
  `--retry 10 --retry-all-errors`, a stall-based speed limit and an outer
  retry loop, because ftp.ebi.ac.uk often returns 503). Each file is
  layout-validated before the rename, and its SHA-256 is written next to it.
  The SHA-256 of every TIFF is pinned in `selection.tsv` (recorded from the
  first driver download, 2026-12-16). Both `download.sh` and `verify.sh`
  enforce it.
- `build.sh` (`scripts/tiff_stack.py build`) re-validates the layout and
  copies `[StripOffsets[0], +N·1 MiB)` unchanged into
  `samples/<id>/arabidopsis_root_cell_instance_label_u16/<replicate>__<name>.u16`.
  It writes `index/<id>/samples.jsonl` with shape, min/max, distinct labels,
  zero fraction, empty slices and SHA-256. The build fails on a zero share
  above 80 %, on fewer than 50 distinct labels, on any all-zero Z slice, or on
  a duplicate volume.
- `verify.sh` (`scripts/verify_samples.py`) walks the IFDs with an
  independent parser and byte-compares each sample with the TIFF strips by
  SHA-256. It recomputes every index statistic, re-applies the same policy
  (including per-slice emptiness, recomputed from the sample), and checks the manifest `sample_count` and `total_size_bytes`.

## Caveats

- Instance IDs are nominal labels: their order has no physical magnitude.
  Curated label maps are treated as primary material, as in the accepted
  segmentation families (vacv u16, bbbc038/msd u8, coco panoptic u32). The
  compression regime is piecewise-constant 3D regions with large jumps at cell
  walls.
- Only 9 of the 37 roots fit under the cap, because each volume is
  58–115 MB.
- Each positive ID labels one segmented region. Most regions are single cells
  (median region size 2,154–5,556 voxels per volume). Four of the 9 volumes
  also hold a few low-ID regions larger than 0.5 M voxels: all three fca3 roots
  (IDs 3–9, 3–6 and 3–4) and rep2 fca1 (ID 8), 14 regions in total of
  0.54–5.26 M voxels. They are elongated along the root axis. Three of them
  (rep1 fca3 root1 ID 5, rep1 fca3 root2 ID 3, rep2 fca3 root1 ID 4) span the
  full 1024-px column range, the others span about 240–940 px. They are kept as
  deposited. The other 5 volumes have no region above 0.5 M voxels.
- Realized per-volume stats (from `build.sh`, re-derived by `verify.sh`): zero
  (background) share 0.311–0.694, max label 2001–2076, distinct non-zero
  labels 1395–1713, no all-zero Z slice in any volume.
- In the file list, some files in rep1 share byte sizes (for example fca1
  root2 and root6). Files with the same slice count have the same size, so this
  is expected. The build also rejects identical pixel content among the
  selected volumes.
