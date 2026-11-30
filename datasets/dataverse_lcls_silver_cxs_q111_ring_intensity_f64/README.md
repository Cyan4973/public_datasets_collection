# LCLS correlated X-ray scattering, silver nanoparticles: per-shot q111 ring intensities (float64)

Single-shot X-ray free-electron-laser (LCLS, SLAC) scattering from a silver
nanoparticle solution. The data come from the correlated X-ray scattering
(CXS, fluctuation scattering) experiment of Mendez, Lane, Ratner and Doniach
(Phil. Trans. R. Soc. B 369, 20130315, 2014). Source: Harvard Dataverse
[doi:10.7910/DVN/23244](https://doi.org/10.7910/DVN/23244), version 2.0
(released 2014-02-06). License: **CC0 1.0**, declared in the version metadata
(`rightsIdentifier: CC0-1.0`, no custom terms); `download.sh` re-checks it.

## Material

- 11 HDF5 files `q111_silver_shots<a>-<b>_0-2PI.hdf5`: ten of 1500 shots
  and one of 496, so 15,496 shots in total. The Dataverse file ids are **not**
  in shot order; `sources.tsv` lists the files by shot range.
- Each file holds one dataset `/data` of shape `(num_shot, 4320)`. Per the
  deposit README, each row is the detector intensity of one shot, interpolated
  onto 4320 pixels around the silver (111) Bragg ring ("Other than the
  interpolation, and some masking, these files are unprocessed").
- `-1` marks pixels that fall in the gaps between detector modules. The gap
  positions move when the detector-to-sample distance changes.
- Probe (ranged GETs of the first ~60 shots of files 0-1499 and
  15000-15495): every probed shot has exactly 519 sentinels (12.0%) and 3801
  distinct full-mantissa valid values. Typical levels are ~27,000 ADU (first
  file) and ~44,000 ADU (last file), with per-shot maxima from 4.4e4 to 3.4e5
  (bright speckle/Bragg spots). No NaN and no negative values other than -1.

## Conversion

`scripts/cxs_h5.py` is a pure-stdlib HDF5 reader for exactly this subset:
superblock v0, an old-style root group whose only link is `data`, and a v1
object header. It asserts a dataspace of `(N, 4320)` with N equal to the rows
implied by the file name, the exact IEEE little-endian binary64 datatype, a v3
contiguous layout with size `N*4320*8`, and no filter pipeline. The data
address comes from the layout message (2144 in the probed files, never
assumed). Row `r` is copied unchanged to
`samples/<id>/lcls_cxs_silver_q111_ring_intensity_f64/shot_<shot_start+r>.f64`
(34,560 bytes, 4320 LE float64).

Shot policy, the same in build and verify:

- **dropped**: any NaN/Inf, fewer than 432 (10%) non-sentinel values, or all
  non-sentinel values identical (a dead or blank shot). The drop list is
  written to `filtered/<id>/build_summary.json`. verify fails if more than 5%
  of shots are dropped.
- **kept but flagged**: `mostly_masked` (more than 50% sentinels) and
  `other_negative` (a negative value that is not exactly -1.0).

Each index row also carries `shot`, `source_file`, `source_file_id`,
`source_row`, `sentinel_count`, `other_negative_count`, and `min`/`max` (over
the stored f64, sentinel included). It also has `valid_min`/`valid_max`
(sentinel excluded), `flags` and `sha256`. The build summary records the
per-shot sentinel-count histogram.

Realized output (build 2026-11-30): all **15,496 shots kept, 0 dropped**,
535,541,760 bytes. The data address is 2144 in all 11 files.

- Sentinel counts per shot fall into blocks of contiguous shots, one per
  detector geometry: 516 (shots 9798-10797), 517, 518 and 519 (most shots),
  and 703-704 (shots 4000-5499 and 9298-9797, 16.3%). No shot is mostly
  masked.
- 47 shots are flagged `other_negative`: 1-4 negative values per shot that
  are not -1.0 (down to -2.3e5). These shots always also carry very bright
  spots (valid max 6.5e4 to 2.1e6 ADU), so the negatives look like overshoot
  from the authors' interpolation next to saturated Bragg spots. They are
  kept unchanged, as published.
- Global stored range: -227,947 to 2,693,003 ADU. No NaN/Inf, no all-zero or
  constant shot.

## Scripts

- `download.sh` fetches the version-2.0 metadata and validates the CC0
  license, the RELEASED state, the 12-file listing and each pinned file's id,
  name, size, MD5 and `restricted=false`. It then fetches the README (883 B,
  documentation only) and the 11 HDF5 files with `curl -L -C -` (stall-based
  speed limit). The redirect to presigned S3 is re-resolved on each attempt,
  so the redirect target is not pinned. Each file is checked for MD5 and HDF5
  layout before its `.part` is renamed. About 535.6 MB in total.
- `build.sh` works from local files only. It runs the parser self-test (on a
  synthetic HDF5 file from `scripts/synth_h5.py`, including chunked,
  big-endian, extra-link and truncated files that must be rejected), then
  emits the samples, the index and the build summary.
- `verify.sh` runs `scripts/verify_cxs.py`, an independent HDF5 walker and
  array-based reimplementation of the shot policy. It byte-compares every
  sample with its source row, rechecks every index field (including exact
  min/max from the stored f64), content uniqueness, the absence of extra or
  missing sample files, and the manifest totals.

## Breadth and caveats

- `zlsim gate` on the full build: **OK** (not redundant, not STRONG).
  The candidate's own trained compressor reaches a ratio of 1.443. The nearest
  family is `binance_ticker_24hr:binance_quote_volume`, at distance 0.106 and
  loss 0.004. Its compressor does almost as well here, so the candidate is
  separated only by the feature distance (the redundancy threshold is 0.05).
  The next families are AEMO dispatch RRP (0.120, loss 0.23), FHI-aims band
  energies (0.127) and EOT20 tide amplitudes (0.131). The value-mode share is
  0.163. An early probe on 91 shots gave the same picture (0.105).
- The values come from the authors' polar interpolation, a pinned published
  product, not raw CSPAD pixels. They are smooth along phi with photon noise
  and bright spots.
- The -1.0 mask makes up about 12% of each shot, so the value-mode share is
  about 0.12, below the fill-warning level.
- One experiment, one ring, one detector: a single homogeneous series. The
  absolute intensity level drifts between runs (about 27k to 44k ADU), but the
  unit and the generation process do not change.
- 15,496 small samples (34.5 KB each) is the natural per-shot boundary. A
  shot is the independent record of CXS analysis.
