# EMPIAR-13137 EMPAD 4D-STEM Convergent-Beam Diffraction Frames (Float32)

10,800 native little-endian float32 diffraction frames (128x128) recorded by a
Thermo Fisher EMPAD hybrid pixel-array detector. They come from 4D-STEM
cryo-electron ptychography of vitrified *Thermoplasma acidophilum* 20S
proteasome, [EMPIAR-13137](https://www.ebi.ac.uk/empiar/EMPIAR-13137/),
session1, 2024-10-28.

- Series: `empad_cbed_frame_f32` (primary, `native_numeric`, float32 LE)
- Samples: 10,800 frames, shape `[128, 128]`, 65,536 bytes each, 707,788,800 bytes total
- Download: 36 byte ranges of 19,968,000 bytes (718,848,000 bytes), plus the
  entry JSON, FAQ, directory listings and 18 acquisition XMLs (about 0.3 MB)
- Natural record: one detector frame, i.e. the diffraction pattern at one probe
  position. Frames are never concatenated or tiled.

## Licence

CC0-1.0. The EMPIAR FAQ (<https://www.ebi.ac.uk/empiar/faq>) states: "All data
in EMPIAR is freely and publicly available to the global community under the
CC0 license". `download.sh` fetches the FAQ and fails if that sentence
disappears. The same archive-wide grant backs the accepted
`empiar_10017_falcon_integrated_micrograph_f32`,
`empiar_10318_microed_diffraction_frames_u16`,
`empiar_10511_k2_counting_movie_frames_u8` and the EMPIAR SBF-SEM recipes.
Please cite DOI 10.6019/EMPIAR-13137 (Li T, Li S, Yan Z, Shen Y, Li X).

## Source layout

The `data/session1` imageset ("Diffraction images of T20S proteasome", 222
sets, 32 BIT FLOAT) is described by the depositors as "convergent beam
electron diffraction (CBED) images ... in EMPAD G1 data format (.raw)". Its
listed parameters are: 300 kV, about 3.69 mrad convergence, 1.0-2.0 um defocus,
10.20 A scan step, a 300 x 300 STEM array, and 128 x 128 CBED pixels of
0.005570 1/A.

Each scan directory holds `scan_x300_y300.raw`: 90,000 frames in raster order
(frame index = y*300 + x), 66,560 bytes each, 5,990,400,000 bytes in all. A
frame is 130 rows x 128 columns of little-endian float32:

- rows 0-127: the background-subtracted 128x128 detector frame (emitted)
- row 128: small non-negative integer counts (a per-frame histogram-like block)
- row 129: header words (word 7 = 4095; words 12-15 = 150, 150, 300, 300),
  about 50 uint32-sized counter words (up to ~4.29e9), a few float words, and
  finally `90000, 300, 300, frame_index`

Rows 128-129 are metadata. They are dropped and never counted as primary.
Every frame's trailer must equal `90000, 300, 300, y*300 + x`, which proves
that each range is aligned to whole frames at the expected raster position.

## Selection and homogeneity

**Scans.** `session1/241028_ptycho` has 20 scans. All 18 named
`NN_320kx_S11G5_2700mm_300x300_uf1000nm_3.69mrad` are used: 15, 16, 17, 26,
27, 32, 34, 35, 36, 39, 48, 49, 52, 53, 62, 63, 73 and 74. The two scans named
`NN_450kx_S11G6_...` (01, 06) are excluded. They use gun lens 6 instead of 5,
and their frames carry about 2.5x less total signal (detector sum ~9.5e5
against ~2.4e6, probed mid-scan). That is a different dose regime. The other
session1 days (241029-241031) and session2 (250x250 raster, 12.25 A step) are
not used, to keep one day, one background reference and one raster.

**Acquisition XMLs.** All 18 XMLs are pinned by SHA-256 and checked to share:

- EMPAD software 1.2.2 (2021-08-20)
- one background reference `img_exp_1_frm_0_cnt_10000_0201` (timestamp 1730058097.993552)
- exposure_time 1, post_exposure_time 0
- acquire raster 300x300, scan_size 1.0
- 300 kV, spot 11
- detector at -5 C with 150 V bias
- acquisition date 2024-10-28 (06:56-11:36)

One XML field does not agree: `iom_measurements/nominal_camera_length` reads
0.682 m in 12 scans, 2.68 m in 5 and 0.86 m in 1, while every directory is
named `2700mm`. The `full_scan_field_of_view` readbacks are also inconsistent
with the stated magnification. To test whether the camera length really
differed, I measured one mid-scan frame (frame 45150) per scan. The
bright-field disk's equivalent radius (pixels above 30 % of max) is 17.7-20.9
px in every 320kx scan, regardless of the XML value. A camera-length change
from 0.682 to 2.68 m would have changed it about 4x. Detector sums are
2.37-2.54e6 in all of them. The microscope readbacks in the XML are therefore
treated as stale and are not compared. The diffraction geometry is the same
throughout.

**Specimen coverage.** The annular dark-field images deposited with each scan
(`scan_roi1_sum_annulus_..._ri20_ro50.tif`, 300x300 float32) are uniform in
all 18 scans: row means sit within about 2 % of each other, with no holes or
vacuum regions. Every raster row therefore crosses specimen-bearing ice.

**Frames.** For the k-th selected scan in name order (k = 0..17), two whole
raster rows are taken: y1 = 20 + 7k and y2 = y1 + 150. That gives y in 20..139
and 170..289, staggered between scans. All 300 frames of each row are taken,
600 frames per scan. A raster row is one contiguous byte range of the raw file
(y*19,968,000 .. +19,968,000). Frames within a row overlap strongly, because
the ~1 um-underfocused probe is much wider than the 10.2 A step. Taking two
rows from each of 18 scans spreads the 10,800 frames over 36 independent
specimen lines rather than a few thousand consecutive positions.

The pin table `scripts/empad_ranges.tsv` was produced by `discover.sh`. For
each range it records the XML name and SHA-256, start byte, length, and the
SHA-256 of the range's first frame. Discovery also range-fetched and validated
the last frame of every range.

## Decode and checks

`scripts/empad_frames.py` (pure standard library):

- `build`: reads each frame and copies bytes 0-65,535 (rows 0-127, column
  fastest) verbatim to
  `samples/<id>/empad_cbed_frame_f32/241028_<scan>_y<YYY>_x<XXX>.f32`, then
  writes `index/<id>/samples.jsonl` (standard fields plus `sample_shape`,
  `scan_dir`, `raster_y`, `raster_x`, `frame_index`, min/max/mean/std and
  distinct-value count, computed from the stored float32).
- These per-frame checks are fatal in download, build and verify alike:
  - the trailer equals the frame index; word 129[7] = 4095; row 128 holds
    integral non-negative values
  - detector values are finite, with min > -500 and 200 < max < 1e6 (the
    bright-field disk is present)
  - the detector sum is in 5e5..1e7 and the std is >= 10
  - there are >= 8000 distinct values and <= 5 % integral values
- Duplicate sample payloads are fatal in build and verify.
- `verify` re-decodes every source frame with `struct` (independent of the
  `array` path used by build) and rejects any constant detector row. It
  byte-compares each sample with the source, rebuilds every index field,
  checks that the sample directory equals the index, and checks the manifest
  `sample_count`/`total_size_bytes`.
- `selftest` (run by build.sh) round-trips a synthetic frame and checks that
  wrong-trailer, integer-valued and truncated frames are rejected.

Probe statistics (36 first frames, 36 last frames, 20 mid-scan frames): min
-12 to -20, median 1.4-1.8, p99 about 1,400-1,500, max 2,250-3,860. There are
0-2 integral values per 16,384 and about 15,600 distinct values per frame.

## Download mechanics

`download.sh` uses curl only. It retries directory listings when the EBI
autoindex returns an empty table, which happens intermittently. It requires
every scan's raw file to be exactly 5,990,400,000 bytes by HEAD.

Ranges resume by re-requesting only the missing tail of the range. `curl -C -`
is deliberately not combined with `-r`: curl 7.76 then drops the range end and
streams the rest of the 6 GB file, which was observed while probing. Every
range request must return HTTP 206 and carries `--max-filesize` equal to the
bytes still missing. Transfers are stall-bounded (`--speed-limit 1024
--speed-time 120`), never bounded by a hard `--max-time`. Each completed range
is fully validated before it is moved into place.

## Novelty and nearest families

There is no 4D-STEM, ptychography or pixel-array-detector recipe in
`datasets/`, the registry, the ledger or the downstream mirror (`novelty.py`:
no term hits). Nearest local families:

- `empiar_10318_microed_diffraction_frames_u16`: MicroED Bragg-spot
  diffraction from an integrating/counting camera, 16-bit integers
- `empiar_10017_falcon_integrated_micrograph_f32`: real-space cryo-EM
  micrographs, float32, dense ~7e4-level intensities with shot noise
- `empiar_10511_k2_counting_movie_frames_u8`: sparse electron counts

These frames are a different regime: a bright, sharp-edged disk (~1/7 of the
pixels at ~1e3) on a near-zero, partly negative float noise floor, at native
float32. The dark-field noise could resemble other near-zero float noise
fields, so byte-level novelty must be confirmed by the `zlsim` gate after the
build. I rank this as a new modality (4D-STEM PAD diffraction) within the
broader electron-microscopy domain.

## Caveats

- Adjacent frames in a row are strongly correlated (overlapping probe), by
  design of ptychography. Downstream sampling should not assume independent
  frames.
- The subset covers one acquisition day (18 of 222 session1 scans), 2 rows of
  300 per scan. It is bounded by the 1 GB cap, not exhausted.
- EMPIAR publishes no checksums. Integrity rests on the exact remote size,
  pinned XML hashes, pinned first-frame hashes and the per-frame trailer and
  statistics checks.
