# AOMIC-PIOP1 (OpenNeuro ds002785) FreeSurfer aparc.a2009s+aseg label volumes, UInt16

The recipe collects FreeSurfer `mri/aparc.a2009s+aseg.mgz` volumes from the
derivatives that the AOMIC authors published with AOMIC-PIOP1 (Snoek et al.
2021, OpenNeuro ds002785): one whole label volume per subject, for 24 evenly
spaced subjects out of 216.

`aparc.a2009s+aseg.mgz` is FreeSurfer's whole-brain parcellation volume. It
uses the Destrieux 2009 atlas, which splits each hemisphere's cortex into 74
gyral and sulcal parcels. recon-all conforms the T1w image to a 256x256x256
grid of 1 mm voxels (LIA orientation). `mri_aparc2aseg --a2009s` then labels
each voxel of the cortical ribbon with the Destrieux parcel of the nearest
surface vertex:

- left hemisphere: `ctx_lh_*`, codes 11101-11175
- right hemisphere: `ctx_rh_*`, codes 12101-12175
- cortex voxels that have no surface label: 1000/2000 (`ctx-?h-unknown`)

All other voxels keep their `aseg` subcortical structure code (< 256), and 0
means unlabeled. The result is a sparse code set in two clusters, with about
190 distinct codes per volume (sub-0001 has 193). About 2.6% of voxels have
codes above 255, so the uint16 high byte is genuinely used. The codes are
the published FreeSurferColorLUT values. The recipe does not remap them.

## Source and license

- Bucket: `https://s3.amazonaws.com/openneuro.org/ds002785/derivatives/freesurfer/`.
  It is public, needs no credentials, and is read over anonymous HTTPS. The
  `+` in the S3 key is sent as `%2B`.
- `ds002785/dataset_description.json` contains `"Name": "AOMIC-PIOP1"`,
  `"License": "CC0"` and DatasetDOI `10.18112/openneuro.ds002785.v2.0.0`.
  `derivatives/freesurfer/` is part of that dataset snapshot and has no
  license file of its own. The accepted
  `openneuro_ds002785_aomic_freesurfer_white_faces_i32` recipe relies on the
  same evidence. `download.sh` stops unless the description still says CC0.
- Every selected subject has the same FreeSurfer build stamp:
  `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`.
- Citation: Snoek et al. (2021), Scientific Data 8, 85. Atlas: Destrieux
  et al. (2010), NeuroImage 53:1-15. Segmentation: Fischl et al. (2002),
  Neuron 33:341-355.

## Selection (homogeneity)

`discover.sh` rebuilds `selection.tsv` from S3 listings and 4 KiB gzip range
reads of the MGH headers. It downloads no volumes. The delimiter listing
returns 216 `sub-NNNN` prefixes, plus `fsaverage` and `fsaverage5`, which are
skipped. A subject is eligible when all of these hold:

- `aparc.a2009s+aseg.mgz` exists and has an MD5 ETag;
- `recon-all.done` is present and `recon-all.error` is absent;
- the build stamp is exactly v6.0.1-f53a55a;
- the header reads MGH v1, 256^3, 1 frame, type 1 (MRI_INT), goodRAS 1 and
  1.0 mm voxels.

An ineligible subject would be logged and skipped. No other file
(aparc+aseg, DKT) is ever substituted.

On 2026-12-20 all 216 subjects were eligible. The recipe takes 24 evenly
spaced slots, `eligible[floor(i*216/24)]`. That is every 9th subject
(sub-0001, sub-0010, ..., sub-0208), which gives 805,306,368 output bytes
and leaves about 20% headroom under the 1 GB cap. The full set of 216 would
be 7.2 GB. The download is only 10.6 MB, because the label volumes compress
about 76x.

AOMIC-PIOP1 is a single-site dataset: one Philips 3T scanner, one T1w
protocol, and one FreeSurfer build run by the dataset authors. Every sample
has the same grid, the same label vocabulary and the same semantics.

Only `aparc.a2009s+aseg.mgz` is emitted. These volumes are excluded:

- `aparc+aseg` (Desikan-Killiany) and `aparc.DKTatlas+aseg` are alternative
  parcellations of the same voxels. They would be sibling clones of this
  regime.
- `wmparc` is a white-matter parcellation.
- `aseg` and its intermediates are subcortical only. The PIOP2 aseg is
  already collected at 8 bits as
  `openneuro_ds002790_aomic_piop2_freesurfer_aseg_labels_u8`.
- The masks and all intensity volumes are excluded too.

## Conversion

1. Gunzip the file and parse the big-endian 284-byte MGH header.
2. Require version 1, 256^3, 1 frame, type 1 (MRI_INT), goodRAS 1 and
   1.0 mm voxels.
3. Read 256^3 big-endian int32 voxels. The roughly 15 KB trailing tag block
   (processing paths, command history) is ignored. In sub-0001 that block
   names the original processing directory `sub-0195`, which suggests the
   authors renumbered subjects during anonymization. The voxel data are
   used as published.
4. Assert that every value lies in 0..65535 and belongs to the vocabulary:
   aseg codes, plus {1000, 2000}, plus 11100-11175, plus 12100-12175.
5. Write each value as one little-endian `uint16`, in stored order: x
   fastest, then y, then z. The output has one 33,554,432-byte file per
   subject.

**Lossless narrowing.** FreeSurfer writes this volume in an int32 container,
but the largest code is 12175. The two upper bytes of every int32 are
therefore always zero, and uint16 is the narrowest native width that holds
the codes. Build checks the range with a range-checked `array('H')`
conversion. Verify independently proves that the two high byte planes are
all zero.

## Policy and checks

Build and verify share the same policy, and each of these conditions is
fatal:

- a value outside the vocabulary;
- a missing core subcortical structure (2/4/10/16/17/41/43/49/53/251/255);
- fewer than 70 Destrieux parcels in either hemisphere (74 expected);
- fewer than 160 distinct labels;
- fewer than 0.5% of voxels above 255;
- a zero fraction of 0.97 or more.

A zero fraction of 0.80 or more is reported as a fill warning, and every
volume triggers it: about 93-94% of the conformed cube is unlabeled
background. The volumes are kept uncropped because the whole volume is the
natural record.

The build uses `gzip.decompress`, an `array('i')` byteswap, `array('H')`
narrowing and a `Counter`. The verify step decodes independently, with
streaming zlib, `int.from_bytes` header parsing and byte-plane reassembly.
The two outputs must match byte for byte. Verify also recomputes every index
statistic from the stored uint16 values, including min, max, distinct
labels, parcel counts and fill. It rejects duplicate volumes and requires
exactly 24 samples and 805,306,368 bytes.
`python3 -I scripts/mgz_a2009s.py selftest --workdir /tmp/...` runs both
decoders on synthetic MGZ files. They must accept the valid file and reject
out-of-range values (-1, 65536, 70000), wrong types or spacing,
out-of-vocabulary codes (1, 1001, 3000, 11176) and truncated files.

## Novelty

This is the first Destrieux (aparc.a2009s) parcellation volume in the
corpus, and the first FreeSurfer label volume at 16 bits. The nearest local
families are:

- `openneuro_ds002790_aomic_piop2_freesurfer_aseg_labels_u8`: a different
  file and dataset, codes < 256 only, 8-bit;
- `openneuro_ds002785_aomic_freesurfer_white_faces_i32`: the same OpenNeuro
  dataset, but a different file and quantity (mesh topology);
- the 16-bit segmentation families `bia_sbiad962_*` (cell-instance IDs) and
  `zenodo_vacv_core_segmentation_mrc_u16` (cryo-ET classes).

The novelty kind is new content in a known modality (segmentation label
maps).

## Scripts

- `discover.sh`: optional metadata-only preflight that reproduces
  `selection.tsv`.
- `download.sh`: checks the license, fetches the pinned objects with
  `curl -C -`, checks size and MD5, then validates every volume semantically.
- `build.sh`: writes the samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-decode and full output check.
