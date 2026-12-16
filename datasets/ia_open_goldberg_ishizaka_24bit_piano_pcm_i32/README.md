# ia_open_goldberg_ishizaka_24bit_piano_pcm_i32

Kimiko Ishizaka's *Open Goldberg Variations* (J.S. Bach, BWV 988), a 2012
studio solo-piano recording released under CC0. The source files are the
original 96 kHz / stereo / 24-bit FLAC files on the Internet Archive. Each
track is decoded bit-exact and its **left channel** is emitted as native
24-bit PCM codes, sign-extended to little-endian int32. There is one sample
per complete track.

- Instrument and room: Bösendorfer 290 Imperial, Teldex Studio Berlin,
  January 2012. Recording engineer Tobias Lehmann; produced by Anne-Marie
  Sylvestre; mastered by René Laflamme (from the booklet credits).
- Scope: 10 tracks, 1,213.5 s (20.2 min), 116,495,362 values,
  465,981,448 bytes. Tracks run 94–140 s (9.0 M–13.4 M values each, median
  11.8 M).
- Download: 10 FLAC files, 350,665,119 bytes, plus less than 100 KB of
  metadata and rights evidence.

| sample_id | IA track | piece | frames |
|---|---|---|---|
| t03_var02 | 03 | Variatio 2 a 1 Clav. | 11,879,680 |
| t06_var05 | 06 | Variatio 5 a 1 ovvero 2 Clav. | 9,043,200 |
| t09_var08 | 09 | Variatio 8 a 2 Clav. | 11,184,640 |
| t12_var11 | 12 | Variatio 11 a 2 Clav. | 12,392,960 |
| t15_var14 | 15 | Variatio 14 a 2 Clav. | 13,127,681 |
| t18_var17 | 18 | Variatio 17 a 2 Clav. | 10,016,001 |
| t21_var20 | 21 | Variatio 20 a 2 Clav. | 12,023,040 |
| t24_var23 | 24 | Variatio 23 a 2 Clav. | 13,406,720 |
| t27_var26 | 27 | Variatio 26 a 2 Clav. | 11,784,960 |
| t30_var30 | 30 | Variatio 30 a 1 Clav. Quodlibet | 11,636,480 |

## Source and selection

- Item: [OpenGoldbergVariations](https://archive.org/details/OpenGoldbergVariations).
  It holds 31 FLAC files, all IA `format = "24bit Flac"` and
  `source = "original"`: 1,388,680,423 bytes and 4,929.57 s in total, every
  one 96000 Hz / 2 ch / 24 bps. The item metadata JSON gives the md5 and
  size of each file. File names are taken verbatim from the metadata and
  percent-encoded for the URL.
- Selection rule (`scripts/discover.sh`) does not depend on track length:
  **every third track starting at track 03**, i.e. tracks 03, 06, …, 30.
  The whole album would be 1.89 GB as left-channel int32, which is over the
  1 GB cap. The screener asked for about 300–500 MB because downstream
  sub-samples about 100 MB per family; this rule gives 466 MB. Two
  alternatives were considered and rejected:
  - all odd tracks: 16 tracks, 840 MB
  - the Aria, the nine canons and the Aria da capo (tracks 1, 4, …, 31):
    11 tracks, 763 MB

  Both are well above the target. The rule picks 10 variations of every
  kind: free, hand-crossing two-manual and the Quodlibet. Neither Aria is
  included.
- `scripts/pinned_files.tsv` pins, for each track: the IA name, size and md5,
  plus the STREAMINFO `total_samples` and MD5 signature.

## Rights

The license is CC0 1.0. `download.sh` fetches and checks this evidence:

1. The IA item metadata has `licenseurl = http://creativecommons.org/publicdomain/zero/1.0/`
   and `creator = Kimiko Ishizaka`.
2. The first-party project site opengoldbergvariations.org, as Wayback raw
   snapshot 20130114000728 (sha256 pinned), says: "The Open Goldberg
   Variations by Kimiko Ishizaka are free to download and share. They are
   governed by the Creative Commons Zero license, which means that they are
   a part of the public domain." The phrase "Creative Commons Zero license"
   links to the CC0 1.0 deed.
3. The same site in snapshot 20240207210042 (sha256 pinned) says: "They are
   governed by the Creative Commons Zero license, which means that they are
   a part of the public domain, and every use of them is allowed."

Caveat: the IA item was uploaded in 2016 by a third party
(djasonfleming@gmx.com), not by the artist. The FLAC files are the release
masters: they carry the artist's tags (`COMMENT=Visit http://music.kimiko-piano.com`,
ISRC QMNYZ12000xx) and the item ships the official booklet. The project
site offers the same recording as CC0 downloads.

## Conversion

```
ffmpeg -i x.flac -map 0:a:0 -vn -f s24le -acodec pcm_s24le -
```

There is no resampling, remixing or dither. The cover-art stream is not
mapped.

- `build.sh` streams the decode and MD5s the full stereo 24-bit stream.
  That MD5 must equal the FLAC STREAMINFO MD5 signature, which proves a
  bit-exact lossless decode.
- The decoded frame count must equal `total_samples`.
- From each 6-byte frame, the left 3 bytes `b0 b1 b2` are written as int32
  LE `b0 b1 b2 sign(b2)`.
- The right channel is dropped. It is a symmetric sibling of the same
  stereo pair (same instrument, room, chain and level regime).

`verify.sh` checks the build independently:

- It parses STREAMINFO with its own code.
- It re-decodes through a different ffmpeg path (`-f s32le`, where the
  24-bit codes are left-justified).
- It repacks the decode to 24-bit and checks the MD5 signature again.
- It requires every stored value to equal `left_s32 >> 8` (arithmetic shift).
- It recomputes the index statistics.

### Checks that the material is 24-bit

The degenerate-track policy is the same in build and verify:

- Fatal if fewer than 256 distinct low-byte values, or if any single
  low-byte value accounts for more than 2% of samples. A uniform low byte
  gives about 0.39%; a 16-bit master padded to 24 bits gives 100%.
  Verified on a synthetic padded FLAC, which build rejects.
- Fatal if fewer than 1% of values lie outside the int16 range, i.e. the
  third byte is unused.
- Fatal if the track is constant, has more than 50% zeros, is more than 50%
  leading/trailing digital silence, or is dual-mono.

A pre-download probe decoded the first 23 s of the Aria (6 MB range
request):

- All 256 low-byte values occur, with a near-uniform maximum share of 0.8%
  (the excess is about 90 ms of leading digital zero).
- LSB parity is 0.498.
- Peaks reach ±1.7 M of ±8.39 M full scale.
- 73% of values lie outside ±2^15.
- Room tone in the first second is about ±4,000 codes.

So this is a genuine 24-bit master that uses the third byte.

## Novelty

- Every local integer PCM audio family is 8- or 16-bit. The nearest is
  `musopen_chopin_solo_piano_pcm_i16`: 16-bit / 44.1 kHz piano from a
  different source.
- The only 32-bit PCM audio family is `internetarchive_librivox_hires_speech_f32`
  (192 kHz float speech).
- The 24-bit-in-int32 families are BioSemi EEG
  (`openneuro_ds002778_biosemi_rest_eeg_counts_i32`), OOI CTD counts and
  `seismic_waveform_i32`. These are the likely Strict v2 neighbours, and
  the gate decides.
- Strict v2 result (build phase, `tools/autocollect/strict_v2.py gate`):
  verdict OK, no sibling, fill or interleave warnings. The nearest neighbour
  is the local `earthscope_ta_hyperion_infrasound_bdf_i32` (40 sps
  infrasound counts): fdist 0.1035, d_bf 0.048, c_top3 0.1345. That makes
  two of the four clone criteria true (fdist and d_bf) and two false
  (c_top3 > 0.10, and gap 19.03% vs 0.03% fails gap_compat). Next come the
  TR-OOD copy of the same infrasound family (fdist 0.127, d_bf 0.206) and
  nmrXiv Bruker 2D/FID i32 (fdist 0.26 and up). BioSemi EEG and
  `seismic_waveform_i32` are not in the top 10. Oracle best_bf is 2.15
  (top op `zl.delta_int`). The production-model gap is +19.0%, so the
  production model under-serves this material.

## Usage

```bash
bash staging/ia_open_goldberg_ishizaka_24bit_piano_pcm_i32/download.sh   # ~350.7 MB
bash staging/ia_open_goldberg_ishizaka_24bit_piano_pcm_i32/build.sh      # needs ffmpeg
bash staging/ia_open_goldberg_ishizaka_24bit_piano_pcm_i32/verify.sh     # needs ffmpeg
```
