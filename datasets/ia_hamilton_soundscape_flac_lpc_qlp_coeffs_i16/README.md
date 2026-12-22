# Hamilton Naturalists' Club soundscape FLAC LPC qlp coefficients (int16)

Quantized linear-prediction coefficients (`qlp_coeff[0..order-1]`) of every
LPC subframe, in frame order, from 34 complete 40-minute soundscape
recordings in the Internet Archive collection
[hamiltonbioacousticsfieldrecordings](https://archive.org/details/hamiltonbioacousticsfieldrecordings).
The recordings come from the Hamilton Naturalists' Club HNCSW1-3 autonomous
field recorders (48 kHz, 16-bit, mono). The coefficients are read from the
Internet Archive's FLAC derives, all from one encoder build
(`reference libFLAC 1.3.1 20141125`, fixed blocksize 4096, QLP precision 12,
shift 8-13, mostly 10-11, order up to 8). Each recording file gives one sample.

## Why this material

Each 4096-sample block (85 ms) of the soundscape gets a short integer
predictor that libFLAC derives by windowed autocorrelation and
Levinson-Durbin recursion. The predictor is quantized to 12-bit integers
(`prediction = sum(c[j] * x[n-1-j]) >> shift`). Concatenated, these integers
form a variable-period stream of position-specific distributions:

- `c0` is large and positive (1st-99th percentile +1032..+2031).
- `c1` is negative.
- The rest is an alternating-sign taper, e.g. `[1587, -448, 216, -401, 203, -376, 234]`.

The stream tracks how the spectral envelope of the forest, wetland and
meadow soundscape changes over time. These are the integers that are
actually stored in the pinned, checksummed FLACs; nothing is re-quantized
locally. Codec-internal symbol precedents: `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`,
`internetarchive_librivox_mp3_granule_global_gain_u8`,
`wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8`.

## License

Rights are set per item. Only items whose metadata `licenseurl` is CC BY 4.0
(`http://` or `https://creativecommons.org/licenses/by/4.0/`) are used.
2,321 items of the collection carry no license and are excluded. Creator:
Hamilton Naturalists' Club. `sources.tsv` records each chosen item's
`licenseurl`, and `download.sh` re-checks it against the live metadata.

## Selection (`discover.sh`, run once on 2026-12-21, output `sources.tsv`)

1. List the collection with advancedsearch (4,051 items). Keep HNCSW1-5 items
   with a CC BY 4.0 licenseurl that were uploaded before 2021-01-01, with a
   named site in the title. IA derives from that period use libFLAC 1.3.1.
   The 2021 derives use 1.3.3, which picks LPC orders differently, so they
   are excluded to keep one regime. In practice this keeps recorders HNCSW1-3
   only, because HNCSW4/5 were uploaded in 2021.
2. Group the items by (recorder, site, meteorological season): 36 groups.
   Within each group, take the item nearest the group's median recording date.
3. Slot: the first 40-minute FLAC (length 2399-2401 s) starting at or after
   06:00:00 recorder time, i.e. the dawn chorus window. Exceptions:
   - Two groups (Hayesland Swamp and Cootes Paradise, summer 2019) only have
     20-minute files, so they have no slot file and are dropped.
   - `hncsw120191022` has no file between 06:00 and 16:48, so its slot file
     starts at 16:48:38.
4. A 192 KiB range prefix of the slot file must show the following, otherwise
   the next item in the group is tried:
   - STREAMINFO of 48 kHz / 1 ch / 16 bit / blocksize 4096;
   - vendor libFLAC 1.3.1;
   - QLP precision 12 in every LPC subframe of the prefix.

Result: 34 files totalling 3,331,105,698 bytes.

- Recorders: HNCSW1 20, HNCSW2 9, HNCSW3 5.
- 12 sites: Amaolo, Anita Dutka-Buchin, Barney Lake, Cartwright, Coldspring
  Valley, Grimsby Wetlands, Hayesland Swamp, McMaster Forest, Royal Botanical
  Gardens North Shore, Short Hills, Spooky Hollow, Vinemount Meadows.
- Recording dates: 2018-12-06 to 2020-12-12, covering all four seasons.

Every file has 115,212,265 samples, i.e. 28,128 frames.

## Scripts

- `download.sh`: fetches each item's `/metadata/<item>` (licenseurl and
  size/md5/sha1 must match `sources.tsv`) and each FLAC (resumable
  `curl -C -` with stall-based abort). It checks size, md5 and sha1, then
  STREAMINFO, total_samples, the vendor, and a 1 MiB prefix frame walk.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/build_samples.py`,
  which uses `scripts/flacqlp.py`. It walks every frame:
  - Each header must parse with a valid CRC-8, the stream profile, and frame
    number = previous + 1.
  - Each frame end is the next such header for which the current frame's
    CRC-16 footer matches; the last frame ends at EOF.

  Residuals are not decoded. Inside each frame it reads the subframe header,
  skips `order x (16 - wasted)` warm-up bits, reads precision and shift, then
  the `order` signed 12-bit coefficients and the 2-bit residual method. The
  following are fatal: anything other than 28,128 frames, precision other
  than 12, a negative shift, a reserved type, or a profile deviation.
  - Output: `samples/<id>/flac_lpc_qlp_coeffs_i16/<file stem>.bin` (int16 LE)
    and `samples/<id>/flac_lpc_order_u8/<file stem>.bin`, an auxiliary
    per-subframe order stream.
  - Logs: per-file subframe-kind, order and shift histograms go to
    `filtered/<id>/build_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`, which
  uses an independent full decoder (`scripts/flacfull.py`). It decodes every
  Rice/Rice2 residual partition, applies FIXED/LPC prediction and wasted
  bits, and requires that:
  - the PCM MD5 equals the STREAMINFO MD5;
  - both series are byte-equal to the build output;
  - coefficients stay within -2048..2047;
  - each sample has >= 200 distinct values and < 80% fill;
  - the index and manifest totals are consistent.

  Full decoding takes about 2 minutes per file per core (`VERIFY_JOBS`,
  default 12).
- `scripts/selftest.py`: a stdlib FLAC encoder writes a fully valid stream
  with these features:
  - 140 frames, so frame numbers need 2-byte UTF-8;
  - a short final block;
  - CONSTANT, VERBATIM, FIXED 0-4 and LPC 1-12 subframes;
  - wasted bits, Rice and Rice2 coding, partition orders 0-3 and an escape
    partition;
  - a planted fake header with a valid CRC-8 and the next frame number
    inside VERBATIM data.

  Both parsers must return exactly the written coefficients, and a flipped
  byte must make both fail.

Validation done while authoring (in `/tmp`):

- On a 2 MiB prefix of a real HNCSW1 FLAC, a throwaway full decoder built on
  `flacqlp` reproduced ffmpeg's PCM byte for byte, and its coefficients
  equalled the walker's.
- An ffmpeg-encoded, full-length (28,128-frame) synthetic FLAC built
  through `build_samples.py` and verified through `verify_samples.py`
  (STREAMINFO MD5 match) in 9 s and 106 s.

## Realized output (build of 2026-12-21)

- 34 primary samples, 6,862,931 int16 values, 13,725,862 bytes. Per file:
  182,457-221,966 values, median about 197.6k. Range -2048..2047, with
  1,305-4,032 distinct values per file.
- 34 auxiliary order samples: 952,752 bytes, one per LPC subframe.
- 956,352 frames (28,128 per file, as expected). Of the subframes, 952,752
  are LPC, 3,594 FIXED, 6 CONSTANT and 0 VERBATIM. 6 subframes have wasted
  bits.
- QLP precision is 12 everywhere. Orders are 1-8 (mostly 5-8). Shifts are
  8-13, and 99.9% of them are 10 or 11.
- verify.sh fully decoded all 34 files, and each matched its STREAMINFO MD5
  (34 jobs, about 2.5 min wall time).

## Caveats

- The FLACs are Internet Archive derivatives of the uploaded WAVs, not
  uploader-made files. The coefficients are therefore a pinned codec artifact
  (`derived_operational_numeric`). If IA re-derives with a newer libFLAC, the
  sha1/md5 pins and the vendor check fail loudly rather than mixing regimes.
- The extraction ratio is about 0.4% (about 13 MB kept from 3.3 GB). Residual
  decoding is not needed for the build, but frame boundaries can only be
  found by reading the whole file.
