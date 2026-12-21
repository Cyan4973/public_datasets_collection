# MPI-Leipzig Mind-Brain-Body (OpenNeuro ds000221): Siemens GRE field-map phase-difference, int16

This recipe collects every usable B0 field-map phase-difference volume in the
CC0 OpenNeuro dataset ds000221. These are the BIDS
`sub-*/ses-*/fmap/*_acq-GEfmap_run-*_phasediff.nii.gz` images: 618 runs from
316 subjects, all from one Siemens Verio 3T dual-echo GRE protocol
(TE1 5.19 ms, TE2 7.65 ms) on one 88x88x64 grid with 2.2955x2.2955x2.3 mm voxels.

## Material

- Quantity: the wrapped phase difference between the two echoes, per voxel.
  It is proportional to the local B0 off-resonance. The stored int16 code `c`
  lies in 0..4094. The NIfTI scaling (`scl_slope` 2, `scl_inter` -4096) maps it
  to Siemens phase units `2c - 4096`, which correspond linearly to -pi..+pi.
- Inside the head the field is smooth, with 2-pi wrap discontinuities. Outside
  the head, about 60% of the voxels hold near-uniform random phase noise. This
  noise is genuine scanner output and is not masked.
- Each sample is one complete field-map run: 495,616 int16 values
  (991,232 bytes) in NIfTI order (i fastest). The stored codes are kept
  unchanged and written little-endian. Slope and intercept are recorded in the
  index and not applied.
- Width honesty: the codes use 12 bits of the int16 container. This is the
  scanner's native storage, not a widening.

## Source and license

- Bucket: `https://s3.amazonaws.com/openneuro.org/ds000221/`, anonymous public S3.
  Objects were last modified on 2024-10-18.
- `dataset_description.json` declares `"License": "CC0"` and
  `DatasetDOI 10.18112/openneuro.ds000221.v1.0.0`. `download.sh` re-checks
  both.
- Citation: Babayan et al. 2019, *Scientific Data* 6:180308.

## Selection

`discover.sh` documents how the selection was resolved. It runs a paginated
ListObjectsV2 over `ds000221/sub-` (14,710 keys), which yields 620 phasediff
keys over 317 subjects, all `acq-GEfmap`, totalling 489,577,001 bytes. Two of
them are excluded (`excluded.tsv`):

| run | reason |
| --- | --- |
| sub-010138 ses-02 run-01 | mislabeled magnitude image: sidecar ImageType `M/NORM`, `scl_slope` 1, codes 0..2402 |
| sub-010283 ses-01 run-01 | PhaseEncodingDirection `j`, where every other run has `i-` |

The 618 remaining runs are pinned in `selection.tsv` by key, size, and MD5.
For these objects the MD5 equals the S3 ETag, since none is a multipart upload.
Their sidecars are pinned the same way. Each pinned sidecar must say Siemens,
Verio, 3 T, EchoTime1 0.00519 s, EchoTime2 0.00765 s, PhaseEncodingDirection
`i-`, and ImageType `P`.

Magnitude images and spin-echo EPI field maps are not part of this recipe.

## Scripts

- `download.sh` fetches about 488.7 MB: the license file, 618 volumes and 618
  sidecars. Transfers are resumable (`curl -C -` with speed-limit stall
  detection) and checked against the pinned size and MD5. Then
  `scripts/phasediff.py check-downloads` checks every header and sidecar.
- `build.sh` first runs the parser self-test: little-endian and big-endian
  synthetic volumes must round-trip byte-exact, and a slope-1 volume and a
  truncated volume must be rejected. It then decodes each volume and requires:
  - `sizeof_hdr` 348, which also detects the byte order (big-endian would be
    byte-swapped);
  - magic `n+1`, dim 3x88x88x64, datatype 4 / bitpix 16;
  - `vox_offset` 352, read from the header, and no extension;
  - slope 2 and intercept -4096, with the expected pixdim;
  - exactly 991,232 voxel bytes, codes within 0..4094, and a non-constant
    volume.

  It writes `samples/<id>/gre_fieldmap_phasediff_i16/<sub>_<ses>_acq-GEfmap_run-<run>_phasediff.bin`
  and `index/<id>/samples.jsonl`. Volumes with identical voxel payloads
  (sha256) are emitted once and listed in `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-extracts every source volume with its own parser and compares
  it byte-exact with the emitted sample. It also checks:
  - sha256, stored-dtype min/max and the 0..4094 range;
  - non-degeneracy: at least 1,000 distinct codes, and no single code filling
    more than 50% of the volume;
  - uniqueness of payloads and the duplicate bookkeeping;
  - that every selected run is accounted for;
  - the manifest sample count and byte totals.

## Expected output

617 samples from 315 subjects, totalling 305,795,072 int16 values and
611,590,144 bytes. Of the 618 selected runs, one is a byte-identical voxel
duplicate in the source: `sub-010169 ses-01 run-01` has exactly the same voxel
payload (sha256 `1f71c7b8...`) as `sub-010019 ses-01 run-01`. This is
presumably a curation error upstream. The duplicate is emitted only once and
recorded in `filtered/<id>/ingest_stats.json`.
