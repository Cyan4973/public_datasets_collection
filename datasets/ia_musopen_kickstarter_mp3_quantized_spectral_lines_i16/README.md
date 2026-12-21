# Musopen Kickstarter MP3 quantized MDCT spectral lines (channel 0), int16

The signed quantized MDCT coefficients `ix[576]` that the LAME encoder wrote
into the MP3 bitstream, for every granule of channel 0 of 29 complete
orchestral and string-quartet tracks. The values come from Huffman decoding
(pairs with linbits escapes and sign bits, then count1 quadruples) and stop
there: no requantization, scalefactors, stereo processing or IMDCT. One track
per sample, stored as raw little-endian int16.

## Source and license

- Internet Archive item `MusopenKickstarterRecordings`, uploaded by
  `aaron@musopen.org`. Musopen's founder Aaron Dunn ran the Kickstarter
  "record and release free music without copyrights".
- Item metadata: `"licenseurl": "http://creativecommons.org/publicdomain/zero/1.0/"`
  (CC0 1.0). `download.sh` re-checks the licenseurl and the uploader on every
  run.
- The item holds one file, `Musopen DVD.zip` (2,414,587,817 bytes, md5
  `cf506391f2f3c430102327ea3e6516c1`), with 145 deflated MP3 members.
  `download.sh` fetches each member through the archive.org zip-member endpoint
  `https://archive.org/download/MusopenKickstarterRecordings/Musopen%20DVD.zip/<url-encoded member>`.
  That endpoint ignores HTTP Range, so each member (3.9 to 14.9 MB) is
  re-fetched whole on failure. Each file is checked against the size and
  CRC-32 from the ZIP central directory.

## Selection (`discover.sh` → `sources.tsv`)

1. Parse the ZIP central directory from a 64 KiB range request on the ZIP
   (the item file itself honours Range).
2. Drop the 32 `Goldberg Variations` members, which could overlap the accepted
   Open Goldberg material, and Brahms 2/III `(take 1)` (take 2 is kept).
3. Inflate the prefix of every remaining member from a byte range of the ZIP
   and read its encoder profile. The data splits cleanly into two groups:
   - **87 members** (all orchestral works and string quartets): MPEG-1
     Layer III, 320 kbit/s CBR, **48 kHz**, joint stereo, LAME3.99r Info tag,
     TSSE `LAME 32bits version 3.99.5`, lowpass 20.5 kHz.
   - **26 members** (all Schubert piano sonatas): the same encoder at
     **44.1 kHz**. These are excluded, because a different sample rate gives a
     different MDCT line spacing and scalefactor-band partition, so they are a
     separate regime.
4. Keep every 48 kHz member of at most 15,000,000 bytes, i.e. the shortest
   movements: **29 tracks from 17 works**. They cover Beethoven (Eroica
   scherzo, string quartet Op. 18/6), Brahms (symphonies 1 and 2), Grieg (Peer
   Gynt suite, 4 movements), Mendelssohn (Italian, Scottish, quartet Op. 80),
   Mozart (Figaro overture, symphony 40, quartets K421 and K465), Borodin,
   Dvořák (two quartets) and Haydn (Lark quartet). There are 15 string-quartet
   tracks and 14 orchestral tracks.

Download: 329,526,693 bytes. Primary output: 336,910 audio frames × 2 granules
× 576 lines × 2 bytes = **776,240,640 bytes** (388,120,320 values).

## Decoding (`scripts/mp3l3.py`, pure stdlib)

- Skip the ID3v2 tag, which carries about 200 KiB of cover art, and parse the
  LAME `Info` frame. Require encoder `LAME3.99r`, VBR method 1 (CBR), Info frame
  count == audio frames, and Info byte count == stream bytes.
- Every audio frame must be MPEG-1 Layer III, 320 kbit/s, 48 kHz, joint
  stereo, with no CRC and no padding (960 bytes). Intensity stereo is
  forbidden. M/S may toggle per frame.
- Bit reservoir: concatenate the main data of the audio frames (924 bytes each).
  Granule data starts `main_data_begin` bytes before the frame's own main data.
  It must never point before the stream start or into the previous frame's
  granule data.
- Per granule and channel:
  - Skip the part2 scalefactor bits. slen1/slen2 come from
    `scalefac_compress`. Short blocks use 18·slen1 + 18·slen2 bits, mixed blocks
    17·slen1 + 18·slen2. Long blocks use bands of 6/5/5/5 with scfsi reuse in
    granule 1.
  - Decode the big_values pairs with the region tables. The region boundaries
    come from the 48 kHz long scalefactor-band table, or are 36/576 for
    window-switching granules. Tables 16–23 and 24–31 share base trees and
    differ in linbits; tables 4 and 14 are rejected.
  - Decode count1 quadruples (table A or B) up to `part2_3_length`, then
    zero-fill to 576.
- **Bit accounting is exact**: part2 + Huffman bits must equal
  `part2_3_length` for every granule of **both** channels. Channel 1 is decoded
  only for this check. Any mismatch fails the build: a big_values overrun, bits
  left after line 576, or a count1 quadruple straddling the end (spec decoders
  discard such a quadruple, but a conforming LAME stream never produces one).
  An invalid code or |ix| > 8206 (15 + 2^13 − 1) also fails the build.
- Huffman tables (`scripts/huffman_tables.py`): ISO/IEC 11172-3 Table B.7, as
  published in FFmpeg n4.0 `libavcodec/mpegaudiodectab.h`. Every code word and
  length was cross-checked against LAME `libmp3lame/tables.c`, and all 15 base
  tables agree. The self-test re-checks prefix-freeness, the Kraft equality
  and spot code words.
- Speed: about 2.4 s per 3.9 MB track for both channels. The build runs 8
  worker processes (`BUILD_JOBS`).

Output order: granules in frame order, two per frame. Lines are in bitstream
order. Long blocks are frequency ordered, about 41.7 Hz per line. Short-block
granules keep the **coded** scalefactor-band/window interleave and are not
reordered. Channel 0 is the left channel in L/R frames and the mid channel in
M/S frames.

## Self-test and verification

- `scripts/selftest.py` runs in both build and verify. It contains an
  independent bit-level MP3 *encoder* that produces complete files: an ID3v2
  TSSE tag, a LAME Info frame, and 48 kHz frames with random granules. The
  granules cover every legal table, long/start/short/stop and mixed blocks,
  scfsi, both count1 tables, linbits escapes up to 8206, and a bit reservoir
  with `main_data_begin` up to 511 bytes plus ancillary filler. Both decoders
  must return the exact values. It also checks that 7 classes of corruption are
  rejected: wrong encoder tag, intensity stereo, truncation, desync, Info count,
  table 4, and a cut `part2_3_length`.
- `scripts/verify_decode.py` is a second, independent channel-0 decoder. It
  uses a struct frame walk, a reservoir held as a text bit string, and Huffman
  lookup by growing a prefix in a `{code string: symbol}` dict. Only the code
  table data is shared with the build decoder. `verify.sh` re-derives every
  sample with it and requires byte equality. It also checks the index and the
  manifest, that no value fills ≥ 80% of a sample, ≥ 200 distinct values per
  sample, and some |ix| > 127 per sample.

## Measured on the probe track (Haydn, Lark IV, 3,814 frames)

- Zero bit-accounting mismatches over 15,256 granule-channels. The two decoders
  agree byte for byte.
- Zero fraction: 52.3%. This includes about 84 rzero lines per granule above
  the 20.5 kHz lowpass.
- |ix| > 127: 1.74% of values, with a maximum |ix| of 2,435. Values outside the
  int8 range are a real share, so int16 is the honest width.
- M/S frames: 0.18% (7 of 3,814), so channel 0 is almost always the left
  channel.
- Block types: 100% long blocks on this track. The full build records the
  block-type share per track in `filtered/<id>/build_stats.json`.

## Measured on the full build (29 tracks, 336,910 audio frames)

- Zero bit-accounting mismatches over 1,347,640 granule-channels. No discarded
  count1 quadruples, no intensity stereo. verify.sh re-derived all 29 samples
  with the independent decoder and they match byte for byte.
- 388,120,320 int16 values (776,240,640 bytes). Zero fraction 48.4%.
  |ix| > 127: 1.50%. Maximum |ix|: 8,202, just under the spec limit of 8,206.
  The fewest distinct values in any one sample is 1,227.
- M/S frames: 1.48% (4,999 of 336,910).
- Block types (normal / start / short / stop) over granule-channels: 99.90% /
  0.030% / 0.042% / 0.030%. There are no mixed blocks.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK. The nearest
  family is `inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16`, at fdist
  0.363 (threshold 0.15), d_bf 0.392 (threshold 0.05) and c_top3 0.392. Its
  best_bf is 6.97 against 4.71 here. No sibling clones, no fill or interleave
  warnings. The best OpenZL op is zl.sparse_num, at a production gap of +2.6%.

## Novelty and caveats

- New quantity: no quantized audio-codec spectrum exists at any width. The
  nearest relatives are `internetarchive_librivox_mp3_granule_global_gain_u8`
  (MP3 side info only, one value per granule) and the accepted JPEG
  quantized-DCT luma i16 family. The JPEG family is also zero-heavy quantized
  transform coefficients, but uses 64-coefficient zigzag blocks. Here the
  vectors are 576-line MDCT granules from a psychoacoustic encoder, with a
  different period, magnitude profile and sparsity. Strict v2 confirms they
  are not clones (see above).
- Musopen is used elsewhere only by `musopen_chopin_solo_piano_pcm_i16`, which
  is a different item (FLAC → PCM).
- Samples are long (8.8 to 34 MB each), with one natural record (a track) per
  file. They are not sharded.
