# OpenNeuro ds004230 [11C]PS13 Biograph mCT brain PET frame-activity float32 development

## Outcome

Accepted `openneuro_ds004230_ps13_mct_pet_frame_activity_f32`. It is the first 32-bit PET family in the corpus.

Locally, PET existed only as `tcia_lung_pet_ct_dx_u16`: clinical whole-body FDG stored as native uint16 DICOM. This recipe is different material: dynamic brain imaging with a novel COX-1 radioligand, reconstructed by PSF+TOF OSEM, decay-corrected, and published as float32 activity concentration on a per-slice quantization lattice. Strict v2 measured it as novel (OK). The nearest family is the Transformer training family `thingi10k_stl_facet_vertex_z_f32`, at fdist 0.1717 and with a compression ratio about 16× apart (best_bf 3.95 vs 62.3).

## Source and rights

- Source: OpenNeuro ds004230 v3.0.0, "First-in-human evaluation of [11C]PS13, a novel PET radioligand, to quantify cyclooxygenase-1 in the brain" (NIH NIMH Molecular Imaging Branch, IRB 17-M-0179). DOI 10.18112/openneuro.ds004230.v3.0.0.
- Access: anonymous public S3 bucket `https://s3.amazonaws.com/openneuro.org/ds004230/`. Its 209 objects fit in one untruncated ListObjectsV2 page.
- Pinning:
  - The 32 dynamic PET NIfTI objects are pinned in `selection.tsv` by key, size and single-part ETag/MD5. The sha256 of selection.tsv is pinned in download.sh.
  - Each range GET carries `If-Match` on the pinned ETag.
  - The 32 JSON sidecars are pinned by size and MD5.
- License: CC0. `dataset_description.json` declares `"License": "CC0"`, and the dataset-root `LICENSE` holds the full CC0 1.0 Universal legal code. Its MD5 `65d3616852dbf7b1a6d4b53b00626032` matches the S3 ETag. Both grants are dataset-level and cover the PET objects.
- Safety: de-identified human-subject research PET, flagged `contains_sensitive_data = true` following the other OpenNeuro recipes. Only voxel values and pseudonymous `sub-PSNN` labels are kept. No T1w, demographics, blood data or free text is downloaded.

## Shape and conversion

- Each 4D NIfTI-1 file is (200, 200, 111, 33) float32, with vox_offset 352 and identity scaling. Frames are the slowest axis.
- Each of the 33 frames is a separate 3D OSEM reconstruction with its own FrameTimesStart, FrameDuration and decay factor. A whole 4D file is about 586 MB decompressed, so whole files would admit only one session under the 1 GB cap.
- The recipe therefore keeps one fixed frame per session, across the whole population of 32 sessions. Frame index 9 is the first 120 s frame, 360–480 s after injection; frames 0–8 are shorter and have fewer counts.
- `download.sh` fetches only the gzip prefix that reaches the end of frame 9: 48 MiB, then 8 MiB steps. The realized total is 1,979,711,488 bytes of prefixes, out of 5,006,297,314 bytes of whole objects.
- `build.sh` streams each prefix through zlib and checks the header: dim, datatype 16 / bitpix 32, vox_offset 352, scl 1/0, magic `n+1`, and pixdim 2.0364×2.0364×2.0 mm. It then copies bytes `[352 + 9·17,760,000, 352 + 10·17,760,000)` unchanged to one little-endian `.bin` per session. There is no rescaling, masking, cropping or SUV conversion.
- The values are `k × slope_z`, with integer k ≤ 65535 and one float slope per slice. This is how dcm2niix renders Siemens per-slice-scaled DICOM as float32. The published object is float32 and the slopes differ per slice, so float32 is the native width; a u16 re-encoding would be a local derived remap.
- Exact zeros are the reconstruction's own values and are kept. They sit mostly in the end slices and, in low-dose sessions, in background below the slice quantum.

## Accepted output

- Series: `ps13_mct_frame09_activity_bq_per_ml_f32`, float32 IEEE-754, little-endian, sample shape [200, 200, 111]
- Primary samples: 32, from 16 subjects × {baseline, rescan}
- Values per sample: 4,440,000 (17,760,000 bytes)
- Primary values: 142,080,000
- Primary bytes: 568,320,000
- Zero fraction: 9.91% overall, 3.41–33.90% per session
- Max per session: 51,094.16–173,849.44 Bq/mL
- Nonzero mean per session: 805.9–2,010.2 Bq/mL
- Distinct float32 values per session: 499,447–642,204
- Slices on the slice_max/65535 lattice: 87–108 of 111 per session
- Frame 9 decay factor: 1.2702–1.2804. Frame start is 360 s, or 363 s for sub-PS39 baseline.
- Injected activity: 243–760 MBq
- Aggregate decoded SHA-256 (32 samples concatenated in selection.tsv order): `62d29244e30c48f4719b69ef9cfab41aed2509028ea5c63cbbaadace49b83a32`

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` returned PASS with no warnings: 32 samples, 142,080,000 values, 568,320,000 bytes, median 4,440,000 values.
- **verify.sh:** I re-ran it and it reported `verify ok samples=32 total_bytes=568320000`. The 5 s wall time is plausible: 8 forkserver workers, about 0.7 s per gzip decode.
- **Independent decode:** a separate zlib script in `/tmp/autocollect/` re-decoded sub-PS11 baseline, sub-PS29 baseline, sub-PS39 baseline and sub-PS42 rescan. All four were bit-exact with the stored samples and differ from frame 8. All 32 headers share one sform (−2.036 / 2.036 / 2.0 mm).
- **Scope:** `discover.sh`, run against the live listing with output in /tmp, reproduced the pinned `selection.tsv` exactly: 32 sessions, 16 subjects, 5,006,297,314 bytes. The listing holds exactly 32 `_pet.nii.gz` objects.
- **Bytes**, inspected with array/struct on 4 samples:
  - no non-finite values and no sign bits set
  - 25–29 exponents in use; all 256 low-byte values occur, so the 32-bit width is not hollow
  - a bimodal distribution: air background about 1e-3 to 10 Bq/mL, tissue 1e3 to 1.7e5 Bq/mL
  - per-slice k × slope lattice confirmed, with k_max = 65535
  - all 32 sha256 values distinct
- **Homogeneity:** all 32 sidecars agree on Biograph 64_mCT, software VG60A, PSF+TOF [21, 3], a 2 mm Gaussian, Bq/mL, [11C]PS13 and decay correction.
- **Rights:** I opened the downloaded `dataset_description.json` (CC0, matching name and DOI) and `LICENSE` (CC0 1.0 Universal). No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms ds004230 PS13 cyclooxygenase` matches only this draft and its own ledger row.
  - `--url` crashes with "Invalid IPv6 URL" on a corpus-side URL (a tool bug), so I grepped `datasets/`, `attempts/`, `reports/` and the downstream `transformer/source_data/le-u32` by hand. There is no ds004230 and no 32-bit PET anywhere.
  - `--type pet_volume` finds only `tcia_lung_pet_ct_dx_u16`.
- **Strict v2:** verdict OK.
  - The nearest family, `thingi10k_stl_facet_vertex_z_f32`, sits at fdist 0.1717 with d_bf 2.76 in log units and gap −2.32 vs −14.15.
  - No redundant series, sibling clones, fill warnings or interleave warnings.
