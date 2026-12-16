# Narratives FreeSurfer T1.mgz uint8 development

## Outcome

Accepted `openneuro_ds002345_narratives_freesurfer_t1_mgz_u8`: FreeSurfer 7.3.2 `mri/T1.mgz` volumes from the OpenNeuro fMRIPrep 23.2.0 derivatives of the Narratives dataset (ds002345, Princeton). Each volume is intensity-normalized and conformed.

This is the first 8-bit MRI intensity family in the corpus. MRI volumes already exist at 16 bits (ds000030 BOLD i16) and 32 bits (ds000030 T1w f32, AOMIC DTI f32). The source dataset and the processing differ here, but the modality is the same. Novelty is therefore recorded as `new_content_same_modality`, not the card's `new_quantity`. The only other FreeSurfer family, AOMIC cortical thickness f32, is per-vertex surface data from another dataset.

## Source and rights

- Derivative bucket: `https://openneuro-derivatives.s3.amazonaws.com/fmriprep/ds002345-fmriprep/sourcedata/freesurfer/` (anonymous public S3).
- Derivative `dataset_description.json`: sha256 `51de87fca8b8513db75bd560c312e5bc9f77e7bc924eec9624a2c4603eb819a4`, Name `ds002345-fmriprep`, GeneratedBy fMRIPrep 23.2.0, `"License": "CC0"`.
- Raw `ds002345/dataset_description.json`: sha256 `29e53aa3f8697324ae49643b336ad34b805ad9f764cc64f49d544a876ac9d6e5`, Name `Narratives`, DatasetDOI 10.18112/openneuro.ds002345.v1.1.4, `"License": "CC0"`.
- FreeSurfer build stamp on every selected subject: `freesurfer-linux-ubuntu22_x86_64-7.3.2-20220804-6354275`.
- Privacy: the Narratives authors defaced the anatomical images with pydeface 2.0.0 before processing. T1.mgz keeps scalp and skull but not the face. The recipe fetches no participant tables or demographics and discards the MGH trailing tags. The data is flagged `contains_sensitive_data = true`, following the ds000030 precedent.

## Shape and conversion

- Natural record: one subject's whole conformed T1 volume, 256 x 256 x 256 = 16,777,216 uint8 voxels.
- Geometry: 0.859375 mm isotropic, LIA orientation.
- Storage: FreeSurfer stores T1.mgz natively as MRI_UCHAR (MGH type 0).
- Conversion:
  1. Gzip-decompress the `.mgz`.
  2. Parse the 284-byte big-endian header.
  3. Require version 1, 256^3, 1 frame, type 0, goodRAS 1 and 0.859375 mm.
  4. Copy bytes [284, 284 + 16,777,216) unchanged, in x-fastest column-major order.
  5. Discard the tags.
- No rescaling, cropping, masking or tiling is applied.
- Two decoders work independently and agree byte for byte:
  - build: `gzip.decompress` + `struct`;
  - verify: streaming zlib with EOF checks + `int.from_bytes`.
- Selection: `discover.sh` reproduces it from S3 metadata. Of the 200 FreeSurfer subjects, 160 are eligible. A subject must have:
  - a single T1w run;
  - a Siemens Skyra acquisition;
  - a 0.859375 mm conform;
  - the exact 7.3.2 build stamp.

  Excluded: 20 two-run subjects, 19 Prisma subjects conformed at 1.0 mm, and sub-180 at 0.8477 mm. The recipe takes 50 positions `floor(i*160/50)`, giving sub-001..sub-176.
- Pinning: `selection.tsv` (sha256 `4a1d40de278ea4de535a43e3b1016bc3cceb02905dade8246b72841b6e3f6e24`) pins all 150 objects by key, size and MD5.
- Only T1.mgz is emitted. The sibling volumes orig, nu, norm, brain, wm and filled are excluded.

## Accepted output

| Item | Value |
|---|---|
| Primary series | 1 (`narratives_freesurfer_t1_u8`, uint8) |
| Samples | 50 |
| Values per sample | 16,777,216 |
| Primary values and bytes | 838,860,800 |
| Download | 150 objects, 246,930,364 bytes, plus 2 license JSONs |
| Zero fraction | 55.19% to 77.21% (mean 64.12%); no volume reaches the 80% fill warning |
| Max intensity | 198 to 255 |
| Distinct values | 199 to 256 |
| Modal tissue value (>= 32) | 110 in all 50 |
| Aggregate decoded SHA-256 (index order) | `f984c51407e72aaa4681792d2351fdbeeb7fa23b28e8340e083e70021df63c26` |

The README prose says "199 to 249 distinct values per volume", which is wrong: the realized range is 199 to 256. The per-subject table in the README is correct.

The card title says "1 mm". The recipe correctly uses the realized 0.859375 mm conform.

## Strict v2

- Verdict: OK.
- Nearest family: `tr_ood:remind_us_pre_dura_volume_u8`, at fdist 0.2611, d_bf 0.159 and c_top3 0.159.
- best_bf: 2.574 for this series, 3.019 for the nearest family.
- Top operation: `zl.sparse_num`. Transformer gap: +1.89%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` reported PASS with no warnings.
- **verify.sh:** I ran it myself; `verify ok samples=50 values=838860800`.
- **Download validation:** re-running the current `mgz_t1.py check-downloads` against local files gives `warnings=0`. The two warnings in the download log came from the old modal-value rule. `selftest` passes.
- **Bytes:** I inspected 5 samples with standard-library Python. The histograms show grey matter around 70-76, the 110 white-matter spike, a bright tail and zero background with 1-31 noise. The header is type 0, so the width is native.
- **Defacing:** I rendered sagittal slices of sub-001, sub-068 and sub-147 to PNG. Anatomy is coherent and confirms the LIA x-fastest ordering. Each head shows a planar pydeface face cut.
- **Homogeneity:** all 50 headers have identical direction cosines and the same 0.859375 mm spacing (one variant is one float32 ulp off) and 50 distinct c_ras values.
- **Near-duplicates:** none. On a 32^3 grid the closest pair differs by a mean of 7.91 grey levels, against a median of 15.6.
- **README:** all 50 table rows match the index exactly.
- **Rights:** I opened both license JSONs and confirmed CC0 and the pinned hashes. No credentials appear in any script. `build.sh` and `verify.sh` are local-only.
- **Population:** my S3 listing probe confirmed sub-001..sub-200 with `IsTruncated` false. All 160 eligible subjects would be about 2.7 GB, over the cap, so 50 is the right size.
- **Novelty:** `novelty.py` with `--url`, `--terms` and `--type/--instrument/--archive`, plus the downstream 8-bit listings, showed no 8-bit MRI intensity family anywhere.
