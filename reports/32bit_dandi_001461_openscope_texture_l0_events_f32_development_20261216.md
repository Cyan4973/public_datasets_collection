# DANDI:001461 OpenScope Texture ROI event-trace float32 development

## Outcome

Accepted `dandi_001461_openscope_texture_l0_events_f32`, sourced from the immutable published DANDI:001461 version 0.260918.1833 ("Allen Institute OpenScope - Texture").

This family is distinct from the accepted `dandi_001076_zebrafish_calcium_fluorescence_f32` recipe, which keeps dense raw Suite2p fluorescence matrices. This recipe keeps the sparse inferred calcium-event output of the AIND multiplane-ophys pipeline instead: per-frame event magnitudes deconvolved from GCaMP fluorescence. That output is a different quantity and a different compression regime: an exact-zero majority with isolated, heavy-tailed, full-mantissa events. It is also unrelated to the rejected `dandi_000488_openscope_2p_dff_traces_f64`, which held dense dF/F at 64-bit.

## Source and rights

- **Source:** DANDI Archive dandiset 001461, version 0.260918.1833 (140 NWB assets, 14 mice, about 194.5 GB), read from content-addressed S3 blobs.
- **License:** CC BY 4.0. The version metadata declares `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess` (embargo ended 2026-06-18). download.sh re-checks both on every run, and the manifest preserves the DANDI citation (doi:10.48324/dandi.001461/0.260918.1833).
- **Pinned assets:** 4 NWB files, the first `*_ophys.nwb` of each of the first 4 subjects in subject-id order:
  - sub-740066, 2024-09-26
  - sub-740067, 2024-09-20
  - sub-741824, 2024-10-21
  - sub-745909, 2024-11-04
- **Per-asset pins:** asset id, blob URL, size (1.08–1.51 GB), dandi-etag, dandi:sha2-256 and NWB identifier.
- **Access:** curl HTTP Range GETs only.
  - 242 pinned 64 KiB HDF5 metadata blocks (15.9 MB).
  - One exact contiguous range per imaging plane (32 ranges, 382,353,608 bytes).
  - Every 206 response must carry the exact `Content-Range` and the pinned ETag.
  - Whole NWB files are never fetched.

## Shape and conversion

- **Field:** each plane's `/processing/<area>_<plane>/event_timeseries/data`, an NWB RoiResponseSeries with unit `a.u.`, conversion 1.0 and offset 0.0.
- **Storage:** contiguous, unfiltered `H5T_IEEE_F32LE` `[frames x ROIs]`.
- **Planes:** VISp, VISl, VISal and VISrl at two depths. sub-745909 has VISl_4 and VISl_5 instead of VISrl.
- **Decode:** a standard-library HDF5 reader (from the accepted dandi_000021 recipe) asserts dtype, layout, absence of filters, the pinned address and size, the attributes, and the rois and timestamps lengths.
- **Natural record:** one ROI's complete session trace. Column j is written as `values[j::ROIs]` with stored bit patterns unchanged. This de-interleaving is the only operation.
- **Excluded:** dF/F, raw, neuropil and neuropil-corrected fluorescence, segmentation, images, running and stimulus modules.
- **Drop rule:** keep a column only if all values are finite and at least 0.1% of frames are nonzero. It removed nothing.

Upstream, events come from AIND's `aind-ophys-oasis-event-detection` capsule (OASIS deconvolution). The "l0" in the dataset id is the scout's wording; the manifest documents that the penalty form is not stated in the files.

## Accepted output

| Quantity | Value |
|---|---|
| Sessions / planes / ROIs | 4 / 32 / 2,691 (577 + 576 + 719 + 819) |
| Dropped ROIs | 0 |
| Primary samples | 2,691 |
| Primary values | 95,588,402 |
| Primary bytes | 382,353,608 |
| Sample size | 32,359–36,675 values (median 36,674) |
| Exact zeros | 96.56% (92,211,279 +0.0 and 88,881 -0.0) |
| Per-ROI nonzero fraction | 0.14% min, 2.1% median, 17.5% max |
| Max value | 28.27 |
| Tiny negative round-off | 101,917 values, min -2.9e-6 |
| Tiny positive round-off | about 110k values, 2^-127 to 2^-50 |
| Strict v2 | OK; best_bf 40.29 (zl.sparse_num); nearest nd:h1_dxy_r at fdist 0.1656; gap_pct -7.49 |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` myself. The synthetic HDF5 self-test passed, including tamper rejection and 10 corruption cases. All 2,691 samples byte-compare against an independent strided 32-bit-word re-derivation, and the index fields, manifest totals and build stats all agree.
- **Build is offline:** build.sh and the Python decode paths contain no network calls. All network I/O is in download.sh through range_lib.sh.
- **Bytes, all samples:** I scanned every sample with stdlib `struct`/`memoryview`.
  - Event exponents span 2^-27 to 2^4 with 250+ distinct low mantissa bytes per sample, so the width is genuine f32 and nothing is widened.
  - Nonzero runs average 1.1–1.7 frames, i.e. isolated events.
  - There is a separate round-off cluster of about 210k values (0.22%). The README documents only the negative part; the tiny positives and the -0.0 values are an undocumented but harmless upstream detail.
- **Padding check:** in all 32 planes, the longest run of frames that are zero for every ROI is 48 frames, with no leading or trailing zero blocks. The zero majority is genuine no-event output, which justifies the fill warning.
- **Homogeneity:** per-subject event quantiles agree within about 1.7× (median event 0.027–0.047), and per-ROI nonzero fractions are similar across subjects and across naive and trained cohorts.
- **Near-duplicates:** across 924,868 within-session ROI pairs, the maximum event-timing Jaccard is 0.74, with 164 pairs above 0.5. That reads as correlated neurons, not clones, and there are no exact duplicates.
- **Rights:** I fetched the live version JSON and confirmed `spdx:CC-BY-4.0` and `dandi:OpenAccess` for this exact version. No credentials appear in any script, and the data contains no personal data.
- **Novelty:**
  - `novelty.py --url` crashes (ValueError 'Invalid IPv6 URL') on an existing recipe URL. A manual grep of datasets/, staging/, the registry and the ledger finds no DANDI:001461 use; the "001461" hits are coincidental hash substrings.
  - `--terms` finds no downstream match.
  - `--type`, `--instrument` and `--archive` each return 0 members.
  - The nearest vocabulary types are calcium_roi_traces (raw fluorescence) and neural_spike_times.
  - Labeled `new_quantity`.
- **Volume and scope:** 382 MB from a 398 MB ranged download. 4 of 14 mice is a disclosed, content-blind bounded subset, because all first sessions would total about 1.6 GB and exceed the 1 GB cap.
