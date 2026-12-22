# OpenNeuro ds004230 [11C]PS13 Biograph mCT dynamic brain PET — frame-9 activity concentration (float32)

One sample per PET scan session. Each sample is the full 200×200×111 voxel volume
of dynamic frame index 9 (360–480 s after injection, 120 s long). The values are
decay-corrected radiotracer activity concentration in Bq/mL, copied bit-exactly
from the published native float32 NIfTI. The scope is all 32 sessions of the
dataset: 16 healthy volunteers, each with a baseline and a rescan session.

| | |
|---|---|
| Source | OpenNeuro ds004230 v3.0.0, "First-in-human evaluation of [11C]PS13, a novel PET radioligand, to quantify cyclooxygenase-1 in the brain" (NIH NIMH MIB, 2017–2018) |
| License | CC0. `dataset_description.json` has `"License": "CC0"`, and the root `LICENSE` file holds the CC0 1.0 Universal legal code. download.sh checks both. |
| Scanner / recon | Siemens Biograph 64 mCT; PSF+TOF OSEM, 21 subsets × 3 iterations, 2 mm Gaussian; measured CT attenuation correction |
| Series | `ps13_mct_frame09_activity_bq_per_ml_f32`, float32 LE, 32 samples × 4,440,000 values = 568,320,000 bytes |
| Natural record | `pet_dynamic_frame_volume`. Each dynamic frame is reconstructed separately, with its own start time, duration and decay factor (`ImageComments` "Frame n of 33") |
| Download | 1,979,711,488 bytes of gzip prefixes (of 5.0 GB of whole objects), plus small JSON files; 1,979,858,863 bytes in total |

## Why one frame per session

Each 4D file holds 33 frames, about 586 MB decompressed. Only one session would
fit under the 1 GB cap. Frames are separate reconstructions, so collecting one
fixed frame per session keeps whole natural records and spans all 32 sessions.
The frame is the same for every session, so the material stays homogeneous.
This is sub-selection of natural records, not tiling.
Frame index 9 is the first 120-s frame. The six 30-s frames and three 60-s frames
before it have fewer counts. Frames are the slowest NIfTI axis, so frame 9 sits
early in the gzip stream and only a prefix of each object is needed.

Frame table, identical in all 32 sidecars except that sub-PS39 ses-baseline is 3 s later:
starts 0,30,…,150 (6×30 s), 180,240,300 (3×60 s), 360,480 (2×120 s), 600…6900 (22×300 s).
Frame 9 has DecayFactor 1.27094 in sub-PS11 ses-baseline (range 1.2702–1.2804 across sessions).
The per-frame decay table is spelled inconsistently in the source sidecars: `DecayFactor`
(13 sessions), `DecayCorrectionFactor` (18), `DecayCorrectFactor` (sub-PS29 ses-baseline).
The checks require exactly one of these keys, with 33 entries.

## Pipeline

- `discover.sh`: one anonymous ListObjectsV2 page (209 objects, not truncated) →
  `selection.tsv` (32 sessions: NIfTI key, size, single-part ETag = MD5; sidecar key, size, MD5).
  selection.tsv sha256 `b602109aaaaa24d19424834f985992f8c92fa8ad513a54fcc3216fd4ac0d4728` is pinned in download.sh.
- `download.sh`:
  - Fetches the license files and the 32 sidecars (checked by size and MD5).
  - For each NIfTI, fetches `Range: 0-48MiB` and then 8 MiB steps, until the prefix
    decompresses to ≥ 352 + 10·17,760,000 = 177,600,352 bytes.
  - Every range request carries `If-Match: "<pinned ETag>"`. S3 answers 412 on a
    changed object, and each chunk must come back 206 with the exact length.
  - Prefix sizes and sha256 go to `downloads/<id>/prefixes.tsv`.
  - Then `check-downloads` validates the sidecar frame table and units, the NIfTI
    header, and that frame 9 is finite and not constant.
  - Resuming keeps only complete chunks.
- `build.sh` (`scripts/pet_frame.py build`):
  - Streams each prefix through zlib, checks the header, and copies frame 9 unchanged.
  - Writes `samples.jsonl` with the standard fields plus subject, session, source
    key/MD5, frame timing, decay factor, stored-f32 min/max, zero fraction,
    distinct count and sha256.
  - Writes `filtered/<id>/ingest_stats.json`, which includes prefix sha256 values.
- `verify.sh` (`scripts/pet_frame.py verify`):
  - Re-decodes frame 9 through a different code path (`gzip.GzipFile` seek).
  - Requires bit-exact equality with each stored sample.
  - Recomputes the statistics and degeneracy checks from the stored bytes.
  - Checks manifest `sample_count` and `total_size_bytes`.

Header checks applied to all 32 files (all were probed at author time with 4 KiB range reads):
NIfTI-1 `n+1`, dim (4,200,200,111,33), datatype 16, bitpix 32, pixdim 2.0364×2.0364×2.0 mm,
vox_offset 352, scl_slope 1, scl_inter 0.

Degeneracy rejection (build and verify use the same thresholds):
- any non-finite or negative value
- zero fraction outside 0.001–0.6
- fewer than 50,000 distinct values
- max outside 1e3–5e6 Bq/mL
- nonzero mean outside 50–5e4 Bq/mL
- a constant frame
- duplicate payloads across sessions

## Value statistics

Realized over all 32 sessions (from `ingest_stats.json` and verify):
- 142,080,000 values. The overall zero fraction is 9.91%, with a per-session range of 3.41–33.90%.
  The highest are sub-PS23 baseline (33.9%), sub-PS31 baseline (26.2%) and sub-PS42 baseline and rescan (21%).
  Zeros are reconstruction zeros outside the body or FOV, not missing data. There are no negatives and no non-finite values.
- The max is 51,094–173,849 Bq/mL. The nonzero mean is 806–2,010 Bq/mL.
- Each session has 499,447–642,204 distinct float32 values.
- 87–108 of 111 slices per session lie exactly on the slice_max/65535 lattice (see below).

Probe session (sub-PS11 ses-baseline, frame 9):

- 4,440,000 values, of which 4.84% are exact zeros. There are no negatives.
- Range 0 to 173,849.4 Bq/mL. The nonzero mean is 1,887 Bq/mL. There are 564,423 distinct float32 values.
- The values lie on a per-slice quantization lattice, because dcm2niix stores the
  DICOM integer pixel × a per-slice rescale slope as float32. In 90 of 111 slices,
  every nonzero value is an exact integer multiple k ≤ 65535 of slice_max/65535.
  The other 21 slices use a per-slice scale this probe did not resolve.
  Build reports the count per session (`slices_on_max65535_lattice`).
- Generic compressibility of the frame: zlib-6 3.09×, lzma 3.40× on the first 4 MB.

## Novelty and nearest families

- In the local corpus, PET exists only at 16 bits: `tcia_lung_pet_ct_dx_u16`
  (clinical whole-body FDG, native uint16 DICOM).
- No 32-bit PET family exists locally. `novelty.py --terms ds004230 PS13` finds no
  recipe, draft or registry entry.
- The nearest 32-bit families are other OpenNeuro float volumes:
  - `openneuro_ds000030_t1w_mri_f32`: structural MRI, also a scaled float
  - `openneuro_ds003097_aomic_dti_tensor_f32`: fitted tensors with about 77% zero background
- This material differs from those in four ways: heavy-tailed activity over four
  decades, 3–34% zeros (9.9% overall), per-slice slopes, and tomographic OSEM noise texture.
- A byte-level Strict v2 clash has not been ruled out until the gate runs.

## Caveats

- Only gzip prefixes are fetched. The whole-object MD5 cannot be checked unless a
  prefix reaches the object end. Integrity rests on If-Match against the pinned
  ETag, deflate stream decoding, header checks and the semantic checks.
  Prefix sha256 values are recorded at build time.
- Baseline and rescan are test–retest scans of the same subjects with the same
  tracer and protocol. Injected activity varies from 243 to 760 MBq, so activity
  scale varies between sessions. It is one regime: same unit, same scanner, same
  frame timing.
- Human-subject data: `contains_sensitive_data = true`, following the ds000030
  precedent. No T1w, demographics, blood data or free text is downloaded.
