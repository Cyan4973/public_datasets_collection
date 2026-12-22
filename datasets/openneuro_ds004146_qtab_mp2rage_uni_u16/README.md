# QTAB (OpenNeuro ds004146) MP2RAGE UNI volumes, native 12-bit codes as uint16

Session-1 MP2RAGE **UNI** ("uniform", bias-free T1-weighted ratio) whole-head
volumes from the Queensland Twin Adolescent Brain study, one complete
192x300x320 (0.8 mm isotropic) volume per subject, 20 evenly spaced subjects
of the 411 eligible, emitted as little-endian `uint16`.

- Source: OpenNeuro ds004146 v1.0.4, public anonymous S3
  `https://s3.amazonaws.com/openneuro.org/ds004146/`
- License: CC0 (`dataset_description.json` `"License": "CC0"`, checked by
  `download.sh`). Cite Strike et al. (2023), Scientific Data 10, 195.
- Scanner: Siemens MAGNETOM Prisma fit 3T (serial 167001, syngo MR E11),
  MP2RAGE WIP 900 C/D (VE11C), TR 4 s, TE 2.99 ms; converted by dcm2niix
  v1.0.20190410.

## What the numbers are

The Siemens online reconstruction combines the two inversion-time images into
`Re(S1* S2) / (|S1|^2 + |S2|^2)` and maps it to 12-bit DICOM codes 0..4095.
Tissue is smooth T1-weighted contrast; air is the ratio of noise over noise
and looks uniformly random over the full 12-bit range; the defaced region is
exactly 0. dcm2niix stored the codes in a NIfTI-1 float32 container
(datatype 16, slope 1, intercept 0). The recipe proves that every voxel of
every volume is an exact integer in 0..4095 and fails otherwise, so the
uint16 output is lossless (unlike the superseded
`openneuro_ds000030_t1w_mri_i16`, whose float32 source was not
integer-valued).

Probe of the full sub-0001 volume (authoring, 2026-12-22): all 18,432,000
voxels exact integers, 4096 distinct codes, 31.8% zeros, 0.21% at 4095,
non-zero entropy 11.77 bits, whole-volume zlib-6 ratio 1.73 (edge slices
about 1.97, central slices about 1.31-1.5).

## Selection

`discover.sh` (metadata only: S3 listings, 4 KiB header range reads,
sidecars) reproduces `selection.tsv`. Eligible subjects have a ses-01
`UNIT1.nii.gz` with single-part MD5 ETag plus its sidecar, the pinned
scanner/sequence sidecar fields, and the pinned NIfTI header (dims
192x300x320, float32, 0.8 mm, vox_offset 352, slope 0/1, intercept 0).
411 of 417 subjects qualify (sub-0109/0113/0200/0373/0419 have another x
matrix size; sub-0127 lacks ImageComments). Slots
`eligible[floor(i*411/20)]` for i = 0..19 are taken:
sub-0001, 0021, 0042, 0062, 0083, 0103, 0126, 0148, 0170, 0190, 0212, 0233,
0254, 0276, 0297, 0318, 0338, 0359, 0380, 0401. Co-twins may be included;
they are different people scanned with the same protocol.

Not collected: ses-02, inv-1/inv-2 magnitude images (ordinary Rician
background), `derivatives/UNIT1_denoised`, and all other modalities.

## Scripts

- `download.sh`: CC0 check, 40 pinned objects (about 538 MB) checked
  against size and MD5, resumable curl with stall limits, then
  `scripts/qtab_uni.py check-downloads` decodes every volume.
- `build.sh`: gzip + struct header + `array('f')` -> int -> `array('H')`
  with a float32 round-trip byte-equality check; writes
  `samples/<id>/qtab_ses01_mp2rage_uni_u16/sub-XXXX_ses-01_UNIT1.u16`
  (36,864,000 bytes each, x fastest, then y, then z), `samples.jsonl` and
  `filtered/<id>/ingest_stats.json` (per-volume zlib-6 ratio, zero fraction,
  entropy, protocol patch level).
- `verify.sh`: streaming zlib decode, `int.from_bytes` header parse, the set
  of float32 bit patterns must lie within the 4096 exact-integer patterns,
  the emitted uint16 widened back to float32 must equal the source block
  byte for byte; index statistics, fill policy, duplicates, floors and the
  realized 20 samples / 737,280,000 bytes are re-checked.

## Caveats

- Two WIP patch levels (900C, 900D) of the same MP2RAGE sequence appear,
  with identical recorded parameters; both are kept. InstitutionName
  alternates between "Centre_for_Advanced_Imaging" and "St_Lucia_Campus"
  for the same scanner serial.
- Human-subject MRI, defaced by the providers; flagged sensitive per the
  repository's OpenNeuro precedent. No phenotype or demographic file is
  accessed.
