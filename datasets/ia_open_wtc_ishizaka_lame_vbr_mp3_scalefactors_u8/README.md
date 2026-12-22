# Open Well-Tempered Clavier Book 1 — LAME VBR MP3 long-block scalefactors (uint8)

Native MPEG-1 Layer III **scalefactors** (`scalefac_l[0..20]`) of every
long-type granule of all 48 tracks of Kimiko Ishizaka's *Open Well-Tempered
Clavier, Book 1* (CC0), as encoded in the Internet Archive's uniform
"VBR MP3" derivatives of the item
[`bach-well-tempered-clavier-book-1`](https://archive.org/details/bach-well-tempered-clavier-book-1).
One sample per track (24 preludes, 24 fugues), one series.

## Source and license

- 48 IA derivative MP3s (128,208,644 bytes), made in one derive pass on
  2018-10-03 from the 24-bit/96 kHz FLAC originals: LAME 3.99.5
  (`LAME3.99r` tag), VBR method 4 (`-V` mtrh), lowpass 18.5 kHz, MPEG-1
  Layer III 48 kHz joint stereo, Xing header, ID3v2.4 + ID3v1 tags.
- `sources.tsv` (from `discover.sh`) pins track, URL-encoded path (names
  contain spaces and commas), size, MD5 and SHA-1 from `/metadata`.
- License: CC0 1.0. First-party statement on welltemperedclavier.org
  (release page): "Pianist Kimiko Ishizaka has released her studio recording,
  J.S. Bach's Well-Tempered Clavier, Book 1, into the public domain ...
  free-culture licensing (Creative Commons Zero)". The IA item says
  rights "Released under CC0 1.0 Universal" and licenseurl Public Domain Mark 1.0.
  The IA uploader is a third party re-hosting the Bandcamp FLACs; the MP3s
  are the Archive's own derivatives. `download.sh` re-checks all of this.

## What is emitted

For every audio frame, granule (2) and channel (2) whose `block_type` is 0
(normal), 1 (start) or 3 (stop), the 21 long-block scalefactors are written
as uint8, frame > granule > channel order:

- bands 0–10 are coded with `slen1` bits (0–15), bands 11–20 with `slen2`
  bits (0–7), `(slen1, slen2) = SLEN[scalefac_compress]`;
- **SCFSI policy: effective values.** In granule 1 a band group (0–5, 6–10,
  11–15, 16–20) whose `scfsi` bit is set is not retransmitted; the decoder
  reuses the granule-0 values of the same channel, and those copied values
  are emitted, so every vector has exactly 21 entries;
- the `preflag`/`pretab` boost is *not* added (it is a separate flag);
  values are the transmitted integers. Note that LAME sets `preflag` in 98%
  of granule-channels here (1,070,197 of 1,091,612), so a decoder's effective
  band 11–20 gain is the emitted value plus the fixed pretab table almost
  everywhere; the emitted stream is the transmitted field only;
- **`scalefac_scale` policy: emit only granules with `scalefac_scale = 0`.**
  The flag is set in 33 of 1,091,612 granule-channels (0.003%, in 11 tracks:
  01, 07, 15, 16, 17, 24, 25, 29, 34, 46, 48; per-track counts in
  `build_stats.json`). Of those 33, 7 are short blocks, which are dropped
  anyway. The other 26 are long-type and are parsed but not emitted (index
  field `dropped_scalefac_scale_granule_channels`), so one emitted unit is
  always 2^0.5 in amplitude (3.01 dB). A dropped granule-0 vector still
  serves as the SCFSI source for granule 1, because the decoder copies the
  integers and granule 1 applies them at its own scale.

**Dropped:** granule-channels with `block_type` 2 (short windows, 36
scalefactors, or mixed, 35) live on a different band lattice and would break
the period-21 structure. They are parsed for bit accounting but not emitted.
Per-track counts are in the index (`dropped_short_granule_channels`,
`dropped_mixed_granule_channels`) and totals in
`filtered/<id>/build_stats.json`. Realized: 9,994 of 1,091,612
granule-channels (0.92%) dropped as short, none mixed; 26 more long-type
dropped for `scalefac_scale = 1` (see above). No frame had an incomplete
reservoir. Emitted: 1,081,592 vectors of 21.

**Not emitted:** global_gain, part2_3_length, scalefac_compress, SCFSI,
block_type, the Huffman spectrum. Only one primary series.

## Bitstream handling

- ID3v2 is skipped by its syncsafe size, and trailing ID3v1/APE/Lyrics3 tags are stripped.
- The first frame is the Xing/LAME frame. It is skipped, and its bytes are not
  in the bit reservoir. Audio frames must equal the Xing frame count, and the
  Xing frame plus the audio must equal the Xing byte count (both hold on all 48 tracks: 272,903 audio frames).
- Bit reservoir: a frame's granule data starts `main_data_begin` bytes
  before its own main data. A frame pointing before the reservoir start would
  be skipped and counted. LAME starts with `main_data_begin = 0`, so no track
  had one. Overlap with the previous frame's data, granule data running
  past the available bytes, or part2 bits greater than `part2_3_length` are fatal.
- No Huffman decoding is needed: each granule is entered at
  `start + part2_3_length`.

## Scripts

- `download.sh`: checks the item metadata (license fields; the live
  size/MD5/SHA-1 must equal `sources.tsv`) and the release-page statement,
  downloads the 48 MP3s with resumable curl, checks size, MD5 and SHA-1, and
  checks that each file has an MPEG-1 L3 48 kHz stereo sync and a Xing frame
  tagged `LAME3.99r`, VBR method 4, with frame and byte counts.
- `build.sh`: runs `scripts/selftest.py` (a synthetic Layer III writer
  covering the reservoir with gaps, SCFSI, all block types, all 16
  `scalefac_compress` values, `scalefac_scale` drops (with
  `count1table_select` set to pin the bit position), an incomplete-reservoir
  frame, and tags; plus
  malformed streams that must be rejected), then
  `scripts/build_samples.py` (parser `scripts/mp3sf.py`).
- `verify.sh`: re-derives every sample with the independent text-bitstring
  parser `scripts/verify_parse.py` and requires byte equality, Xing count
  agreement, per-track drop counts equal to the index, slen limits, index and manifest consistency, at least 6 distinct
  values and less than 90% fill per sample, and less than 80% fill over the series.

## Realized output

48 samples (one per track), 22,713,432 uint8 values = 22,713,432 bytes,
1,081,592 vectors of 21. Per sample 192,360 bytes (track 29) to 1,668,156
(track 48), median about 405 KB.

Value histogram over the series: 0 62.3%, 1–6 about 4.6–5.2% each, 7 7.9%
(slen2 saturation in bands 13–16), 8: 55,505, 9: 16,829, 10: 3,473, 11–15:
1,283 together. Per band, zero fraction / mean: band 0 0.62/1.0, bands 1–9
0.79–0.91/0.3–0.7, band 10 0.67/1.1, 11 0.62/1.2, 12 0.46/1.9, 13 0.17/3.6,
14–16 ≤0.04/5.0–5.4, 17 0.33/3.1, 18 0.62/1.7, 19 0.82/0.8, and **band 20 is
nonzero in only 0.42% of vectors** (4,529 of 1,081,592). The LAME VBR loop
almost never amplifies the 13.75–17.4 kHz band. It is kept because
the policy is a fixed 21-band vector (period-21 lattice). The value
distribution is that of the encoder: mostly zeros below about 3 kHz (bands 0–12
of piano music rarely need noise shaping), with the shaping concentrated in
bands 13–17.

## Novelty

There is no per-band scalefactor family in the corpus. The nearest codec-field
families are `internetarchive_librivox_mp3_granule_global_gain_u8` (one
global step size per granule, MPEG-2 speech), `wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8`,
and `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16` (Huffman
spectral lines, i16). This recording is not in any accepted recipe. The Open
Goldberg PCM recipe is a different recording.
