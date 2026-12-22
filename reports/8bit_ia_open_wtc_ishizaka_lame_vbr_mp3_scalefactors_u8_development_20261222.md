# Open WTC Book 1 LAME VBR MP3 long-block scalefactors uint8 development

## Outcome

Accepted `ia_open_wtc_ishizaka_lame_vbr_mp3_scalefactors_u8`. It has one primary series of native MPEG-1 Layer III per-band scalefactors (`scalefac_l[0..20]`) from all 48 tracks of Kimiko Ishizaka's *Open Well-Tempered Clavier, Book 1*. The source is the Internet Archive's uniform LAME 3.99.5 VBR MP3 derivatives of the item.

This is a new codec field in a known modality. Nearby accepted families:
- `internetarchive_librivox_mp3_granule_global_gain_u8`: one gain per granule, MPEG-2 speech.
- `wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8`.
- `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`: Huffman spectrum; its parser skips the part2 scalefactor bits this recipe emits.

None of them carries the 21-band spectral-shaping gains. The recording is in no other recipe; `ia_open_goldberg_ishizaka_24bit_piano_pcm_i32` is a different recording.

## Source and rights

- Source: Internet Archive item `bach-well-tempered-clavier-book-1`, 48 files of format "VBR MP3", 128,208,644 bytes.
  - Derived 2018-10-03 from the 24-bit/96 kHz FLAC originals.
  - Encoder: LAME 3.99.5 (`LAME3.99r`), VBR method 4, lowpass 18.5 kHz, MPEG-1 Layer III 48 kHz joint stereo.
- Pinning: `sources.tsv` pins track, URL-encoded path, size, MD5 and SHA-1. `download.sh` aborts if the live `/metadata` differs, re-checks the license fields, and checks size, MD5, SHA-1 and the Xing/LAME tag of every file.
- License: CC0 1.0.
  - First-party Bandcamp album page: "The recording is licensed with the Creative Commons Zero - public domain - license. Share this music freely with others". Its per-track metadata reads "attribution" (CC BY 4.0), also permissive.
  - First-party welltemperedclavier.org release page: the pianist "has released her studio recording, J.S. Bach's Well-Tempered Clavier, Book 1, into the public domain".
  - IA item: rights "Released under CC0 1.0 Universal", licenseurl PDM 1.0.
- No credentials; no personal data in the payload.

## Shape and conversion

- Natural record: one complete track (prelude or fugue). The sample is the track's sequence of 21-value long-block scalefactor vectors in frame > granule > channel order.
- Parsing: pure-stdlib reading of the header and the 32-byte side information. Main data goes into the bit reservoir (the Xing frame excluded; `main_data_begin` resolved). Part2 is read with `(slen1, slen2) = SLEN[scalefac_compress]`: bands 0–10 at slen1 bits, bands 11–20 at slen2. Huffman data is skipped via `part2_3_length`.
- SCFSI policy: effective values. Bands reused in granule 1 are filled from granule 0 of the same channel, which is what the decoder applies; 603,299 groups were reused.
- `preflag`/`pretab` is not added; values are the transmitted field.
- Dropped and counted per track:
  - block_type 2 granule-channels: 9,994 short, 0 mixed, 0.92% (different band lattice);
  - long granule-channels with `scalefac_scale = 1`: 26 (6.02 dB unit).

  As a result every emitted value shares the 3.01 dB unit.
- Stereo: 272,672 frames are L/R (mode_extension 0) and 231 are M/S. Both channels stay interleaved in bitstream order.

## Accepted output

- Tracks: 48 of 48. Audio frames: 272,903, equal to the Xing frame counts on every track; stream bytes equal the Xing byte counts.
- Granule-channels parsed: 1,091,612; emitted: 1,081,592 vectors of 21.
- Primary values: 22,713,432 uint8. Primary bytes: 22,713,432 (about 18% of the download).
- Sample sizes: minimum 192,360 values (track 29), median 405,069, maximum 1,668,156 (track 48).
- Histogram:

  | Value | Count |
  |---|---|
  | 0 | 14,143,643 (62.3%) |
  | 1–6 | 1.05–1.18 M each |
  | 7 | 1,805,414 |
  | 8 | 55,505 |
  | 9 | 16,829 |
  | 10 | 3,473 |
  | 11–15 | 1,283 together |

- Band 20 is nonzero in 0.42% of vectors.
- Strict v2: OK.
  - Nearest family: `hf_jat_babyai_bosslevel_symbolic_object_grid_u8` at fdist 0.2965, d_bf 0.258, c_top3 0.354.
  - best_bf 4.61 (`zl.sparse_num`), gap -3.02%.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- I ran `gate.py`: PASS, no warnings. I ran `verify.sh`: PASS. The self-test passes, and the independent text-bitstring parser reproduces all 48 samples byte for byte with Xing agreement and drop counts matching the index.
- I read both parsers against ISO 11172-3:
  - 59-bit granule side-info layout for both window-switching branches;
  - the SLEN table and the 6/5/5/5 SCFSI groups;
  - 36 short and 35 mixed scalefactors;
  - bit-reservoir overlap and overrun checks.

  build.sh and verify.sh read only local files.
- Byte inspection (stdlib, in /tmp):
  - per-band zero share and means match a noise-shaping profile (bands 13–16 active);
  - adjacent bands differ by 1.70 on average, against 3.09 shuffled within each vector and 2.61 for random bits, which supports a correctly aligned part2 read;
  - no duplicate samples; per-sample zero share 0.585–0.645.
- Rights: I fetched the Bandcamp album page and read the local copies of the IA metadata and the release page; the quotes above are verbatim.
- Novelty: `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` show no scalefactor family. `--url` crashes on an existing corpus URL (known tool bug), so I checked URL overlap with grep: no match.
- Documentation nits, not blocking:
  - the README gives band 20 as 13.75–17.4 kHz; the 48 kHz table gives 13.75–16.0 kHz;
  - the manifest license note joins two release-page sentences with an ellipsis, though that page's "(Creative Commons Zero)" refers to the Goldberg project. The explicit CC0 statement for this album is on the Bandcamp page.
