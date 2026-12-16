# Open Goldberg Variations 24-bit piano PCM int32 development

## Outcome

Accepted `ia_open_goldberg_ishizaka_24bit_piano_pcm_i32`. The source is Kimiko Ishizaka's CC0 studio recording of J.S. Bach's Goldberg Variations BWV 988 (2012: Bösendorfer 290 Imperial, Teldex Studio Berlin). Each sample is one complete track: the left channel's native 24-bit PCM codes at 96 kHz, decoded bit-exact from the original release FLAC files and sign-extended to little-endian int32.

This is the corpus's first integer PCM audio at 24-bit depth. Local integer audio families are all 8- or 16-bit, including `musopen_chopin_solo_piano_pcm_i16`, which is 16-bit / 44.1 kHz piano from a different source. The only 32-bit audio families are float speech: local `internetarchive_librivox_hires_speech_f32` and downstream `edwards_read_speech_pcm_f32_192k_mono`. The novelty label is `new_content_same_modality`.

## Source and rights

- Source: Internet Archive item `OpenGoldbergVariations`. It holds 31 original `24bit Flac` files, 1,388,680,423 bytes and 4,929.57 s in total, every file 96000 Hz / 2 ch / 24 bps.
- Downloaded: 10 pinned FLACs, 350,665,119 bytes. Each is pinned by IA md5, size, STREAMINFO `total_samples` and STREAMINFO MD5 signature (`scripts/pinned_files.tsv`).
- License: CC0 1.0. Evidence:
  1. The IA item has `licenseurl = http://creativecommons.org/publicdomain/zero/1.0/` and `creator = Kimiko Ishizaka`.
  2. The first-party opengoldbergvariations.org page, as Wayback raw snapshot 20130114000728 (sha256 `0465286c…`), says: "The Open Goldberg Variations by Kimiko Ishizaka are free to download and share. They are governed by the Creative Commons Zero license, which means that they are a part of the public domain." The same page offers "Flac 24b / 96K 1.39 GB" with the 31-track layout in which track 28 merges Variations 27 and 28. That is exactly the release mirrored on IA.
  3. The 2024 snapshot (sha256 `ffd27aef…`) repeats that the recording is "free of copyright (all uses allowed)".
- Caveat: the IA uploader (2016) is a third party. The files carry the artist's release tags and ISRCs and match the first-party release layout and size.
- Bach's composition is public domain. The material is music only, with no personal data.

## Shape and conversion

- Natural record: one complete album track (one variation), left channel, kept whole. Nothing is trimmed or concatenated.
- Selection rule, independent of track length: every third track starting at 03, i.e. tracks 03, 06, …, 30 = Variations 2, 5, 8, 11, 14, 17, 20, 23, 26 and 30 (the Quodlibet).
  - The whole album as left-channel int32 would be 1.89 GB, over the cap.
  - The screener's target was about 300–500 MB.
- Decode: `ffmpeg -i x.flac -map 0:a:0 -vn -f s24le -acodec pcm_s24le -`.
  - No resampling, remixing or dither; the cover art is not mapped.
  - The MD5 of the full decoded stereo stream must equal the STREAMINFO MD5, and decoded frames must equal `total_samples`.
- Representation: each 3-byte left-channel code is sign-extended to int32 LE (byte 3 = 0x00 or 0xFF). This is the same convention as the accepted 24-bit-in-int32 BioSemi EEG and infrasound BDF families.
- The right channel is dropped as a symmetric sibling of the stereo pair.

## Accepted output

- Primary samples: 10
- Primary values: 116,495,362 (1,213.5 s, 0.337 h)
- Primary bytes: 465,981,448
- Minimum sample: 9,043,200 values (t06_var05)
- Median sample: 11,832,320 values
- Maximum sample: 13,406,720 values (t24_var23)
- Per-track range: −2,965,765..3,103,678 (t03) up to −5,614,293..5,955,504. Full scale is ±8,388,608.
- Fraction of values outside ±2^15: 0.9008–0.9405
- Largest low-byte share: 0.00395–0.00397, with all 256 values present (uniform is 0.0039)
- Zero fraction: 0
- Leading or trailing digital silence: none
- Strict v2: verdict OK
  - Own best_bf 2.1523 (top op `zl.delta_int`); production gap +19.03%.
  - Nearest neighbour: local `earthscope_ta_hyperion_infrasound_bdf_i32` (fdist 0.1035, d_bf 0.0482, c_top3 0.1345, gap 0.03%). It is not a clone because c_top3 and gap_compat both fail.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings. The totals above match the manifest and the index.
- `verify.sh`: re-run by the judge, exit 0. For all 10 tracks it re-decoded through the independent ffmpeg s32le path, matched the STREAMINFO MD5, and found the stored samples equal to `left >> 8` byte-exact.
- `build.sh`: uses only local FLACs plus ffmpeg 8.0.3.
- Bytes: struct-decoded three 200k-value windows (start, middle, end) in all 10 files.
  - Sign extension is correct in every word.
  - Means are near zero against sd 6.9k–1.03M.
  - Successive differences are smooth, as expected for oversampled piano.
  - Track tails show a broadband noise floor (d2/d1 ≈ 1.6).
  - LSB parity is ≈ 0.5.
  - A separate 2 s stereo decode of t15 gave L/R correlation 0.28, so the track is not dual-mono.
- Rights: read the local evidence pages; their sha256 matches the pins and the CC0 statements and release format/size are as quoted above. The IA metadata JSON shows the CC0 licenseurl, the creator, and 31 original FLACs. No credential patterns in the scripts.
- Novelty: ran `novelty.py --url` for the IA item and project domain: no URL, registry or downstream match. Ran `--type pcm_audio` with the instrument line and archive: 13 pcm_audio families, none 24-bit integer, no shared instrument line or archive.
- Volume: 10 samples from a 31-track population capped by the 1 GB limit. At 466 MB the output is well above the ~100 MB downstream sub-sample. Accepted 32-bit audio precedent: librivox f32, 7 samples.
