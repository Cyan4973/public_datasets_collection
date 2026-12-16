# Narratives (OpenNeuro ds002345) FreeSurfer T1.mgz volumes, UInt8

The recipe collects FreeSurfer `mri/T1.mgz` volumes from the OpenNeuro
fMRIPrep derivatives of the Narratives dataset (Princeton, Nastase et al.
2021): one whole volume per subject for 50 subjects.

`T1.mgz` is FreeSurfer's intensity-normalized T1 volume. recon-all conforms
the raw MPRAGE to a 256x256x256 grid in LIA orientation, applies bias-field
correction, then normalizes intensities so that white matter sits at 110.
FreeSurfer stores it natively as `MRI_UCHAR` (MGH type 0), so the 8-bit
values are the published values, not a local remap. The volume is **not
skull-stripped**: background, scalp, skull, CSF, grey matter, the white
matter plateau at 110, and bright fat and vessels up to 255 are all present.

## Source and license

- Bucket: `https://openneuro-derivatives.s3.amazonaws.com/fmriprep/ds002345-fmriprep/sourcedata/freesurfer/`
  (public, anonymous HTTPS, no special request headers, no credentials).
- Derivative `dataset_description.json`: `"Name": "ds002345-fmriprep"`,
  `GeneratedBy` fMRIPrep 23.2.0, `SourceDatasets` DOI
  `10.18112/openneuro.ds002345.v1.0.1`, `"License": "CC0"`.
- Raw `ds002345/dataset_description.json`: `"Name": "Narratives"`,
  `"License": "CC0"`, DatasetDOI `10.18112/openneuro.ds002345.v1.1.4`.
- Paper (Sci Data 8:250, PMC8479122): "All MRI data and metadata are
  released under the Creative Commons CC0 license".
- FreeSurfer build stamp of every selected subject:
  `freesurfer-linux-ubuntu22_x86_64-7.3.2-20220804-6354275`.

`download.sh` stops unless both descriptions still declare CC0.

## Privacy and defacing

The anatomical images were defaced upstream before any processing. The
Narratives paper states that "Anatomical images were de-faced using the
automated de-facing software pydeface 2.0.0 prior to further processing
(using the run_pydeface.py script in the code/ directory)" and that
"Identifying metadata (e.g. name, birth date, acquisition date and time)
have been omitted, and facial features have been removed from anatomical
images". `code/run_pydeface.py` in `github.com/snastase/narratives` runs
`pydeface --outfile X --force X` on every `*T*w.nii.gz` in each subject's
`anat/`. FreeSurfer `T1.mgz` is derived from these defaced inputs, so it
keeps the scalp and skull but not the face.

The recipe emits voxel intensities only. It does not download
participants.tsv, demographics or behavioral files, and it discards the MGH
trailing tags (which hold processing paths and the command history). The
manifest flags the data as sensitive (`contains_sensitive_data = true`), as
with the other OpenNeuro human MRI recipes.

## Selection (homogeneity)

`discover.sh` reproduces `selection.tsv` from metadata alone: S3 listings, a
4 KiB gzip range read of each T1.mgz header, and the raw BIDS T1w JSON
sidecars. Of the 200 FreeSurfer subjects (sub-001..sub-200), a subject is
eligible when:

- T1.mgz has a single-part MD5 ETag, `recon-all.done` is present and
  `recon-all.error` is absent;
- the build stamp is exactly FreeSurfer 7.3.2;
- the MGH header reads version 1, 256^3, 1 frame, type 0 (UCHAR),
  goodRASflag 1, and an isotropic conformed voxel size of **0.859375 mm**;
- the raw `anat/` folder holds exactly **one** T1w run, so recon-all did not
  average several acquisitions;
- the raw sidecar reports `ManufacturersModelName` **Skyra**.

160 subjects are eligible. The rest are rejected for these reasons:

- 20 two-run subjects;
- 19 subjects scanned on the Prisma (sub-181..sub-200 except sub-190), which
  FreeSurfer conformed at 1.0 mm;
- sub-180, conformed at 0.8477 mm.

These exclusions keep one scanner, one MPRAGE protocol (Skyra, 0.859 x 0.859
x 0.9 mm per the paper), one conform geometry and one acquisition per volume.
The 50 evenly spaced positions `floor(i*160/50)` give sub-001 .. sub-176
(listed in `selection.tsv`).

Only `T1.mgz` is emitted. The sibling volumes `orig`, `rawavg`, `nu`, `norm`,
`brain`, `brainmask`, `wm` and `filled` come from the same acquisition and
would be sibling clones. `aseg` and `aparc+aseg` are int32 label maps. None
of them is emitted.

## Conversion

1. Gzip-decompress the `.mgz`.
2. Parse the big-endian header (`>7i` version, width, height, depth,
   nframes, type, dof; `>h` goodRAS; `>3f` voxel size) and require
   1/256/256/256/1/0, goodRAS 1 and 0.859375 mm.
3. Take bytes `[284, 284 + 16,777,216)` and write them unchanged as one raw
   uint8 file per subject. Voxel order is MGH column-major: x fastest, then
   y, then z (`index = x + 256*y + 65536*z`).
4. Ignore the trailing tags.

There is no cropping, tiling, masking or rescaling: one whole conformed
volume is the natural record.

Two independent decoders are used:

- `build.sh`: `gzip.decompress` + `struct` + `collections.Counter`;
- `verify.sh`: streaming `zlib` with EOF and trailing-data checks,
  `int.from_bytes` header parsing and `bytes.count` histograms.

The two must agree byte for byte. A synthetic self-test exercises both
decoders: `python3 scripts/mgz_t1.py selftest --workdir /tmp/...`.

## Fill (zero fraction)

Background is a large share of each volume. The probe of sub-001 gave:

| Statistic | sub-001 |
|---|---|
| zero fraction | 67.2% |
| value 110 | 2.3% of voxels, the modal non-zero value |
| distinct values | 249 |
| max | 248 |

The build records every volume's zero fraction in `samples.jsonl` and in
`filtered/<id>/ingest_stats.json`. The fill policy is:

- zero fraction >= 80%: reported as a fill warning, not cropped;
- zero fraction >= 95%: rejected as degenerate.

Realized build (all 50 volumes): zero fraction 55.2% to 77.2% (mean 64.1%;
highest sub-068 at 77.2%), so **no volume reaches the 80% fill-warning
threshold**. Max intensity 198 to 255, 199 to 249 distinct values per volume.
The WM check takes the most frequent value among intensities >= 32 and
requires it to be 110. Low-level background noise is excluded on purpose:
in sub-021 and sub-065, value 1 is more frequent than 110
(1.58M and 1.00M voxels). It passes for every volume.

| Subject | Zero % | 110 % | Max | Distinct |
|---|---|---|---|---|
| sub-001 | 67.2 | 2.3 | 248 | 249 |
| sub-004 | 60.5 | 3.7 | 247 | 248 |
| sub-007 | 56.9 | 3.6 | 215 | 216 |
| sub-010 | 66.5 | 3.3 | 221 | 222 |
| sub-013 | 64.9 | 3.4 | 218 | 218 |
| sub-018 | 66.5 | 2.7 | 238 | 238 |
| sub-021 | 56.0 | 3.2 | 255 | 256 |
| sub-025 | 61.2 | 3.3 | 255 | 256 |
| sub-028 | 57.9 | 3.4 | 235 | 236 |
| sub-033 | 59.1 | 3.9 | 255 | 256 |
| sub-039 | 68.4 | 2.8 | 225 | 226 |
| sub-042 | 65.3 | 3.5 | 199 | 200 |
| sub-045 | 70.6 | 2.8 | 224 | 225 |
| sub-048 | 66.4 | 3.5 | 255 | 256 |
| sub-054 | 57.1 | 4.0 | 237 | 237 |
| sub-059 | 63.2 | 3.6 | 250 | 251 |
| sub-062 | 64.5 | 3.3 | 216 | 217 |
| sub-065 | 55.2 | 3.6 | 239 | 240 |
| sub-068 | 77.2 | 2.5 | 198 | 199 |
| sub-071 | 61.3 | 3.5 | 255 | 256 |
| sub-076 | 68.1 | 3.3 | 204 | 205 |
| sub-079 | 74.6 | 2.8 | 202 | 203 |
| sub-082 | 62.5 | 3.7 | 237 | 238 |
| sub-085 | 69.6 | 2.3 | 230 | 231 |
| sub-088 | 64.7 | 3.3 | 237 | 238 |
| sub-093 | 65.5 | 2.9 | 241 | 235 |
| sub-097 | 61.4 | 3.1 | 220 | 221 |
| sub-100 | 63.9 | 3.2 | 236 | 237 |
| sub-103 | 56.3 | 2.9 | 255 | 256 |
| sub-106 | 56.4 | 3.7 | 255 | 256 |
| sub-111 | 66.0 | 3.1 | 209 | 210 |
| sub-114 | 66.0 | 2.9 | 237 | 238 |
| sub-118 | 67.3 | 2.6 | 238 | 236 |
| sub-121 | 70.1 | 2.3 | 213 | 214 |
| sub-124 | 66.7 | 2.7 | 219 | 220 |
| sub-129 | 58.9 | 3.3 | 255 | 256 |
| sub-134 | 68.4 | 2.9 | 227 | 227 |
| sub-137 | 74.9 | 2.7 | 221 | 218 |
| sub-140 | 64.5 | 3.1 | 209 | 210 |
| sub-143 | 62.4 | 3.3 | 208 | 209 |
| sub-147 | 59.0 | 3.8 | 224 | 225 |
| sub-150 | 65.7 | 2.9 | 215 | 216 |
| sub-153 | 65.6 | 3.8 | 223 | 223 |
| sub-156 | 58.9 | 3.3 | 237 | 238 |
| sub-159 | 60.6 | 3.7 | 215 | 216 |
| sub-163 | 68.4 | 2.9 | 206 | 207 |
| sub-166 | 67.0 | 3.0 | 227 | 226 |
| sub-169 | 58.3 | 4.1 | 236 | 237 |
| sub-173 | 64.2 | 2.9 | 221 | 222 |
| sub-176 | 64.2 | 3.6 | 206 | 207 |

## Realized scope

| Item | Value |
|---|---|
| Primary series | 1 (`narratives_freesurfer_t1_u8`) |
| Samples | 50 volumes |
| Values per volume | 16,777,216 uint8 |
| Total primary bytes | 838,860,800 |
| Download size | about 247 MB (150 pinned objects plus 2 descriptions) |

## Run

```bash
bash staging/openneuro_ds002345_narratives_freesurfer_t1_mgz_u8/download.sh
bash staging/openneuro_ds002345_narratives_freesurfer_t1_mgz_u8/build.sh
bash staging/openneuro_ds002345_narratives_freesurfer_t1_mgz_u8/verify.sh
```
