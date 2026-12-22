# DANDI:000718 raw UCLA Miniscope V4 one-photon calcium-imaging frames (uint8)

Raw head-mounted miniscope movies from the Cai lab dataset "Offline ensemble
co-reactivation links memories across days" (Zaki et al.;
[DANDI:000718 v0.261122.2159](https://dandiarchive.org/dandiset/000718/0.261122.2159),
CC BY 4.0, DOI 10.48324/dandi.000718/0.261122.2159). Each pixel is an 8-bit
intensity value of the deposited NWB `OnePhotonSeries`, recorded by a UCLA Miniscope V4 (BNO, gain 3.5, 30 fps, 608x608 px) imaging
GCaMP fluorescence in mouse hippocampal CA1 through a GRIN lens. Each sample is
one pinned contiguous block of 162 frames (5.4 s) of one session, stored as
native uint8 in frame-major `[162, 608, 608]` order, byte-for-byte as in the
NWB file.

## Material

- Source field: `/acquisition/OnePhotonSeries/data`, a core NWB
  `OnePhotonSeries` ("Imaging data from Miniscope.", unit `n.a.`,
  conversion 1.0, offset 0.0). It is stored as `H5T_STD_U8LE [T, 608, 608]` in
  `[27, 608, 608]` chunks (27 whole frames each) with deflate level 4 and no
  shuffle.
- Device (`/general/devices/Microscope`, ndx-miniscope `Miniscope`): every
  kept file must carry `deviceType = Miniscope_V4_BNO`, `gain = '3.5'`,
  `frameRate = '30FPS'`, `compression = 'FFV1'` and `framesPerFile = 1000`.
  The acquisition software wrote lossless FFV1 AVI files of 1,000 frames, which
  were converted into the NWB series. The stored values are not unmodified
  sensor digital numbers: a fixed level mapping happened between the sensor and
  the NWB file (see Regime). `led0` (excitation LED power)
  is 12 for mouse Ca-EEG2-1 and 1 for mouse Ca-EEG3-4. It is recorded per
  sample.
- Regime: a vignetted circular field with dark corners, neuropil background,
  flickering somata, and sensor noise. The stored values carry a fixed upstream
  level expansion. 35 codes are never used (7, 14, ..., 70, 78, ..., 141, 149,
  ..., 212, 220, ..., 248: a gap every 7-8 codes), the same set in all 11
  sessions, so the data occupy about 221 levels spread over 0-255 (scale
  roughly 255/220). The expansion was applied before deposit, in the Miniscope
  acquisition software or the NWB conversion. The independent Minian V3 data
  showed the same signature (see `attempts/`). Values pile up at both ends
  where the range was clipped. At 0 this happens in the LED-1 mouse's
  vignetted corners, where count(0) is 1.4-2.7x count(1). At 255 it happens in
  the LED-12 mouse: FC `c2ca0ae4` has 2,768 pixels at 255 versus 100-170 at
  each of 251-254. The recipe copies the stored bytes unchanged and does not
  undo the expansion.
  Author-time probe of chunk 100 in all 11 sessions: order-0 entropy
  6.6-6.8 bits, mean 51-65 DN, max 151-255, mode share ≤ 4%. The LED-12 mouse
  is a little brighter (mean 57-65 vs 51-58) and has a clipped pile-up at 255. It
  is the same quantity on the same sensor.

## Scope (all 11 OnePhotonSeries sessions, one block each)

| # | subject | session | frames | led0 |
|---|---|---|---|---|
| 1 | Ca-EEG2-1 | FC | 8,161 | 12 |
| 2 | Ca-EEG2-1 | NeutralExposure | 17,770 | 12 |
| 3 | Ca-EEG2-1 | OfflineDay2Session1 | 17,868 | 12 |
| 4 | Ca-EEG2-1 | Recall1 | 8,935 | 12 |
| 5 | Ca-EEG3-4 | FC | 8,161 | 1 |
| 6 | Ca-EEG3-4 | NeutralExposure | 17,871 | 1 |
| 7 | Ca-EEG3-4 | OfflineDay1Session1 | 17,876 | 1 |
| 8 | Ca-EEG3-4 | OfflineDay2Session1 | 17,876 | 1 |
| 9 | Ca-EEG3-4 | Recall1 | 8,935 | 1 |
| 10 | Ca-EEG3-4 | Recall2 | 8,934 | 1 |
| 11 | Ca-EEG3-4 | Recall3 | 8,935 | 1 |

The dandiset has 12 NWB files. The 12th, `sub-Ca-EEG2-1_ses-Week.nwb`, holds
only telemetry (`ActivitySignal`, `EEGSignal`, `EMGSignal`,
`TemperatureSignal`; device "HD-X02, Data Science International") and no
OnePhotonSeries. It fails the structural walk and is excluded. **11 samples
is the whole natural population** of this 2-animal source. That is below the
soft ~20-sample guideline, and no further sessions exist.

**Block rule (fixed before looking at any frame content, identical for every
session):** whole HDF5 chunks 100..105, i.e. frames 2700-2861 (90.0-95.4 s
into the movie). The rule takes whole chunk rows in stored order, so there is
no cropping or re-tiling. It starts 90 s in to stay clear of the recording
start, and every session has at least 302 full chunks. A whole session is
3.0-6.6 GB raw (about 50 GB for all 11), so the 1 GB cap requires a bounded
excerpt. Following the dandi_000559 MoSeq precedent, each sample is one
contiguous excerpt of one session. Sessions are never concatenated.

Expected output: 11 × 59,885,568 bytes = 658,741,248 bytes (uint8 values).
Download: 140 metadata blocks (9,179,840 bytes), 66 chunk ranges (458,123,775
bytes) and about 0.1 MB of JSON, so about 467.4 MB in total.

## Pipeline

1. `download.sh` runs the synthetic self-test. It then fetches and checks the
   live version JSON (license `spdx:CC-BY-4.0`, `dandi:OpenAccess`, 20 files)
   and each pinned asset's version-scoped JSON (path, size, dandi-etag,
   sha2-256, access, API download URL).
2. It range-fetches the pinned 64 KiB HDF5 metadata blocks. Every request goes
   to `https://api.dandiarchive.org/api/assets/<id>/download/` with `curl -L`,
   so the expiring presigned S3 URL is re-resolved on every call. `meta-plan`
   walks superblock → `/identifier` → `/general/devices/Microscope` →
   `/acquisition/OnePhotonSeries/data`. It then does a **full** walk of the v1
   chunk B-tree, requiring all ceil(T/27) chunks, no overlaps and zero filter
   masks, and asks for any block still missing.
3. `meta-plan` requires the addresses and sizes of chunks 100-105 to equal
   `chunks.tsv`, then writes `chunk_ranges.tsv`. Every range must return 206
   with the exact `Content-Range` and the pinned ETag.
4. `inventory` inflates each chunk to exactly 9,980,928 bytes. It checks the
   pinned SHA-256 of the compressed chunk, rejects constant chunks, and writes
   `inventory.tsv`.
5. `build.sh` re-runs `meta-plan` and `inventory` offline. It concatenates the
   six inflated chunks of each session (whole frames, so concatenation is
   frame order), applies the fatal degeneracy rule (≥ 32 distinct values, no
   constant frame), and writes
   `samples/<id>/miniscope_v4_onephoton_raw_frames_u8/sub-<subject>_ses-<session>_<asset8>.u8`
   plus `index/<id>/samples.jsonl`. Each index row carries the shape, subject,
   session, NWB identifier, led0, session frames, frame range, chunk indices,
   distinct values, zero and saturated counts, min, max, mean and sha256.
6. `verify.sh` (`scripts/verify_frames.py`, which does not import the build
   module) re-inflates every chunk with plain `zlib.decompress` and rebuilds
   the frames with an independent per-frame copy. It byte-compares each
   sample and checks every index field, chunk sizes and SHA-256, the block
   rule, the degeneracy rule, duplicates, stray files, that both subjects are
   present, and the manifest totals.

Files: `sessions.tsv` and `chunks.tsv` (pins, from `scripts/discover.py`);
`scripts/nwb_hdf5.py` (the reader from the accepted DANDI recipes, verbatim
apart from its docstring); `scripts/miniscope.py`; `scripts/verify_frames.py`;
`scripts/selftest.py` (synthetic HDF5 built byte by byte, with shuffled chunk
order, a multi-leaf chunk B-tree, an edge chunk and 11 corrupted variants);
`scripts/range_lib.sh`.

## Pin provenance and the LINDI cross-check

`scripts/discover.py` walked every NWB file's HDF5 metadata with the
standard-library reader, using range GETs only. It then fetched the
third-party LINDI index of each asset (`lindi.neurosift.org`) and required
LINDI's chunk count and the `[offset, size]` of all 66 block chunks to equal
the B-tree walk. All agreed. The recipe itself never relies on LINDI. In the
compressed-chunk SHA-256 column of `chunks.tsv`, the 11 chunk-100 values were
pinned from the author-time gate probe. The other 55 were filled in the build
phase from the first driver download's `inventory.tsv`, after checking that the
11 pre-pinned values and all 66 stored sizes matched. All 66 are now pinned.
`inventory` and `verify` enforce every value, and `verify` fails if any chunk
is still unpinned.

## Notes for review

- Novelty: no local recipe covers miniscope or one-photon calcium-imaging
  movies. `zenodo_minian_miniscope_v3_ca1_frames_u8` was rejected as a Strict
  v2 clone of `zenodo_nordif_ebsd_kikuchi_patterns_u8` (decimated and
  stretched Minian demo V3 movies, fdist ~0.047). Its retry condition asks for
  raw, full-rate, unstretched V3/V4 sessions under a permissive licence that
  pass the gate as OK or STRONG. This recipe is that source.
- Author-time Strict v2 probe, run on one real chunk (chunk 100, 27 frames)
  of every session, grouped by mouse:
  - LED-12 mouse (4 sessions): verdict OK. Nearest neighbour is
    `tr_train:cov_hillshade` (fdist 0.243, d_bf 0.18), then the RSTN SRS
    bands (0.246-0.257) and remoscope (0.259). best_bf 1.86, gap −4.9%.
  - LED-1 mouse (7 sessions): verdict OK. Nearest neighbour is
    `local:noaa_rstn_sagamore_hill_srs_spectra_u8:srs_band_a` (fdist 0.270),
    then remoscope (0.281). best_bf 1.93, gap −5.0%.
  - EBSD Kikuchi patterns are not among the nearest neighbours of either
    mouse.
- Per-mouse Strict v2 feature distances on the built samples (computed by the
  acceptance judge with `strict_v2.extract_v2_vector` against the 743-entry
  8-bit library):
  - LED-12 mouse (4 samples): nearest `tr_train:cov_hillshade`, fdist 0.242;
    EBSD Kikuchi 0.279.
  - LED-1 mouse (7 samples): nearest local SRS band A, fdist 0.266; EBSD
    0.313.
  - Pooled: 0.264, which matches the driver gate.
- Build-phase Strict v2 gate on the 11 built samples, run as one pooled
  family: verdict **OK**, with no redundant series, fill warnings or
  interleave warnings. best_bf 1.935 (`zl.tokenize_numeric_sorted`), gap
  −4.95%, mode share 2.1%. The nearest neighbours are the RSTN SRS band A
  (local fdist 0.264 and tr_ood 0.274), remoscope brightfield (0.275) and SRS
  band B (0.279). The EBSD Kikuchi families come next at fdist 0.305, both
  `tr_ood` and local. Their codec profile is very close (d_bf 0.003-0.024,
  c_top3 0.06-0.08), but the feature distance is twice the 0.15 clone
  threshold. The rejected Minian V3 demo was at fdist about 0.047.
- Per-session sample size is 59.9 MB, and total output is 659 MB, under the
  1 GB cap. The block length (6 chunks) is the same for every session.
