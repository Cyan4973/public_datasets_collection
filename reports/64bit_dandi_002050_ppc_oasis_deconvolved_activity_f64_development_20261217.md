# DANDI:002050 PPC OASIS deconvolved-activity float64 development

## Outcome

Accepted `dandi_002050_ppc_oasis_deconvolved_activity_f64`, sourced from the immutable published DANDI:002050 version 0.261105.1344, "Shared and task-specific choice codes coexist across cortical populations" (Bandi et al., Runyan Lab).

The only comparable local family is `dandi_001461_openscope_texture_l0_events_f32`. That recipe holds Allen/AIND OASIS event traces, stored as float32. This recipe is a different source:
- a different lab, indicator line and cortical area (mouse posterior parietal cortex, CaMKII-tTA x tetO-GCaMP6s);
- a different pipeline (suite2p, then dF/F, then OASIS AR(1) with penalty 1);
- native double-precision output.

It is the first 64-bit calcium-event family, labeled `new_content_same_modality`. It is unrelated to the dense raw-fluorescence `dandi_001076` family and to the rejected 64-bit dF/F recipe `dandi_000488`.

## Source and rights

- **Source:** DANDI Archive dandiset 002050, version 0.261105.1344: 39 NWB assets from 7 mice, 63.6 GB, published 2026-11-05.
- **License:** CC BY 4.0. Both the cached and the live version JSON declare `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`, and download.sh re-checks both on every run. The DANDI citation (doi:10.48324/dandi.002050/0.261105.1344) is preserved.
- **Pins:**
  - `sessions.tsv`: per asset, the asset id, blob URL, size, dandi-etag, sha2-256, NWB identifier, frames, cells, ROI count, chunk B-tree address and count, selected suite2p ROI ids and metadata block list.
  - `chunks.tsv`: 1,210 column-block-0 chunk addresses and stored sizes.
- **Access:** curl HTTP Range GETs only.
  - 842 pinned 64 KiB metadata blocks (55.2 MB).
  - 1,210 exact chunk ranges (110,238,039 bytes).
  - Every 206 response must match the exact `Content-Range` and the pinned ETag.
  - The download directory totals 166,117,253 bytes. Whole files are never fetched.

## Shape and conversion

- **Field:** `/processing/ophys/Deconvolved/Deconvolved/data`, an NWB RoiResponseSeries with unit `n.a.`, conversion 1.0 and offset 0.0. It is stored as `H5T_IEEE_F64LE [frames x cells]` in `[2000, 64]` chunks with deflate level 4.
- **File's own description:** "OASIS AR(1) deconvolution of DfOverF (penalty 1). Not thresholded".
- **Decode:**
  - A standard-library HDF5 reader walks the v1 chunk B-tree. It is the reader of the accepted dandi_001461 recipe, identical apart from the docstring.
  - The walk asserts the shape, dtype, chunk geometry, filter pipeline, attributes, the complete chunk grid and zero filter masks.
  - Each column-block-0 chunk is inflated to exactly 1,024,000 bytes.
  - Column j is gathered as `[j::64]` with stored bit patterns unchanged. No edge padding occurs, because every session's frame count is a multiple of 2,000.
- **Selection:** columns 0-9 of every session. The file's own `PlaneSegmentation.paper_neuron_index` documents these as paper neurons 0-9, and the scripts re-check that it equals 0..cells-1 over the `iscell` ROIs in ROI order. Sessions have 692-2,325 cells.
- **Drop rule** (shared by build and verify): a column is dropped if it has any non-finite value, any value below -1e-12, is all zero, or has fewer than 0.1% nonzero frames. It dropped 2 of 390 columns, each for a single genuine value of about -8e-4:
  - asset f3015201, paper neuron 7;
  - asset 73aa48a3, paper neuron 5.
- **Excluded:** DfOverF, Fluorescence, behavior, masks and images.

## Accepted output

| Quantity | Value |
|---|---|
| Sessions / subjects | 39 / 7 (IS-2-1L 14, KO-5-1L 8, JP-2-1L 6, KO-6-00 4, KA-2-00 3, IS-3-1R 2, KA-1-00 2) |
| Selected / kept / dropped columns | 390 / 388 / 2 (negative) |
| Primary samples | 388 |
| Primary values | 24,030,000 |
| Primary bytes | 192,240,000 |
| Sample size | 30,000-90,000 values (median 60,000) |
| Exact zeros | 92.53% (no -0.0) |
| Per-sample zero fraction | 0.41 min, 0.924 median, 0.991 max |
| Per-sample max | 0.14-5.32 |
| Negative values kept (all >= -8.9e-16) | 30,992 (26,657 of them in one sample) |
| Tiny positive round-off (< 1e-12) | 18,328 of 1,795,855 nonzero |
| Strict v2 | STRONG; best_bf 13.59 (zl.sparse_num); nearest zenodo_calochallenge_showers_f64 at fdist 0.681, d_bf 1.41; gap_pct -0.53 |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` myself.
  - The synthetic HDF5 self-test passed: decode, the 4 drop reasons and 11 corruption/rejection cases.
  - The verifier re-walked the B-tree, re-inflated all 1,210 chunks with plain zlib and checked their SHA-256 against the inventory.
  - All 388 samples byte-match a strided raw-word re-derivation, and the index, build stats and manifest totals agree.
- **Build is offline:** build.sh runs the self-test, `meta-plan` (exits 3 rather than fetching), `inventory` and `build`. All network I/O is curl in download.sh/range_lib.sh, plus the author-time discover.py.
- **Independent layout check:** the `chunks.tsv` entry for asset e1059d94 row 0 (address 1312706072, 94,935 bytes) equals the chunk the scout located through the neurosift LINDI index.
- **Bytes, all samples** (scanned with stdlib `struct`):
  - Width is genuine float64. In a 1/13 subsample, all 713 float32-exact nonzero values are round-off below 1e-12, and every sample has at least 144 distinct low mantissa bytes among values above 1e-6.
  - Events are mostly 1e-3 to 1e-1, in isolated runs of 1-3 frames.
- **Padding and fill:** across each session's kept ROIs, the longest run of all-zero frames is 58 frames (about 4 s); leading zero frames are at most 2 and trailing ones 0. The zero majority is genuine OASIS no-event output, which justifies the fill warning (mode share 0.962). The accepted 32-bit sibling had 96.6% zeros.
- **Homogeneity:** per-subject median event values are 0.024-0.040 (within 1.6x), and median nonzero fractions are 5.8-8.8%. Every session asserts the same dtype, chunking and deflate level.
- **Near-duplicates:** the maximum within-session pairwise Pearson correlation in the 8 sessions checked is 0.34, and there are no exact duplicates.
- **Rights:** I fetched the live version JSON and confirmed `spdx:CC-BY-4.0` and `dandi:OpenAccess` for this exact version. No credentials appear in any script, and the data contains no personal data (laboratory mice).
- **Novelty:**
  - `novelty.py --url` crashes (ValueError 'Invalid IPv6 URL') on an existing recipe URL, the same tool bug seen for dandi_001461.
  - `--terms` and a manual grep of datasets/, attempts/, the ledger and the audit find no use of DANDI:002050.
  - `--type calcium_event_detection` returns only dandi_001461 (32-bit). `--instrument` and `--archive` return 0, and there is no downstream match.
- **Volume:** 192 MB from a 166 MB ranged download. Ten paper neurons per session is a content-blind bounded subset that covers every session and mouse. The full Deconvolved population (about 29.6 GB) would exceed the 1 GB cap.

## Known errata (non-blocking, documentation only)

- **Round-off range:** the README, the manifest `semantic_meaning` and the builder summary describe the kept negatives as "a few solver round-off values between −2.2e-16 and −1.4e-17 per trace". The median per trace is 4, which fits "a few", but the range is wrong:
  - 29,167 of the 30,992 negatives lie outside that range;
  - magnitudes run from 1.7e-130 to 8.9e-16;
  - 26,657 of them sit in a single sample, `sub-KO-5-1L_ses-20260427_n007.f64`.
- **The silent-cell sample:** that neuron stops firing after about frame 30,000. OASIS then emits values of magnitude about 1e-30 to 1e-130 there, both signs, including 13,520 tiny positives, which gives the sample 41% zeros. It is genuine output of the same generation process and is kept.
- **Undocumented tiny positives:** the docs do not mention the tiny positive round-off values. There are 18,328 below 1e-12 in total.
- None of these errata changes the emitted bytes or any acceptance check.
