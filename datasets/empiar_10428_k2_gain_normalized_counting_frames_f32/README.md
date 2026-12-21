# EMPIAR-10428 Cryo-EM Gatan K2 Counting-Mode Gain-Normalized Movie Frames Float32

This recipe collects 17 dose-fractionated cryo-EM movie frames. Each is a
3838x3710 raster of gain-normalized per-pixel electron counts in native
little-endian float32. The source is EMPIAR-10428 (GluD1 orphan delta receptor;
Burada, Vinnakota & Kumar, Nat Struct Mol Biol 2020, DOI 10.6019/EMPIAR-10428;
map EMD-0774, model PDB 6KSS).

The entry deposits raw movies recorded on a Gatan K2 Summit in counting mode:
40 frames per movie, 1.067 A per pixel, 40.38 e/A^2 total exposure. Gatan
DigitalMicrograph GMS 2.33 applied the gain reference while writing, so every
movie is an MRC mode-2 (float32) stack rather than integer counts.

## Licence

The EMPIAR FAQ (<https://www.ebi.ac.uk/empiar/faq>) states: "All data in EMPIAR
is freely and publicly available to the global community under the CC0
license". `download.sh` fetches the FAQ and fails if that sentence disappears.
The accepted `empiar_10511_*`, `empiar_10017_*`, `empiar_13137_*` and other
EMPIAR recipes rest on the same statement.

## What is collected

- **Which movies.** The `data/` autoindex lists 3119 `FoilHole_*.mrc` movies
  (the API metadata says 3938). The recipe takes 17 movies at the bin centres
  of 17 equal bins over the name-sorted list (listing indices
  `floor((2s+1)*3119/34)`: 91, 275, 458, ..., 3027). If a bin centre falls in
  the dead-sector window (see below), it takes the nearest movie outside the
  window in name order instead, ties going to the lower index. This moved slot
  12 from 2293 to 2154 and slot 13 from 2476 to 2485. They span 2018-11-12 20:35
  to 2018-11-15 10:30 and all three EPU acquisition templates. The movies are
  pinned in `scripts/k2_movies.tsv`, with file size, header SHA-256 and the
  SHA-256 of the first 64 KiB of the frame.
- **Dead-sector window (excluded).** For part of the session one 512-column
  readout block of the K2 (columns 1023-1534) reads out constant in every pixel.
  The first full download caught it with the constant-column guard: 512 constant
  columns in the slot-12 bin-centre movie. 68-row prefix probes of frame z = 20,
  bisected in acquisition order, bound the window to 2018-11-15 02:01 (EPU serial
  9337) through 08:48 (serial 9756), which is 342 movies. 01:58 (serial 9336) is
  clean, and the next movie after an acquisition gap, 10:30 (serial 9812), is
  clean again. The window was located by bisection, so the endpoints are probed
  but not every movie in between. The selection rule excludes the whole window
  by name, and every fetched frame must still pass the 37-constant-column guard.
- **Which frame.** Every movie contributes the same section, z = 20 (0-based;
  the 21st of 40 frames, mid-exposure). Every sample therefore sits at the same
  dose position, and the samples come from 17 independent exposures.
- **Sample layout.** One sample per frame: 3710 rows x 3838 columns of float32,
  row-major as stored (x fastest). That is 14,238,980 values and 56,955,920
  bytes per sample, 968,250,640 bytes in total. 17 is the most whole frames
  that fit under the 1 GB primary cap; frames are not tiled or cropped.
- **Download.** Per movie, two HTTP range requests: the 1024-byte header and the
  56,955,920-byte frame. That is 968,268,048 bytes, plus the EMPIAR entry JSON
  and the FAQ page. Whole movies (2.28 GB each) are never fetched.

## The numbers

Each value is (integer electron count) x (that pixel's gain factor, close to
1). From a 1 MiB prefix of frame 20 of the first movie and the 64 KiB prefixes
of the 17 pinned frames (2026-12-20 probes):

- 50-62 % of values are exactly 0.0 (prefix zero fractions 0.504-0.622);
- no value is negative, and every nonzero value is non-integer;
- nonzero values cluster near multiples of the gain factor. In the 1 MiB
  prefix, rounded to the nearest 0.5: 1.0 has 86,038 values, 2.0 26,069,
  3.0 5,459, 4.0 871, 5.0 120, with only a few hundred values in between;
- value cardinality is low: 2,935 distinct float32 values among 262,144. The
  most common nonzero values (1.0062, 1.0090, 1.0143, ...) each occur about
  380 times, because one fixed gain map multiplies small integers;
- float32 exponents are concentrated. 0 (the zeros), 126, 127 and 128 cover
  99.72 % of values, and 129 takes the share above 99.99 %;
- header DMAX is 31.25-51.83 (never an integer) and DMEAN 0.53-0.68 e/pixel.
  The value 31.2530 recurs in several headers, probably one bright pixel's gain
  factor times a fixed count.

`build.sh` records the full per-frame statistics in
`filtered/<id>/ingest_stats.json`: zero fraction, distinct values, histogram
entropy, shares by nearest integer level, and zlib-1 ratio.

Realized over the 17 full frames (build of 2026-12-20):

- zero fraction 50.17-57.09 %, which is also the modal fraction (0.0 is always
  the modal value);
- 100 % of nonzero values are non-integer, and none is negative;
- 9,395-10,244 distinct float32 values per frame of 14,238,980 pixels;
- histogram entropy has a median of 5.63 bits per value;
- frame mean 0.565-0.694, and the global range is 0 to 35.7448;
- zlib level 1 ratio 0.306-0.339 (median 0.327);
- no constant rows or columns in any frame, and all 17 payloads are unique.

**Strict v2 note.** The mantissas of nonzero values are effectively random per
pixel (gain products), so nonzero bytes look noisy. The stream structure is
the exact-zero mass of about 55 %, the positive-only count quantization and
the low cardinality shared across frames, since every movie uses the same gain
map. This is not proven to separate from every dense noisy-float family. The
nearest local families are:

- `empiar_10511_k2_counting_movie_frames_u8`: the same detector type but raw,
  unnormalized integer counts at 8 bits (GMS 3.23, another deposition). The
  float field here is a different numeric regime: non-integer, with a
  per-pixel multiplicative factor.
- `empiar_10017_falcon_integrated_micrograph_f32`: a dense, integrating-detector
  frame average with no zero mass.
- `empiar_13137_empad_ptychography_diffraction_f32`: calibrated EMPAD
  diffraction, continuous noise around 0 including negatives.
- `empiar_13527_falcon4i_eer_electron_event_index_u32`: event indices, not a
  raster.

No accepted recipe or registry row uses EMPIAR-10428.

## Decode

Each movie is an MRC file written by Gatan DigitalMicrograph (label
`Digital Micrograph(TM), GMS v 2.33`). Its header holds:

- NX/NY/NZ = 3838/3710/40 and MODE 2;
- NSYMBT = 0, so there is no extended header;
- MAPC/MAPR/MAPS = 1/2/3, so x is the fastest axis;
- the `MAP ` tag and a little-endian machine stamp;
- DMIN = 0 and a non-integer DMAX.

Section k therefore starts at byte `1024 + k*56,955,920`. Frame 20 occupies
bytes 1,139,119,424-1,196,075,343, and the file size is exactly 2,278,237,824.
The parser (`scripts/k2_gain_frames.py`, pure standard library) checks every
header field listed in `manifest.toml`. It then reads the frame with
`array('f')`, which is byte-swapped only on big-endian hosts, validates it, and
copies the bytes unchanged. GMS seems to compute the header statistics from a
single frame (for the GMS 3.23 movies of EMPIAR-10511 it was frame 0), so frame
means are compared with DMEAN loosely (35 %) and never with DMIN/DMAX.

## Pins and validation

`discover.sh` is metadata-only (about 2.1 MB). It parses the listing, selects
the 17 movies by the rule above (it fails if the listing no longer holds
exactly 342 dead-window movies or no longer reproduces the pinned indices), and records the HEAD Content-Length, the header SHA-256
and the frame-prefix SHA-256 for each. It was run on 2026-12-20 with
`DATA_DIR` under `/tmp`. The EBI autoindex is served by several backends: one
fetch listed a 2.28 GB movie as `4.0K`, and the next fetch listed it as
`2.1G`. Listed sizes are therefore only reported, and exact sizes are enforced
through HEAD and Content-Range.

`download.sh` handles the transfer and validation:

- **Range requests.** Each range resumes from the bytes already on disk and is
  stall-bounded (`--speed-limit 1024 --speed-time 120`, never `--max-time`).
  It retries up to 16 times on top of curl's own `--retry 10`, because the
  proxy path to `ftp.ebi.ac.uk` often returns 503. A chunk is kept only if it
  is a 206 with Content-Range `bytes FROM-END/2278237824`. `--max-filesize`
  stops a server that ignores `Range` from streaming a whole movie.
- **Header checks.** Each header must match its pinned SHA-256 and pass the
  structural checks.
- **Frame checks.** Each frame must have the exact length and match its prefix
  pin. Then:
  - no NaN, Inf or negative zero;
  - minimum >= 0 and maximum <= 1000;
  - at least 256 distinct values;
  - zero fraction 0.3-0.8;
  - at least 95 % of nonzero values non-integer, which confirms gain
    normalization;
  - mean 0.3-1.5 and within 35 % of the header DMEAN;
  - modal value covering at most 85 % of pixels;
  - at most 37 constant rows or columns;
  - unique payload.
- **Whole-frame pins.** `pin-frames` recorded whole-frame SHA-256 pins for
  all 17 frames from the first validated download (2026-12-20). The pins are
  in `scripts/k2_movies.tsv`, and download, build and verify enforce them. The
  output digest `EXPECTED_OUTPUT_DIGEST` (`01869b5f...f041`) was pinned after
  the first build and is enforced by build and verify.

`verify.sh` re-derives every frame from the downloaded ranges and checks the
following:

- each sample is byte-identical to its source frame;
- per-frame statistics and index rows match a fresh recomputation;
- index min/max are exact float32 values;
- the sample directory matches the index exactly;
- the manifest totals match the realized output.

The parser was self-tested on synthetic full-size headers and frames
(Poisson(0.6) counts x a fixed gain map). The self-test covered the
build/verify round trip and the rejection of NaN, negative, integer-only and
constant frames, of integer DMAX and out-of-range DMEAN, and of a tampered
sample.

## Caveats

- **Gain normalization is part of the material.** The frames are what GMS
  wrote: counts x gain. No gain reference is deposited, so raw counts are not
  recoverable. The samples are therefore not a re-expression of the u8 family's
  material.
- **Sample count.** 17 samples is below the soft guidance of about 20, because
  a single natural frame is 57 MB and the primary cap is 1 GB. Taking more
  frames would require either other z indices, which would give near-duplicate
  dose positions, or cropping. The recipe does neither.
- **Shared gain map.** All 17 frames are multiplied by the same per-pixel gain
  map. This cross-sample structure is real and compressible, not a
  duplication: the counts differ in every frame.
- **Excluded detector defect.** 342 of the 3119 movies (11 %) are recorded
  with a dead 512-column block and are not eligible. The two replaced slots
  break the strict equal-bin spacing: slot 12 sits 45 names after slot 11.
- **Scope.** One deposition, one detector, one software version. Other EMPIAR
  entries with GMS-normalized floats (for example 10605: GMS 3.22, hot pixels,
  DMAX 354.8) are deliberately not mixed in.
