# LibriVox MP3 granule global_gain (uint8)

Native 8-bit MPEG Layer III **global_gain** values, one per 576-sample granule,
read from the frame side information of 476 complete LibriVox chapter MP3s.
global_gain is the quantizer step-size exponent the encoder picks for each
granule (step = 2^((global_gain-210)/4)). It follows the loudness envelope of
the read speech: pauses drop to low values, voiced passages sit around
120-190. There are about 38.3 values per second.

## Source and selection

- Files: the Internet Archive `'64Kbps MP3'` derivatives
  (`<chapter>_64kb.mp3`, `source=derivative`) of LibriVox items in the
  `librivoxaudio` collection. The archive's derive pipeline makes them from
  the volunteer-uploaded 128 kbps originals.
- One encoder configuration only. Every file must be MPEG-2 Layer III,
  64 kbit/s CBR, 22050 Hz, single channel, with a LAME Info tag giving
  encoder `LAME3.99r`, CBR, 11 kHz lowpass, ATH/flags byte 20, bitrate byte
  64, misc 66 and preset 64. A 3-items-per-year probe showed that this IA pipeline used LAME
  3.96/3.97 in 2006-2008, 3.98 in 2009-2012, 3.99r from 2013 to mid-2021,
  and 3.100 after that. The recipe keeps 3.99r only, which is the largest
  single-encoder era. The volunteer 128 kbps originals and the VBR
  derivatives are never used.
- `discover.sh` documents how `sources.tsv` was resolved on 2026-12-20:
  - start from the advancedsearch listing (22,018 items);
  - keep items with a public-domain `licenseurl` (PD Mark 1.0, CC0 1.0 or
    CC publicdomain), an identifier matching `_librivox[0-9]*$`, and
    addeddate in [2012-07-01, 2021-08-01). The two Geoffrey Edwards items
    behind `internetarchive_librivox_hires_speech_f32` are excluded. This
    leaves 9,881 identifiers, sorted.
  - probe every 20th identifier (495). For each, take the first `_64kb.mp3`
    and range-GET its head to read the LAME tag. 19 items were dropped
    (17 LAME3.98r, 2 LAME3.100) and not replaced.
- Result: 476 items, one chapter each. They are 476 distinct LibriVox
  projects with addeddate 2012-2021. Languages: 414 eng, then spa, deu, nld, fre and
  others. Licenses: 458 PD Mark 1.0, 18 CC0 1.0. Download is 3,521,427,314
  bytes. Output is 16,819,462 granules (median 28,805 per chapter; range
  1,649-163,009).

## License

LibriVox records only public-domain texts and puts its recordings in the
public domain ("anyone can use all our recordings however they wish (even
to sell them)", https://librivox.org/pages/public-domain/). `download.sh`
re-reads each item's archive.org `licenseurl` and aborts unless it is a
public-domain URL.

## Decode

The parser is pure-stdlib Python in `scripts/mp3_side_info.py`:

- skip the leading ID3v2 tags (the v2.4 footer flag and zero padding are
  handled);
- strip trailing ID3v1, APE, Lyrics3v2 and appended ID3v2 tags;
- accept an oversized ID3v1 tail. The archive's tagger writes UTF-8 text
  into the fixed 30-byte fields without byte truncation. This gives a
  129–512-byte `TAG` block where the frame chain ends (13 of the 476 files,
  129–152 bytes). The Info-frame byte count then confirms the audio span.
- walk the frames back to back. Each header must match the profile exactly.
  Frame length is 208 + padding bytes.
- the first frame is the LAME Info frame. It is skipped, and its frame count
  and byte count must equal the parsed stream exactly.
- for each audio frame, read the 9-byte MPEG-2 mono side information:
  main_data_begin 8, private 1, part2_3_length 12, big_values 9, then
  **global_gain 8**.

No Huffman or audio decoding is done. Priming granules are kept.

`scripts/verify_side_info.py` is a separate reader. It masks headers and
takes the field by byte arithmetic. `verify.sh` uses it to re-derive every
sample and requires byte equality. `scripts/selftest.py` round-trips
synthetic files through both readers: ID3v2.3, and ID3v2.4 with footer,
CRC-protected frames, APE + ID3v1 trailers, and a 129-byte oversized ID3v1. It also checks that stereo,
wrong-bitrate, truncated and desynchronised streams are rejected.

## Output

- `samples/internetarchive_librivox_mp3_granule_global_gain_u8/mp3_granule_global_gain_u8/<identifier>__<chapter>_64kb.u8`
  holds raw uint8 values, one file per chapter.
- `index/internetarchive_librivox_mp3_granule_global_gain_u8/samples.jsonl`
  has one row per sample, with source identifier, file, MD5, LAME delay and
  padding, min/max and sha256.

## Caveats

- The extraction ratio is about 1 kept byte per 209 downloaded bytes
  (16.8 MB from 3.5 GB). No leaner source of MP3 side information exists,
  because the field is spread over every frame.
- Pre-build Strict v2 probe: 22 chapter prefixes, ~15k granules each. It
  returned verdict OK, not redundant. The nearest family was Fiber-seq HiFi
  pulse width u8 at fdist 0.271. Best bruteforce ratio was 1.61, with top
  op `zl.delta_int`.
- Archive.org sometimes re-derives files. If a pinned MD5 stops matching,
  download.sh fails loudly. Re-run discover.sh or drop that row.
