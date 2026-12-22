# leeds_molecular_crystal_4dstem_merlin_counts_u8

Native **uint8 electron-counting nanobeam diffraction patterns** from scanning
electron diffraction (4D-STEM) maps of beam-sensitive organic molecular
crystals, from the University of Leeds deposit
*Molecular Crystals 4D-STEM Dataset for Microscopic Dislocation Analysis*
(Pham, Koniuch, Wynne, Brown, Collins 2024, doi:10.5518/1589, CC BY 4.0).

- Instrument: JEOL ARM300CF (ePSIC, Diamond Light Source), nanobeam mode
  (0.8 mrad, ~1 pA, 1 ms per probe position), 4-chip Quantum Detectors
  Merlin/Medipix hybrid-pixel counting detector. Operated at 300 kV; the
  README says selected samples were recorded at 200 kV (identified only in the
  paper's figure captions; the per-scan beam energy sits in HyperSpy metadata
  written at the *end* of each HDF5 file, which a prefix does not reach, so it
  is not recorded per sample).
- Stored representation: HyperSpy 0.11 / pyxem `electron_diffraction` signal,
  `/Experiments/__unnamed__/data`, uint8 `(nav_y, nav_x, det_y, det_x) =
  (255, 255, 257, 257)`, 2x2-binned by the authors (`*_binned2.hdf5`), chunked
  `(2, 4, 257, 257)` with a version-1 B-tree index and shuffle + deflate.
- Values: counts 0..252 (2x2 sum of 6-bit counters), ~92-97% zeros, a bright
  direct-beam disk, sparse Bragg spots, a saturation spike at 252, and the
  detector's cross-shaped readout gap exactly at binned row/column 128.

## Output

One series, `diffraction_counts_u8`: **one sample per probe position**
(natural record `4d_stem_diffraction_frame`, as in
`empiar_13137_empad_ptychography_diffraction_f32`), each a raw 257x257 uint8
pattern (66,049 bytes, det_y slow, det_x fast), named
`<scan_id>_y<nav_y>_x<nav_x>.u8`.

Selection (bounded subset: a whole scan is 65,025 patterns = 4.3 GB raw, and
the 16 members are 4.48 GB compressed): for each of the 16 specimen
scans, every probe position of the two complete raster lines nav_y = 32 and 33
(= one HDF5 chunk-row, 510 patterns). 16 x 510 = **8,160 samples,
538,959,840 bytes**.

| specimen | scans | sessions |
|---|---|---|
| anthracene | 5 | Mg30157 (4), Mg31872 (1) |
| p-terphenyl | 9 | Mg30157 (3), Mg30160 (2), Mg31258 (4) |
| leaf wax | 2 | 2021-07-22 |

Excluded, with reasons:

- **theophylline (5 scans)**: the stored patterns are geometrically
  resampled. In all five, no detector row/column is entirely zero across the
  middle of the pattern (the cross gap is no longer axis-aligned), and there
  are zero-filled borders (~22 columns on the left, ~18 rows at the bottom),
  i.e. the patterns were rotated/shifted (the README mentions rotating
  patterns to calibrate the scan/diffraction rotation). The other 16 scans
  show an exactly-zero gap at row/column 128 in every probed frame. Keeping
  only the native geometry keeps one representation.
- Au cross-grating and MoO3 calibration zips: strong inorganic diffraction, a
  different specimen regime.
- TIFF dose series: a different microscope (Titan, parallel-beam TEM) and
  mode.

## How the download stays small (prefix ranges)

The zips are 0.37-2.86 GB, and each HDF5 file is a single deflate member, so
an HDF5 file can only be read from its start. HyperSpy/h5py wrote the chunks
in raster order, with the chunk-index B-tree **leaf nodes interleaved between
the chunks and linked by sibling pointers**. The root's children sit later in
the file, but the leftmost leaf and the chain up to an early chunk-row lie
inside a prefix. So `download.sh`:

1. fetches the README (sha256-pinned) and the landing page (license grep);
2. range-fetches the last 64 KiB of each of the 3 zips and checks the central
   directory against `sources.tsv` (names, offsets, sizes, CRC-32);
3. for each member, range-fetches `[local_header_offset, +N)`, with N
   starting at 15% of the member + 4 MiB and growing by max(8 MiB, 3%)
   until `scripts/prefix.py probe` confirms that the inflated prefix holds the
   dataset header and the leaf chain through chunk-row nav_y=32, and that all
   64 target chunks inflate to exactly 528,392 bytes. Each block must return
   a `Content-Range` with the pinned zip total and the exact length. A
   sidecar JSON records the prefix length, sha256 and chunk table. The
   `prefix_bytes` / `prefix_sha256` columns of `sources.tsv` pin the
   lengths and sha256 of the first driver run (2026-12-22). Re-runs fetch
   exactly those ranges and reject any digest change.

Realized transfer (2026-12-22 driver run, 50 s): 738,654,573 bytes of
member prefixes (16.5% of the 4.48 GB of the 16 members; 23.8-81.9 MB
each), 738,972,012 bytes on disk including the README, landing page and zip
tails, against a 5 GB cap. The script aborts above 3.5 GB.

Probe facts (2026-12-22): every one of the 21 specimen members (theophylline
included) has the same object layout (dataset object header at 12,384 or
12,504, B-tree root immediately before the first chunk) and filters
`[shuffle, deflate]`. The `__unnamed__` group's local-heap name segment was
relocated to the end of the file by h5py, so the dataset is identified
structurally: it is the unique in-prefix child with a dataspace and a chunked
layout, checked for exact shape, dtype, chunk dims and filters.

## Scripts

- `scripts/l4d.py`: zip CD/local header, prefix-tolerant HDF5 reader
  (superblock v0, v1 object headers, symbol-table groups, layout v3, v1
  B-tree leaves), the leaf-chain locator (build) and the signature-scan
  locator (verify), chunk decode and row assembly.
- `scripts/prefix.py`: download-side validation (cdcheck / probe /
  finalize / check).
- `scripts/build.py`: writes the samples, `samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `scripts/verify.py`: independent re-derivation (different chunk locator,
  plain `zlib.decompress`, its own assembly), byte comparison of every
  sample, per-pattern invariants (max <= 252, non-constant, zero cross gap),
  per-scan zero fraction in (0.5, 0.995) and >= 32 distinct values, no
  duplicates, floors and manifest totals.
- `scripts/selftest.py` (run by build.sh): a synthetic leaf chain with
  out-of-order leaves, decoy signatures, a mask-skipped deflate chunk and a
  padded last chunk, plus a real-zipfile prefix inflate.

## Questionable points

- 16 scans is the whole native-geometry specimen population of the deposit.
  The samples are individual patterns, so the sample count is 8,160.
- Strict v2 neighbours to watch: `empiar_10511_k2_counting_movie_frames_u8`
  (sparse imaging-mode K2 counts) and `zenodo_astar_niti_sped_patterns_u8`
  (CCD-imaged precession patterns, 144x144).
- 200 kV vs 300 kV scans cannot be told apart from the prefix. Count
  statistics (0..252, same detector and dwell) are common to both.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-22): verdict OK,
  no redundant series. The nearest neighbour is
  `noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8` (fdist 0.39, d_bf 0.33);
  the K2 and SPED families are not among the nearest. The best depth-3 ratio
  is 22.6 (top op `zl.sparse_num`), and the production gap is -6.1%. There is a
  fill warning: in the sampled patterns, mode_share (the share of zeros) is
  0.989. Per scan, the zero fraction ranges from 0.884 to 0.979. That is
  inherent to sparse electron-counting diffraction, not padding.
