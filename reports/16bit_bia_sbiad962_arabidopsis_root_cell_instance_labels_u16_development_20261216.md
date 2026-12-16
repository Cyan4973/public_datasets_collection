# BioImage Archive S-BIAD962 Arabidopsis root cell instance labels uint16 development

## Outcome

Accepted `bia_sbiad962_arabidopsis_root_cell_instance_labels_u16`. The recipe takes 9 complete, proofread 3D cell instance-segmentation label volumes of *Arabidopsis thaliana* root tips from the CC0 BioImage Archive annotation deposition S-BIAD962. That deposition is the companion to the FLC-Venus confocal study S-BIAD425 (John Innes Centre; eLife 2023, "Integrating analog and digital modes of gene expression at Arabidopsis FLC").

This is the first dense, multi-thousand-ID instance label map at 16 bits. The only other local 16-bit segmentation family, `zenodo_vacv_core_segmentation_mrc_u16`, is a binary 0/255 mask. Dense instance-ID label maps have been accepted at 64 bits (`janelia_hemibrain_v12_connectome_segmentation_1um_u64`, `bossdb_microns_minnie65_static_segmentation_2um_u64`) and at 32 bits (COCO panoptic), so the novelty is new content in a known modality. Strict v2 measured STRONG: the nearest family is `tr_train:sentinel2_l2a_reflectance_u16` at fdist 0.506, and gap_pct is -0.04.

## Source and rights

- Study: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD962 (released 2024-01-03; TIFFs last modified 2023-12-07)
- Files: `https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/962/S-BIAD962/Files/S-BIAD425/segmentations/<replicate>/corrected_segmentations/<root>.tif`
- Deposition: 37 TIFFs, 3,330,861,538 bytes. That exceeds the 1 GB cap, so 9 files are selected.
- License: CC0. The study JSON section attributes have `License = CC0`, `Title = Segmentation masks for arabidopsis root cells from the study S-BIAD425` and `Annotation coverage = Full root sections were annotated`. The license is attached to the annotation deposition itself, so it covers the exact files used.
- Annotation method: 3D morphological watershed followed by human curation with segcorrect (https://github.com/jfozard/segcorrect).
- Access: anonymous HTTPS. download.sh retries and resumes because ftp.ebi.ac.uk intermittently returns 503. The per-file size, ETag, slice count, strip offset and SHA-256 are pinned in `scripts/selection.tsv`.

## Shape and conversion

Each natural record is one whole-root ImageJ Z-stack: a classic little-endian, uncompressed TIFF, 1024 x 512 x Z, one 1,048,576-byte strip per slice, strips contiguous.

- **Layout checks:** the recipe walks every IFD and checks width/height, 16 bits per sample, compression 1, one strip, contiguity, ImageJ `images=N` equal to the IFD count, and the pinned file size.
- **Conversion:** it copies `[StripOffsets[0], +N x 1 MiB)` unchanged into one `.u16` sample of shape [Z, 512, 1024]. There is no relabelling, cropping or masking.
- **Header variants:** rep1 files have a 400-byte header plus NewSubfileType=0 and SampleFormat=1 tags; rep2 files have a 368-byte header. The pixel semantics are identical.
- **Selection rule:** picks are allocated 6:3 between Venus_rep1 (25 files) and Venus_rep2 (12 files). Within each (replicate, genotype) group the lowest root numbers with complete annotation are taken.
- **Excluded file:** Venus_rep1 `Ler_FLCVenus_root2.tif`, whose annotation ends at z = 55 (z = 56..77 are all zero). Ler root 3 replaces it.
- **Policy, enforced by build and verify:** 0 is the native label and is kept. A volume fails on any all-zero Z slice, more than 80% zero voxels, fewer than 50 distinct labels, or duplicate content.

## Accepted output

| sample | slices | max label | distinct values | zero share | median region (voxels) |
|---|---|---|---|---|---|
| Venus_rep1 Ler root1 | 55 | 2026 | 1629 | 0.671 | 2,170 |
| Venus_rep1 Ler root3 | 72 | 2027 | 1639 | 0.687 | 3,332 |
| Venus_rep1 fca1 root1 | 68 | 2024 | 1714 | 0.694 | 2,154 |
| Venus_rep1 fca1 root2 | 87 | 2076 | 1653 | 0.660 | 2,482 |
| Venus_rep1 fca3 root1 | 110 | 2040 | 1567 | 0.311 | 5,556 |
| Venus_rep1 fca3 root2 | 88 | 2012 | 1433 | 0.395 | 3,844 |
| Venus_rep2 Ler root1 | 87 | 2003 | 1550 | 0.647 | 2,658 |
| Venus_rep2 fca1 root1 | 94 | 2050 | 1474 | 0.568 | 3,533 |
| Venus_rep2 fca3 root1 | 97 | 2001 | 1396 | 0.532 | 2,518 |

- Primary series: `arabidopsis_root_cell_instance_label_u16` (one series, native uint16 LE)
- Samples: 9; slices: 758
- Primary values: 397,410,304
- Primary bytes: 794,820,608
- Sample sizes: 57,671,680 to 115,343,360 bytes; median 45,613,056 values
- Download: 794,959,822 bytes of TIFF plus about 25 KB of metadata

Source quirks are kept as deposited:
- Labels are nominal IDs, and cells are separated by 0-valued wall voxels.
- The rep1 fca3 root1 volume holds 7 large low-ID regions (0.58–2.0 M voxels). Six of them touch image row 0 or 511, so they are probably exterior that curation never set to 0. This explains why that volume's zero share (0.31) is lower than the others'.
- Rep1 fca3 root2, rep2 fca3 root1 and rep2 fca1 root1 hold further large regions of 0.54–5.26 M voxels.

## Judge checks

- **Gate:** `gate.py` passed. Its warning "1/9 scanned samples are constant" is explained: in rep1 Ler root3, both of the gate's ~111k-value windows (file start and middle offset) contain 0 nonzero values. The whole volume has 1,638 distinct values.
- **verify.sh:** I re-ran it; it reported OK in 15 s, with totals matching the manifest.
- **SHA-256 pin:** I computed root3's SHA-256 myself; it matches the value pinned in selection.tsv after the last download run.
- **Own TIFF parse:** I read IFD0 of three files with `struct` (rep1 Ler root3, rep2 fca3 root1, rep1 fca3 root1) and confirmed the tags. The first strip is byte-identical to the first slice of each sample.
- **Byte statistics, all 9 volumes, stdlib `array`/`Counter`:**
  - Every slice is nonzero (minimum per-slice nonzero fraction 0.099).
  - 0 of 747 adjacent slice pairs are identical, and 1–12% of voxels change between neighbours, so the volumes are genuinely 3D, not z-upsampled.
  - IDs persist across z: about 99.8–100% of voxels that are nonzero in two adjacent slices keep the same ID.
  - Almost all transitions within a row are label-to-0; there are 0–18 direct label-label contacts per mid slice.
  - zlib ratio on mid slices is 23.5–35.2x.
- **Fill warning:** strict_v2's `mode_share` of 0.9981 is the maximum over centered windows of about 262k values. Whole-volume zero share is 0.31–0.69, and 0 is the native background and wall label, so the warning is justified rather than a defect.
- **Rights:** I read the local study JSON myself: `License = CC0` at study level, on the annotation deposition. No credentials appear in any script, and the data contain no personal information.
- **Novelty:** `novelty.py` found no prior S-BIAD962 or S-BIAD425 material locally, in the registry or ledger, or downstream. The breadth-key check shows that the only 16-bit segmentation family is binary. Strict v2 found no redundant series, no sibling clones and no interleave warnings.
- **Volume:** 9 of 37 roots is the cap-bound maximum, because whole volumes are 58–115 MB and tiling is out of scope. The selection is stratified across both replicates and all three genotypes.
