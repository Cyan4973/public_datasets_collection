# DANDI:001461 Allen OpenScope Texture: ROI event-detection traces (float32)

Per-ROI inferred calcium-event traces from the Allen Institute OpenScope
"Texture" two-photon mesoscope dandiset
([DANDI:001461 v0.260918.1833](https://dandiarchive.org/dandiset/001461/0.260918.1833),
CC BY 4.0). Each sample is one ROI's complete `event_timeseries` trace for one
imaging session, native little-endian IEEE-754 float32.

## Material

- Source field: `/processing/<area>_<plane>/event_timeseries/data`, an NWB
  `RoiResponseSeries` (unit `a.u.`, conversion 1.0) stored as a contiguous,
  unfiltered `H5T_IEEE_F32LE` `[frames x ROIs]` matrix. Each session has 8
  planes (VISp/VISl/VISal/VISrl at two depths; sub-745909 has VISl_4/VISl_5
  instead of VISrl).
- Generation: AIND multiplane-ophys pipeline event detection. AIND's
  event-detection capsule documents OASIS non-negative deconvolution with an
  estimated sparsity penalty. The NWB says only "no description". The
  candidate id's "l0" comes from the scout's wording; the exact penalty form is
  not stated in the files.
- Regime: sparse and essentially non-negative. 96.56% of all values are exact
  `0.0` (per ROI the nonzero fraction is 0.14% min, 2.1% median, 17.5% max).
  Nonzero values are heavy-tailed, full-mantissa event amplitudes up to 28.27.
  There are also 101,917 tiny negative values (min -2.9e-6, about 0.1% of
  values), which look like deconvolution solver round-off. They are kept
  unchanged, as is every stored bit pattern. The sparsity is the regime itself,
  not padding, so expect the zlsim fill warning (one value >= 80%).
- Excluded sibling quantities: `dff_timeseries`, `neuropil_corrected_timeseries`,
  `neuropil_fluorescence_timeseries`, `raw_timeseries` (dense fluorescence
  regimes already represented locally by dandi_001076's Suite2p F), plus
  segmentation, images, running and stimulus modules.

## Scope (bounded subset)

The full dandiset has 140 NWB files (14 mice, ~1.0-2.0 GB each). The event
matrices of one session take 72-155 MB, so all 14 first sessions would be about
1.6 GB. The recipe takes the **first `*_ophys.nwb` session of each of the
first 4 subjects in subject-id order** (a fixed, content-blind rule, see
`scripts/discover.py`):

| subject | asset | session | frames | planes | ROIs | event bytes |
|---|---|---|---|---|---|---|
| 740066 | a3732e26 | 2024-09-26 | 36,675 | 8 | 577 | 84,645,900 |
| 740067 | 4c744966 | 2024-09-20 | 36,675 | 8 | 576 | 84,499,200 |
| 741824 | f88a3134 | 2024-10-21 | 32,359 | 8 | 719 | 93,064,484 |
| 745909 | a67340e7 | 2024-11-04 | 36,674 | 8 | 819 | 120,144,024 |

That is 2,691 ROI columns and 382,353,608 bytes. The degenerate-ROI drop rule
removed nothing in the realized build (0 all-zero, 0 under 0.1% nonzero,
0 non-finite; see `filtered/<id>/build_stats.json`). The output is therefore
2,691 samples, 95,588,402 values and 382,353,608 bytes, all of which match the
manifest.

## Pipeline

1. `download.sh` runs the synthetic self-test, then fetches and checks the live
   version JSON (license `spdx:CC-BY-4.0`, `dandi:OpenAccess`), the asset
   listing (140 assets) and each pinned asset's JSON (path, size, dandi-etag,
   sha2-256, blob URL). It then range-fetches the pinned 64 KiB HDF5 metadata
   blocks (242 blocks, ~15.9 MB) and resolves the layout offline with
   `texture_events.py meta-plan`, fetching any block the walk still reports
   missing. After that it fetches one exact range per plane (32 ranges,
   382,353,608 bytes). Every 206 response must carry the exact `Content-Range`
   and the pinned DANDI ETag. `inventory` checks each range (size, float32
   decode, not all-zero, has positive events) and records its SHA-256.
   Expected download is about 398.2 MB plus a few hundred KB of JSON.
2. `build.sh` (offline) re-runs the self-test, `meta-plan` and `inventory`. It
   then writes every kept ROI column `values[j::ROIs]` to
   `samples/<id>/aind_roi_event_trace_f32/sub-<subject>_<plane>_roi<j>.f32`
   and writes `index/<id>/samples.jsonl`.
3. `verify.sh` re-locates each plane by direct HDF5 path resolution. It
   re-derives every column from the raw 32-bit words (strided memoryview, no
   float decode), re-applies the drop rule from IEEE bit patterns, and
   byte-compares all samples. It also checks index fields, min/max from the
   stored float32, duplicates, constants, stray files, build stats and the
   manifest totals.

Drop rule, shared by build and verify: a ROI column is kept only if every value
is finite and `nonzero_count * 1000 >= frames`. In other words, all-zero
columns and columns with less than 0.1% nonzero frames are dropped as
degenerate detections, and so is any column holding NaN/Inf. Drops are counted
by reason.

## Files

- `sessions.tsv`, `planes.tsv`: pins produced by `scripts/discover.py`
  (author-time; uses curl).
- `scripts/nwb_hdf5.py`: strict standard-library HDF5 reader (copied from the
  accepted dandi_000021 recipe, plus an F32LE constant).
- `scripts/texture_events.py`: check-metadata / meta-plan / inventory / build.
- `scripts/verify_events.py`: independent verifier.
- `scripts/selftest.py`: synthetic NWB-like HDF5 end-to-end test, including
  rejection cases.
- `scripts/range_lib.sh`: curl helpers (the only network I/O).

## Novelty and risks

- No local recipe, draft or registry row uses DANDI:001461. The nearest local
  families are dandi_001076 (dense raw Suite2p fluorescence, f32) and
  aind_bci_2p_scanimage_trials_i16 (raw imaging frames). This recipe is the
  sparse deconvolved-event regime.
- Strict v2 could pair it with other sparse non-negative f32 families (for
  example precipitation or burned-area grids).
- Scope is 4 of 14 mice (one session each). That is deliberate sizing, since
  downstream subsamples about 100 MB; it is not the full population.
