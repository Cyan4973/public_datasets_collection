# Hamilton soundscape FLAC LPC qlp coefficients int16 development

## Outcome

Accepted `ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16`. Each sample is one complete 40-minute soundscape FLAC's stream of quantized linear-prediction coefficients, `qlp_coeff[0..order-1]` for every LPC subframe in frame order. These are the signed 12-bit integers the encoder wrote into the bitstream.

This is the first lossless-codec LPC predictor stream in the corpus at any width. The codec-internal families closest to it hold different quantities:
- `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16` (MP3 MDCT lines)
- `internetarchive_librivox_mp3_granule_global_gain_u8` (MP3 side information)
- `wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8` (Vorbis spectral floor)
- `internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8` (MPEG-2 quantiser)

## Source and rights

- **Source:** Internet Archive collection `hamiltonbioacousticsfieldrecordings`. The original WAVs were uploaded first-party by the Hamilton Naturalists' Club (`hamiltonnature@gmail.com`). The FLACs are IA derives (`source=derivative`, `original=<file>.wav`), listed with size, md5 and sha1 in each item's metadata.
- **License:** CC BY 4.0, set per item. Only items whose `licenseurl` is CC BY 4.0 are used: 22 use the https form and 12 the http form. The 2,321 collection items without a license are excluded. The creator is "Hamilton Naturalists' Club" and no item has a conflicting `rights` field.
- **Pinning:** `sources.tsv` pins identifier, file, size, md5, sha1, derive mtime and licenseurl for every file. On every run `download.sh` re-checks licenseurl, size, md5 and sha1 against the live `/metadata`. It then checks STREAMINFO (48 kHz, 1 channel, 16 bit, blocksize 4096, pinned total_samples) and the vendor `reference libFLAC 1.3.1 20141125`, and walks the first MiB of frames requiring QLP precision 12.
- **Download:** 34 files, 3,331,105,698 bytes.

## Shape and conversion

### Selection

`discover.sh` ran once on 2026-12-21:
- **Eligible items:** HNCSW items carrying CC BY 4.0, uploaded before 2021 (the libFLAC 1.3.1 derive era), with a named site. HNCSW4/5 were all derived in 2021 with libFLAC 1.3.3, which chooses LPC orders differently, so they are excluded to keep one regime.
- **Grouping:** one item per (recorder, site, meteorological season) group, nearest the group's median date. That gives 36 groups; 2 groups only have 20-minute files and are dropped.
- **Slot:** the first 40-minute FLAC starting at or after 06:00. The exception is `hncsw120191022`, whose slot starts at 16:48.
- **Result:**
  - Recorders HNCSW1 20, HNCSW2 9, HNCSW3 5.
  - 12 sites, McMaster Forest the largest with 15 samples.
  - Seasons DJF 15, MAM 7, JJA 5, SON 7.

### Decoding

`flacqlp.py` is the build walker. Every frame header must have a valid CRC-8, the fixed stream profile and frame number = previous + 1. A frame ends at the next such header for which the current frame's CRC-16 footer matches, and the last frame must end at EOF.

Inside each frame it reads the subframe header, skips `order × (16 − wasted)` warm-up bits, then reads precision, shift and `order` signed coefficients. The build fails on any of these:
- a frame count other than 28,128;
- a QLP precision other than 12;
- a negative shift;
- a reserved type or residual method;
- a block-size sum other than total_samples.

`verify.sh` uses a separate full decoder, `flacfull.py`, which shares no code with the walker. It decodes the Rice/Rice2/escape residuals, applies FIXED and LPC prediction plus wasted bits, and requires the PCM MD5 to equal the STREAMINFO MD5. That proves every coefficient and every frame boundary bit-exact.

### Output layout

- **Primary:** channel 0 (mono). Each LPC subframe contributes its coefficients, j = 0 first. CONSTANT and FIXED subframes contribute nothing. Residuals, warm-up samples, shift and precision are not emitted. Written as raw little-endian int16, one file per recording.
- **Auxiliary:** `flac_lpc_order_u8`, one LPC order per subframe, kept only for alignment.
- **Representation:** declared `derived_operational_numeric`, as a codec artifact of one pinned encode.

## Accepted output

| Measure | Value |
|---|---|
| Samples | 34 (one 40-minute recording each) |
| Frames | 956,352 (28,128 per file) |
| Subframes | 952,752 LPC, 3,594 FIXED, 6 CONSTANT, 0 VERBATIM; 6 with wasted bits |
| Primary values | 6,862,931 |
| Primary bytes | 13,725,862 |
| Auxiliary order bytes | 952,752 |
| Downloaded bytes | 3,331,105,698 (0.41% kept) |
| Smallest sample | 178,481 values (HNCSW1_20181221_060003) |
| Median sample | 197,559.5 values |
| Largest sample | 221,966 values (HNCSW2_20191015_060005) |
| Value range | −2048..2047 |
| Distinct values per sample | 1,305–4,032 |
| Largest single-value share | 0.35% |
| LPC orders | 1:3, 2:89, 3:12,770, 4:3,449, 5:52,837, 6:105,943, 7:310,487, 8:467,174 |
| Shifts | 8:4, 9:968, 10:243,004, 11:708,082, 12:692, 13:2 |

- **Aggregate SHA-256** of the primary samples, concatenated in sample_path order: `0fcec2799a40b2af488d3d68cbb8df7f31e226fd927f0cc25608918906619f7c`.
- **Strict v2: OK.**
  - Nearest family: `hyg_star_color_index_mmag_i16` (fdist 0.298, d_bf 0.091, c_top3 0.089, gap −5.54%).
  - Candidate: best op `zl.range_pack` (best_bf 1.60), gap −3.69%.
  - No redundant, sibling or fill warnings; one advisory lag-2 interleave warning (see Judge checks).
- **README slip:** the README gives the smallest sample as 182,457 values, which is the second-smallest. The manifest totals are correct.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself and it exits 0. The selftest passes. All 34 files fully decode with PCM MD5 equal to the STREAMINFO MD5, both series are byte-equal to the build output, and index min/max and manifest totals agree. build.sh and verify.sh use only local files.
- **Decoders.** I read `flacqlp.py`, `flacfull.py`, `build_samples.py`, `verify_samples.py` and `selftest.py`. The two parsers are independent:
  - the warm-up skip uses `16 − wasted` bits;
  - signed precision decoding is correct;
  - the selftest plants a false sync with a valid CRC-8 and the right frame number, and flips a byte to prove both parsers fail.
- **Bytes.** I inspected 10 samples, plus aggregates over all 34, with `array`:
  - Per-position medians: c0 1557, c1 −242, c2 699, c3 −353, c4 471, c5 −334, c6 322, c7 −276. This is an alternating-sign taper.
  - c0 p1..p99 is about 1030..2035, consistent with libFLAC normalizing the largest tap into [1024, 2047].
  - Each file's aux orders sum to its coefficient count.
  - All 34 sample SHA-256s are distinct.
- **Near-duplicates.** Three pairs share a date and site (HNCSW2 vs HNCSW3 at McMaster Forest on 2020-07-17, 2020-10-16 and 2020-12-12). Item descriptions show different microsites (Wet Meadow vs forest slope). The pairs share no identical coefficient vector and their c0 tracks have a correlation of about 0.0.
- **Interleave advisory.** I reproduced the strict_v2 lag screen and got d2/d1 of about 0.17–0.70 per file; the driver printed 0.0038. The cause is same-sign taps two lags apart inside one predictor vector. All taps are the same quantity in a shared per-block Q format, and the vector length varies per subframe (1–8), so no fixed de-interleave stride exists. I keep the natural subframe-major order, as the MP3 spectral-line precedent did.
- **Representation.** The values are integers stored in a pinned, publicly served, checksummed IA derive, not a local encode. This is the same kind of artifact as the accepted IA-derive LibriVox granule-gain family, and declaring it `derived_operational_numeric` is the conservative choice.
- **Rights.** All 34 local item metadata JSONs carry the CC BY 4.0 licenseurl and the club as creator. A live `/metadata/HNCSW220201212` probe confirms it. No script contains a credential.
- **Novelty.**
  - `novelty.py --terms` finds no use of the collection anywhere.
  - `--type/--instrument/--archive` return 0/0/0.
  - `--url` crashes with "Invalid IPv6 URL" because of a malformed URL somewhere in the corpus. A grep of the committed layers for `hamiltonbioacoustic`/`HNCSW` stood in for it and found nothing.
  - Labelled `new_quantity`: audio codec internals already exist at 16 bits (MP3 spectral lines), but LPC predictor taps do not.
- **Volume.** 13.7 MB is in line with accepted codec-internal families (8.9–16.8 MB). The poor extraction ratio comes from codec structure, not from a thin aggregate. 34 samples spread over recorders, sites and seasons is adequate.
