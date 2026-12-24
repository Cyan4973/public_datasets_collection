# AOMIC-ID1000 FreeSurfer 6 Destrieux Surface Annotation Label Words UInt32

This recipe collects the per-vertex label words of the FreeSurfer Destrieux
cortical parcellation (`label/?h.aparc.a2009s.annot`) from the FreeSurfer
derivatives of OpenNeuro dataset `ds003097` (AOMIC-ID1000). There is one
annotation file per hemisphere for 200 participants, which gives 400 samples.

For every vertex of a hemisphere's white-surface mesh, an `.annot` file stores
an int32 **label word**. This is the packed colour
`r + 256*g + 65536*b` of the Destrieux 2009 parcel that FreeSurfer 6.0.1
`recon-all` assigned to the vertex, using its surface atlas classifier on 3T
T1-weighted MRI. The recipe emits that stored word unchanged as little-endian
`uint32`, in source vertex order. It does **not** remap the words to colortable
indices 0..75, which would be a local invention and a hollow 32-bit series,
and it does not narrow them.

## Source and license

- Bucket: `https://s3.amazonaws.com/openneuro.org`, prefix
  `ds003097/derivatives/freesurfer/`. This is anonymous public HTTPS. There are
  928 `sub-NNNN` directories plus the `fsaverage` and `fsaverage5` templates,
  which are skipped.
- License: `ds003097/dataset_description.json` declares `"License": "CC0"`
  (`Name` AOMIC-ID1000, `DatasetDOI` 10.18112/openneuro.ds003097.v1.2.1).
  This is the same file, with the same sha256, that the accepted
  `openneuro_ds003097_aomic_cortical_thickness_f32` recipe pins. The
  FreeSurfer directory carries no separate license. `download.sh` fails
  unless `License == "CC0"` and `Name == "AOMIC-ID1000"`.
- Citation: Snoek et al. (2021), *The Amsterdam Open MRI Collection*,
  Scientific Data 8:85, plus the OpenNeuro DOI. Atlas: Destrieux et al.
  (2010), NeuroImage 53:1-15.
- Safety: this is a deidentified human-subject neuroimaging derivative,
  flagged `contains_sensitive_data = true` following the `ds000030` and
  `ds003097` precedent. Only atlas label words are emitted.

## Selection

`discover.sh` makes metadata requests only: S3 ListObjectsV2, following
continuation tokens. It reproduces `selection.tsv`:

1. List the delimiter prefixes under `derivatives/freesurfer/` and keep the
   928 `sub-NNNN` directories.
2. Sort the IDs and take 200 evenly spaced slots, `floor(i * 928 / 200)`,
   from `sub-0001` to `sub-0924`.
3. A participant is eligible if all of the following hold:
   - both `label/{lh,rh}.aparc.a2009s.annot` exist with single-part MD5
     ETags and a size of the form `4 + 8n + 3200`;
   - `scripts/recon-all.done` exists;
   - `scripts/recon-all.error` is absent;
   - `scripts/build-stamp.txt` equals
     `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`.

   If a slot fails, the script logs the reason and walks forward to the next
   eligible participant. In the pinned run on 2026-12-24, all 200 slot
   participants were eligible and none were skipped.

`selection.tsv` (sha256 `54e5200d...`, checked by `download.sh`) pins 600
objects by key, byte size and MD5:

- 400 annotation files, 456,644,376 bytes;
- 200 build stamps of 58 bytes each.

The full cohort is 928 x 2 files, about 1.05 GB of primary output, which
exceeds the 1 GB cap. A bounded, evenly spaced subset of 200 participants
gives about 228 MB.

This uses the same slot rule as the cortical-thickness recipe, so the
participants and meshes are the same: vertex counts match exactly. The file,
quantity and width differ: a categorical atlas label word here, a float32
thickness in mm there.

## Format and conversion

FreeSurfer `.annot` layout (big-endian int32):

| part | content |
|---|---|
| `vtxct` | number of vertices `n` |
| `2n` int32 | `(vno, label)` pairs; `vno` must equal `0..n-1` in order |
| tail | colortable: tag `1`, version `-2` (new format), max structure `76`, name `Simple_surface_labels2008.txt`, `76` entries of `(id, name, r, g, b, t=0)` |

Every file must be exactly `4 + 8n + 3200` bytes. Its 3,200-byte colortable
tail must match the pinned sha256 `d3082c86...`, which was identical in every
probed file. Each emitted label word must be non-negative and must be one of
the packed codes of the file's own colortable. The label column is written as
little-endian `uint32`, one `.bin` per hemisphere file:

```
samples/<id>/aomic_aparc_a2009s_annot_label_code_u32/sub-NNNN_{lh,rh}_aparc_a2009s_n<n>.bin
```

Sample lengths are 108,686 to 191,104 vertices. In total there are 56,920,347
values and 227,681,388 bytes.

## Value domain (probes: sub-0001 lh, sub-0001 rh, sub-0500 rh)

- 75 distinct codes per file. The colortable has 76 entries, and its
  `Medial_wall` entry (1,644,825) is never used.
- Range 0 to 16,399,385. About 92% of words are greater than 65535, so the
  third byte carries information and the fourth byte is always 0.
- Label 0 (`Unknown`, rgb 0,0,0) covers 5.6-6.1% of vertices, essentially the
  medial wall. It is also the modal code.
- Vertex order follows the mesh tessellation, so codes come in short runs
  (mean run length about 3.8). zlib -9 compresses about 16x and xz about 21x.
  This structured, compressible regime is intended.
- Fatal in download, build and verify: negative or foreign words, vertex
  indices out of order, a malformed or unpinned colortable, or a size
  mismatch. Also rejected: a constant map, fewer than 50 codes, a modal share
  above 25%, or label 0 above 20%.

## Homogeneity

- One cohort (AOMIC-ID1000) and one FreeSurfer build, with every selected
  participant's stamp checked byte for byte.
- One atlas (Destrieux a2009s) with a byte-identical colortable in every file.
- One stored field.
- Left and right hemispheres use the same table and the same generation
  process, so they share one series.
- The sibling atlases (`aparc`, `aparc.DKTatlas`, `BA_exvivo`) are never
  fetched or mixed in.

## Relation to other recipes

- `openneuro_ds003097_aomic_cortical_thickness_f32`: same participants and
  meshes, but a different file (`surf/?h.thickness`) and quantity (continuous
  mm, f32).
- `openneuro_ds002785_aomic_freesurfer_aparc_a2009s_aseg_labels_u16`: a
  volumetric voxel label volume (`mri/aparc.a2009s+aseg.mgz`, LUT codes
  0-12175) from a different AOMIC cohort. It is not surface `.annot`
  packed-RGB words.
- `openneuro_ds002785_aomic_freesurfer_white_faces_i32`: mesh connectivity,
  meaning triangle vertex indices.
- Nearest 32-bit label regimes: `coco_panoptic_val2017_labels_u8` (32-bit
  RGB-packed panoptic ids on 2D rasters with long runs) and the MICrONS
  nucleus segmentation u32.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-24) verdict OK: no
  redundant series, no sibling clones. Own best depth-3 ratio 22.36 (top op
  `zl.delta_int`), production gap +6.59%. The nearest neighbours by feature
  distance are `tr_train:power_global_intensity` (fdist 0.307, d_bf 0.55),
  macrostrat `b_interval_age_f32` (0.340) and
  `tr_train:coco_panoptic_segment_id_u32` (fdist 0.354, but d_bf 2.53: best
  ratio 280 vs 22). The MICrONS nucleus segmentation is not among the 10
  nearest.

## Expected output

- 400 samples, 56,920,347 uint32 values, 227,681,388 bytes.
- Download: 456,657,266 bytes, counting the 400 annots, 200 stamps and the
  1,290-byte dataset description.

## Run

```bash
bash staging/openneuro_ds003097_aomic_freesurfer_aparc_a2009s_annot_label_code_u32/download.sh
bash staging/openneuro_ds003097_aomic_freesurfer_aparc_a2009s_annot_label_code_u32/build.sh
bash staging/openneuro_ds003097_aomic_freesurfer_aparc_a2009s_annot_label_code_u32/verify.sh
```

`python3 scripts/fs_annot.py selftest` runs the synthetic round-trip test and
15 rejection cases for both decoders. `build.sh` and `verify.sh` run it first.
