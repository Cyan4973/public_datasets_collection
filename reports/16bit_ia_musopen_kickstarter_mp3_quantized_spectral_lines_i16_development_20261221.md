# Musopen Kickstarter MP3 quantized spectral lines int16 development

## Outcome

Accepted `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`. Each sample is the channel-0 quantized MDCT spectral lines ix[576] of one complete track: the signed integers the LAME encoder wrote into the MPEG-1 Layer III bitstream, after Huffman decoding and before requantization.

This is the first quantized audio-codec spectrum in the corpus at any width. The nearest relatives are different quantities:
- `internetarchive_librivox_mp3_granule_global_gain_u8` holds MP3 side information only, one value per granule.
- `wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8` is a Vorbis spectral floor.
- `inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16` holds image-codec DCT blocks.

## Source and rights

- Source: Internet Archive item `MusopenKickstarterRecordings`, uploaded first-party by `aaron@musopen.org`. The creator is Aaron Dunn, Musopen's founder, and the description reads "Public Domain classical music recorded from Musopen.org".
- License: CC0 1.0. The item metadata gives `licenseurl` http://creativecommons.org/publicdomain/zero/1.0/. All compositions are public domain.
- Object: the item's single data file `Musopen DVD.zip` (2,414,587,817 bytes, md5 `cf506391f2f3c430102327ea3e6516c1`), with 145 deflated MP3 members.
- Members are fetched one by one through the archive.org zip-member endpoint. Each is checked against its size and CRC-32 from the ZIP central directory.
- `download.sh` re-checks licenseurl, uploader, zip size and md5 on every run, then checks each file's encoder profile (TSSE, LAME3.99r CBR Info tag, frame headers, Info frame count).

## Shape and conversion

### Selection

`discover.sh` parsed the ZIP central directory and inflated every member prefix to read its encoder profile:
- 87 members (all orchestral works and quartets) are LAME 3.99.5, 320 kbit/s CBR, 48 kHz, joint stereo, lowpass 20.5 kHz.
- 26 members (all Schubert piano sonatas) are 44.1 kHz. They were excluded as a different MDCT line spacing and sfb regime.
- The Goldberg Variations were excluded to avoid overlap with the Open Goldberg material, and so was the Brahms 2/III "(take 1)" duplicate.
- Every remaining 48 kHz member of at most 15,000,000 bytes was kept: 29 tracks from 17 works, 15 quartet and 14 orchestral.

The full eligible population would be about 4 GB of int16 output, so the 1 GB cap forces a subset. Whole tracks are kept, not sharded.

### Decoding

A pure-stdlib MPEG-1 Layer III decoder (`scripts/mp3l3.py`) does the following:
- assembles the bit reservoir via `main_data_begin`, checking it never points before the stream start or into the previous frame's granule data;
- skips the part2 scalefactor bits;
- Huffman-decodes the big_values pairs (tables 0–31, linbits escapes, signs) and the count1 quadruples (tables A/B);
- zero-fills to 576 lines.

The build fails on any of the following:
- part2 + Huffman bits ≠ `part2_3_length` (checked for both channels of every granule);
- a straddling quadruple;
- intensity stereo, a forbidden table or an invalid code;
- |ix| > 8,206 or big_values > 288;
- an Info frame or byte count mismatch.

### Output layout

- Channel 0 only, as raw little-endian int16, granules in frame order.
- Long-block lines are frequency ordered. Short-block granules (0.04%) keep the coded order.
- Channel 0 is left in L/R frames and mid in the 1.48% of frames that are M/S.

## Accepted output

| Measure | Value |
|---|---|
| Samples | 29 (one track each) |
| Audio frames | 336,910 (673,820 channel-0 granules) |
| Primary values | 388,120,320 |
| Primary bytes | 776,240,640 |
| Downloaded bytes | 329,526,693 |
| Smallest sample | 4,393,728 values (8,787,456 bytes) |
| Median sample | 13,669,632 values |
| Largest sample | 17,642,880 values (35,285,760 bytes) |
| Zero fraction | 48.43% |
| \|ix\| > 127 | 1.50% |
| Maximum \|ix\| | 8,202 (spec limit 8,206) |
| Fewest distinct values in one sample | 1,227 |
| Block types (normal / start / short / stop) | 99.90% / 0.030% / 0.042% / 0.030%; no mixed blocks |
| M/S frames | 1.48% (largest per track: 17.3%) |
| Granule-channels bit-checked | 1,347,640, zero mismatches, zero discarded quadruples |

- Aggregate SHA-256 of the samples, concatenated in sample_path order: `69ba7d3c2ad711e693fe25eed8bd282d733750eb8fedb7c24c00215cae08b42a`.
- Strict v2: OK. The nearest family is `inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16`, at fdist 0.363, d_bf 0.392 and c_top3 0.392. The best op is `zl.sparse_num` (best_bf 4.71) and the gap is +2.62%. There are no redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself and it succeeds. The selftest passes, and all 29 samples re-derive byte for byte through the independent `verify_decode.py`. Index and manifest totals match.
- **Huffman tables.** Bit accounting cannot detect an x/y transposition within a table. So I fetched FFmpeg n4.0 `libavcodec/mpegaudiodectab.h` and compared it programmatically: all 15 base pair tables (codes and lengths), the 32-entry table_select→(base, linbits) map and both quad tables match exactly, with the same x-major indexing.
- **Selection.** Re-running the selection over the builder's discover probe data reproduces the exact 29 `sources.tsv` rows: 87 tracks at 48 kHz, 86 after dropping the take-1 duplicate, 29 of those at or under 15 MB.
- **Encoder profile.** I re-read every file's LAME tag. All have identical lowpass (20,500), encoder delay (576) and tag bytes, and the same TSSE.
- **Zero-fraction clusters.** Zero fraction splits into two clusters, about 0.39 (Eroica, Grieg, Mozart symphony and overture) and about 0.52 (Brahms, Mendelssohn, quartets). The highest nonzero line per granule (about 384–480 vs 320–368) shows the split comes from recording bandwidth, not encoder settings.
- **Bytes.** I inspected the samples with `array` and `struct`:
  - per-line mean |x| falls with frequency and is zero above about line 500;
  - positive and negative values are balanced;
  - almost no granules are all zero;
  - no two samples share a SHA-256 and no middle granules repeat;
  - |x| > 127 runs 0.3–2.8% per sample, so int16 is the honest width.
- **Rights.** I fetched the IA metadata myself: the CC0 licenseurl and first-party uploader cover the single zip, and the members come from that zip. No script contains a credential. build.sh and verify.sh use only local files.
- **Novelty.** `novelty.py --url` finds no match. The --type, --instrument and --archive checks each return 0. No downstream family matches. I label this `new_quantity`, not a new modality, because audio-codec side information and image DCT coefficients already exist.
