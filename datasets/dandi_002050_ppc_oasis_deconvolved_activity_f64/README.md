# DANDI:002050 mouse PPC OASIS deconvolved activity (float64)

Per-cell OASIS AR(1) deconvolved activity (spike inference) from the Runyan Lab
two-photon dataset "Shared and task-specific choice codes coexist across
cortical populations"
([DANDI:002050 v0.261105.1344](https://dandiarchive.org/dandiset/002050/0.261105.1344),
CC BY 4.0, DOI 10.48324/dandi.002050/0.261105.1344). Each sample is one
neuron's complete `Deconvolved` trace for one imaging session, stored as native
little-endian IEEE-754 float64.

## Material

- Source field: `/processing/ophys/Deconvolved/Deconvolved/data`, an NWB
  `RoiResponseSeries` (unit `n.a.`, conversion 1.0) inside a `Fluorescence`
  container. It is stored as `H5T_IEEE_F64LE` `[frames x cells]` in `[2000, 64]`
  chunks with deflate level 4 and no shuffle.
- Generation, from the file's own `description` attribute: "OASIS AR(1)
  deconvolution of DfOverF (penalty 1). Not thresholded: the paper set values
  < 0.05 to 0 before cutting trial windows." This recipe does not threshold.
- Column order, also documented in the file: `PlaneSegmentation` column
  `paper_neuron_index` is "column of this neuron in the paper arrays and in
  DfOverF / Deconvolved; -1 = not analysed". The analysed ROIs are exactly the
  `iscell = True` suite2p ROIs, in ROI order. `meta-plan` re-checks this mapping
  for every session.
- Regime: sparse, non-negative up to round-off. The real data was previewed on
  sub-KO-6-00 2026-03-30 (all 64 columns of column block 0). In its first 10
  columns about 91% of values are exact `0.0`. Nonzero values are full-mantissa
  doubles up to a few units. Each trace also holds a few solver round-off values
  between −2.2e-16 and −1.4e-17. Those are kept bit-exact and counted
  (`negative_count`), as in the accepted 32-bit sibling. Only 1,096 of 201,867
  nonzero values were float32-representable, so the content is genuinely double
  precision, even though its input fluorescence was float32. The sparsity is
  the regime itself, not padding, so expect the fill warning (one value ≥ 80%).
- Excluded: `DfOverF` (dense, same file, a likely Strict v2 collision with
  existing dF/F families), `Fluorescence` (raw/neuropil F), behavior, masks and
  images.

## Scope (bounded subset, all sessions)

The dandiset has 39 NWB files from 7 mice (0.51-3.12 GB each, 63.6 GB total).
Sessions have 30,000-90,000 frames, always a multiple of 2,000, and 692-2,325
cells. The fixed, content-blind rule is: **every session, and in each the
first 10 Deconvolved columns (paper neurons 0-9)**. Since chunks are 64 columns
wide, the recipe fetches only column block 0 of each session (all row chunks),
1,210 chunks in total.

| subject | sessions | frames per session |
|---|---|---|
| IS-2-1L | 14 | 30,000-70,000 |
| IS-3-1R | 2 | 50,000-70,000 |
| JP-2-1L | 6 | 50,000-70,000 |
| KA-1-00 | 2 | 60,000-70,000 |
| KA-2-00 | 3 | 60,000-90,000 |
| KO-5-1L | 8 | 60,000-90,000 |
| KO-6-00 | 4 | 40,000-70,000 |

Realized output: 388 samples, 24,030,000 values, 192,240,000 bytes (zero
fraction 0.9253, 30,992 round-off negatives kept). The drop rule removed 2 of
the 390 selected columns, both as `negative`: asset
f3015201-8080-4d2d-912a-7415a9ef01d9 paper neuron 7 and asset
73aa48a3-a6f4-4fb0-a1ab-781c23c07758 paper neuron 5. Each holds exactly one
genuine source value of about −8e-4 (−7.6e-4 and −8.2e-4), far beyond solver
round-off; all their other negatives are ~1e-17. No column was all-zero or
under 0.1% nonzero.
Expected download: 842 metadata blocks (55,181,312 bytes), 1,210 chunk ranges
(110,238,039 bytes) and about 0.3 MB of JSON, so about 165.7 MB in total.

## Pipeline

1. `download.sh` runs the synthetic self-test. It then fetches and checks the
   live version JSON (license `spdx:CC-BY-4.0`, `dandi:OpenAccess`), the asset
   listing (exactly the 39 pinned assets) and each asset's JSON (path, size,
   dandi-etag, sha2-256, blob URL).
2. It range-fetches the pinned 64 KiB HDF5 metadata blocks, which cover the
   superblock, `/identifier`, the Deconvolved headers, the complete chunk
   B-tree and the PlaneSegmentation `iscell`/`paper_neuron_index`/`id` vectors.
   `meta-plan` resolves the layout offline and asks for any block the walk
   still needs.
3. `meta-plan` re-derives the column-block-0 chunk addresses from the B-tree
   and requires them to equal `chunks.tsv`. Then one exact range is fetched per
   chunk (≤132 KB each). Every 206 response must carry the exact
   `Content-Range` and the pinned DANDI ETag. `inventory` then inflates every
   chunk to exactly 1,024,000 bytes, requires positive activity in each
   session, and records SHA-256 values.
4. `build.sh` (offline) re-runs the self-test, `meta-plan` and `inventory`. It
   then writes the valid rows of column j of the row chunks, j = 0..9, as
   `samples/<id>/ppc_oasis_deconvolved_activity_f64/sub-<subject>_ses-<date>_n<j>.f64`
   and writes `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
5. `verify.sh` re-locates the data by direct HDF5 path and re-walks the chunk
   B-tree. It re-inflates with plain `zlib` and re-derives every column from
   raw 64-bit words (strided memoryview). It re-applies the drop rule from IEEE
   bit patterns and byte-compares every sample. It also checks the index
   fields, min/max from the stored float64, negative counts, duplicates,
   constants, stray files, build stats and the manifest totals.

Drop rule, shared by build and verify: a selected column is kept only if every
value is finite, no value is below −1e-12, and `nonzero_count * 1000 >= frames`.
All-zero (silent) columns and columns with less than 0.1% nonzero frames are
therefore dropped. Drops are counted by reason, and dropped columns are not
replaced.

## Files

- `sessions.tsv`, `chunks.tsv`: pins produced by `scripts/discover.py`
  (author-time, uses curl).
- `scripts/nwb_hdf5.py`: strict standard-library HDF5 reader, a verbatim copy
  of the accepted dandi_001461 recipe's reader (docstring changed).
- `scripts/ppc_deconv.py`: check-metadata / meta-plan / inventory / build.
- `scripts/verify_deconv.py`: independent verifier.
- `scripts/selftest.py`: synthetic NWB-like HDF5 file with a [4500 x 70] f64
  deflate matrix in [2000, 64] chunks (edge chunks padded with a marker value),
  a two-level chunk B-tree, a chunked `paper_neuron_index`, and drop/rejection
  cases.
- `scripts/range_lib.sh`: curl helpers (the only network I/O).

## Novelty and risks

- No local recipe, draft or registry row uses DANDI:002050. The only
  calcium-event family is dandi_001461_openscope_texture_l0_events_f32
  (Allen/AIND, float32, a different pipeline and indicator setup). No 64-bit
  calcium deconvolution or spike-inference family exists locally. The other
  64-bit DANDI families (000013 whisker angle, 000021 spike times, 001851 fly
  kinematics, IBL amplitudes) are dense or sorted regimes.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, build phase): verdict
  STRONG, not redundant, no sibling clones. Nearest: local
  zenodo_calochallenge_showers_f64 (fdist 0.681, d_bf 1.41, c_top3 1.41),
  tr_ood calochallenge_electron_shower_energy_f64 (fdist 0.686, d_bf 0.62),
  cdaweb_msl_rad_l2_let_neutral_histogram_f64 (fdist 0.769). Own best
  bruteforce ratio 13.59 (top op `zl.sparse_num`), production gap −0.53%.
  Fill warning raised (sampled mode share 0.962, the exact-zero value).
- The fill warning is expected (92.5% exact zeros overall).
- Scope is 10 of 692-2,325 cells per session. That is deliberate sizing, about
  194 MB of the 29.6 GB of float64 Deconvolved values (60,495 cells) in the
  dandiset, not the full population. It covers all 39 sessions and all 7 mice.
- The dandiset was published on 2026-11-05. Blob URLs, sizes, etags and the
  version are pinned.
