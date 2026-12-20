# AOMIC-PIOP2 (OpenNeuro ds002790) FreeSurfer aseg label volumes, UInt8

The recipe collects FreeSurfer `mri/aseg.mgz` volumes from the derivatives
that the AOMIC authors published with AOMIC-PIOP2 (Snoek et al. 2021,
OpenNeuro ds002790): one whole label volume per subject for 46 subjects.

`aseg.mgz` is FreeSurfer's automatic whole-brain anatomical segmentation.
recon-all conforms the T1w image to a 256x256x256 grid of 1 mm voxels (LIA
orientation). It labels every voxel with a FreeSurferColorLUT structure code:
atlas-based `mri_ca_label`, then surface-based relabelling of cortex and
white matter, with corpus callosum segments 251-255. Each volume contains 43 to 45
distinct codes, including 0 for unlabeled voxels. Across the 46 volumes there
are 45 codes in total; 72 (5th ventricle) appears in only some volumes. The
structures are: cerebral white matter and
cortex, ventricles, cerebellum, thalamus, caudate, putamen, pallidum,
brainstem, hippocampus, amygdala, accumbens, ventral DC, vessel, choroid
plexus, WM hypointensities, optic chiasm and corpus callosum. The codes are
the published FreeSurfer values. The recipe does not remap them.

## Source and license

- Bucket: `https://s3.amazonaws.com/openneuro.org/ds002790/derivatives/freesurfer/`.
  It is public, needs no credentials, and is read over anonymous HTTPS.
- `ds002790/dataset_description.json` contains `"Name": "AOMIC-PIOP2"`,
  `"License": "CC0"` and DatasetDOI `10.18112/openneuro.ds002790.v2.0.0`.
  `derivatives/freesurfer/` is part of that dataset snapshot and has no
  license file of its own. `download.sh` stops unless the description still
  says CC0.
- Every selected subject has the same FreeSurfer build stamp:
  `freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a`.
- Citation: Snoek et al. (2021), Scientific Data 8, 85. Segmentation method:
  Fischl et al. (2002), Neuron 33:341-355.

## Selection (homogeneity)

`discover.sh` rebuilds `selection.tsv` from S3 listings and 4 KiB gzip range
reads of the MGH headers. It downloads no volumes. The delimiter listing
returns 226 `sub-NNNN` prefixes (sub-0001..sub-0226), plus `fsaverage` and
`fsaverage5`, which are skipped. A subject is eligible when all of these
hold:

- `aseg.mgz` has an MD5 ETag;
- `recon-all.done` is present and `recon-all.error` is absent;
- the build stamp is exactly v6.0.1-f53a55a;
- the header reads MGH v1, 256^3, 1 frame, type 1 (MRI_INT), goodRAS 1 and
  1.0 mm voxels.

On 2026-12-19 all 226 subjects were eligible. The recipe takes every 5th one
in sorted order (sub-0001, sub-0006, ..., sub-0226), which gives 46 subjects
and 771,751,936 output bytes. That is under the 1 GB cap, and the full set
of 226 would be 3.8 GB. The download is only 15.7 MB because the label
volumes compress about 49x.

AOMIC-PIOP2 is a single-site dataset: one Philips 3T scanner, one T1w
protocol, and one FreeSurfer build run by the dataset authors. Every sample
has the same grid, the same label vocabulary and the same semantics.

Only `aseg.mgz` is emitted. These sibling volumes are excluded:

- `aparc+aseg`, `aparc.a2009s+aseg`, `aparc.DKTatlas+aseg` and `wmparc` use
  cortical parcellation codes above 255, which is a different vocabulary and
  a different width.
- `aseg.auto`, `aseg.presurf` and `aseg.auto_noCCseg` are intermediate
  near-copies of aseg, so they would be sibling clones.
- `ribbon`, `filled` and `wm` are masks with 3-5 labels.
- All intensity volumes are excluded too.

## Conversion

1. Gunzip the file and parse the big-endian 284-byte MGH header.
2. Require version 1, 256^3, 1 frame, type 1 (MRI_INT), goodRAS 1 and
   1.0 mm voxels.
3. Read 256^3 big-endian int32 voxels. The roughly 15 KB trailing tag block
   (processing paths, command history) is ignored.
4. Assert that every value lies in 0..255 and belongs to the FreeSurfer aseg
   vocabulary: 0, 2, 3, 41, 42, plus the ASegStatsLUT structure codes.
5. Write each value as one `uint8`, in stored order: x fastest, then y,
   then z. The output has one 16,777,216-byte file per subject.

**Lossless narrowing.** FreeSurfer 6 writes this aseg in an int32 container,
but aseg codes never exceed 255. Both decoders reject anything outside
0..255:

- `build` (decoder A) uses a range-checked `array('B', ints)`.
- `verify` (decoder B) proves that the three high byte planes of the int32
  block are all zero.

The uint8 stream therefore holds exactly the native label codes. Keeping the
int32 container would give a hollow 32-bit family of small codes. The SAROS
recipe set the precedent for this narrowing: it narrows uint16 label
containers to uint8.

## Fill (expected zlsim warning)

About 92-93.5% of every conformed cube is 0 (unlabeled: the head outside the
brain, plus the background). One value at 80% or more triggers a fill
warning, and every volume will raise it. The whole label volume is the
natural record, so the recipe does not crop, mask or tile it. Fill at 0.97
or above is fatal as degenerate.

## Privacy

The samples hold label codes only, and only inside the brain. No
intensities, face, scalp or skull are emitted. The recipe never downloads
participant tables, demographics, behavioural files or raw images. Like the
other OpenNeuro human MRI recipes, the manifest sets
`contains_sensitive_data = true`.

## Scripts

- `discover.sh`: metadata-only re-derivation of `selection.tsv`.
- `download.sh`: CC0 check, then pinned key/size/MD5 downloads with resumable
  `curl -C -` into `.part` files. It ends with `mgz_aseg.py check-downloads`:
  header, type, geometry, label range and vocabulary, core structures and
  exact build stamp.
- `build.sh`: decoder A. Writes the samples,
  `index/<id>/samples.jsonl` (with per-volume labels, zero fraction and
  sha256) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: decoder B. Checks byte-for-byte equality, recomputed index
  statistics, duplicates, exact scope (46 samples, 771,751,936 bytes), the
  floors and the cap.
- `python3 scripts/mgz_aseg.py selftest --workdir /tmp/...` round-trips both
  decoders on a synthetic MRI_INT MGZ. It checks that the decoders reject
  values 256, -1 and 1000, wrong MGH types, wrong spacing, truncated gzip
  streams and out-of-vocabulary codes.
