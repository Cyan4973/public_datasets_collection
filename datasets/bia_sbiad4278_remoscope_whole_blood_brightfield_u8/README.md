# S-BIAD4278 Remoscope label-free whole-blood brightfield frames (uint8)

Raw 8-bit camera frames from the CZ Biohub **Remoscope**, a label-free imaging
cytometer. It images a flowing monolayer of unstained human EDTA whole blood
in transmitted 405 nm (near-UV) LED light. Haemoglobin absorbs strongly in
the Soret band, so red cells show as dark discs (about 40-80 DN) on a bright
plasma background (about 210-230 DN). Leukocytes and platelets have weaker
contrast.

- Source: EMBL-EBI BioImage Archive study
  [S-BIAD4278](https://www.ebi.ac.uk/biostudies/bioimages/studies/S-BIAD4278),
  DOI 10.6019/S-BIAD4278, released 2026-10-30.
- License: CC BY 4.0. This is the `License` attribute of the BioStudies
  study record. `download.sh` checks for it on every run.
- Scope: all 136 experiment image stores of the study, one frame from each.
  That gives 136 samples of 772x1032 uint8, 108,351,744 bytes in total.

## Source layout

Each experiment `<exp>` (one blood-sample run) has
`data/<exp>/<exp>_images.zarr.zip`, which holds a zarr v2 array in a ZIP64
zip store and is 6.9-15.9 GB in size. All of its members are STORED
(method 0):

- `.zarray`: dtype `|u1`, compressor and filters null, chunks
  `[772,1032,1]`, order C, fill_value 0, declared shape `[772,1032,N]`;
- `0.0.<k>`: one 796,704-byte chunk, i.e. one camera frame, per present
  frame index.

Some stores declare N = 20000 but hold fewer chunks. For example, 0129 holds
8698 chunks (0..8697). For that reason the chunk inventory is always counted
from the central directory and never from `.zarray`. Of the 136 stores, 131
hold 20000 chunks. The other five hold 18777 (0001), 16904 (0032),
17748 (0100), 14689 (0125) and 8698 (0129).

## Recipe

`download.sh` reads the stores with HTTP range requests only. It never
fetches a whole store; together the stores total 2.1 TB. For each store it
fetches:

1. the last 4096 bytes, which hold the classic EOCD, the ZIP64 locator and
   the ZIP64 EOCD. The entry count and the central-directory offset and size
   must equal `stores_pinned.tsv`;
2. the exact central directory, 0.5-1.3 MB. It is parsed together with the
   ZIP64 extra field (0x0001), because local-header offsets go above 4 GiB;
3. the `.zarray` member, whose metadata is asserted as listed above;
4. the local header and payload of the **middle present chunk**. This is
   `sorted(present)[n//2]`, and its index is pinned per store. The local
   header is parsed with its own name and extra lengths, because the local
   extra field can differ from the central one. The name, method 0, the
   sizes and the CRC-32 must match the central directory, and the payload
   CRC-32 is recomputed. A frame is degenerate if it has fewer than 50
   distinct values, a value range below 64, or one value covering more than
   50 % of its pixels. A degenerate frame is skipped in favour of the
   deterministic fallbacks n//2+1, n//2-1, n//2+2, and so on;
5. a 4 KiB head and one to three 256 KiB windows of
   `<exp>_image_metadata.csv`, which hold the telemetry row of the selected
   frame (`im_counter` = chunk index). Its `led_pwm_val` and `mean_pixel_val`
   go into the sample index and `filtered/.../frame_stats.tsv` to document
   the exposure regime. Telemetry is provenance only and is never emitted.

`build.sh` re-parses each downloaded member from local files, re-checks the
CRC and the frame acceptance rule, and writes the 796,704 payload bytes
unchanged as `samples/<id>/remoscope_frame_u8/<exp>_chunk<k>.bin`: 772 rows
of 1032 pixels, row-major. It also writes `index/<id>/samples.jsonl` and
reports the per-sample mean DN, the spread of the LED PWM values, and any
mean-DN outliers beyond 5 robust sigma.

`verify.sh` re-implements the central-directory walk and the local-header
strip independently of the build. It byte-compares every sample with the
re-extracted chunk, recomputes CRC-32, SHA-256 and the statistics, and checks
the index fields, that the sample directory equals the index, and the
manifest totals. `frames_pinned.tsv` (experiment, chunk, SHA-256), written
from the first verified build on 2026-11-30, pins the 136 realized frames.
download.sh (`check-member --frame-pins`), build and verify all enforce it, so
a re-upload is detected.

Realized download (2026-11-30): 285,087,490 bytes in 1381 s. That is mostly
174.6 MB of central directories and about 108.5 MB of chunk members; the rest
is telemetry windows, tails, `.zarray` members and metadata. No fallback
candidate was needed, and every telemetry row was found.

## What is not collected

The per-sample clinical and demographic CSV, the class labels, the
segmentation masks and the region-properties parquet files are never
downloaded or emitted. `acquisition_filelist.json` contains per-store class
labels and non-identifiable sample IDs. It is used only to validate the store
inventory and is not emitted.

## Homogeneity and caveats

- All samples come from one instrument class, one specimen type (unstained
  EDTA whole blood), one frame geometry and one acquisition protocol. The
  clinical classes are annotations of the donors, not imaging regimes, and
  are not used for selection.
- The 136 runs come from 51 donors, so several runs share a donor. Each run
  is a separate flow-cell acquisition, so the frames are different images.
- The LED PWM value is adjusted by closed-loop brightness control during a
  run: 0.565 at frame 0 and 0.591 at frame 10000 for 0002. The telemetry
  `mean_pixel_val` (about 225) tracks the background level, not the full-frame
  mean. Realized values over the 136 frames:
  - frame mean DN: min 76.5, median 112.3, max 184.8, MAD 9.8; no outliers
    beyond 5 robust sigma. The mean mainly tracks cell density: sparser
    frames are brighter. The brightest frame is 0022 (184.8), the darkest
    0028 (76.5).
  - telemetry `mean_pixel_val` (background): 10th-90th percentile about
    219-228.
  - `led_pwm_val` falls into two groups: 44 runs at about 0.18-0.19 (odd and
    even experiments interleaved in 0038-0122, probably a second instrument
    or LED) and the rest at about 0.55-0.66. The closed-loop control brings
    the background to the same level (about 220-228 DN) in both groups. Frame
    statistics overlap between the groups (for example 0122 at PWM 0.18 has
    mean 114.0), so this is one regime in the recorded domain. Frames are
    not split or dropped by PWM.
- Nearest local 8-bit microscopy families: `bbbc030_cho_dic_images_u8` (DIC
  relief), `bbbc007_fluorescence_u8` (dark background, sparse bright nuclei)
  and `zenodo_offaxis_dhm_holograms_u8` (fringe carriers). None of them is a
  dense transmitted-light absorption image with a bimodal cell/background
  histogram. Whether the material is far enough from them is decided by the
  zlsim gate.
