# internetarchive_librivox_hires_speech_f32

Seven complete LibriVox chapter recordings read by Geoffrey Edwards. Each one
is a native **IEEE float32, mono, 192 kHz** master that the reader uploaded to
the Internet Archive. Every sample is one whole chapter: the data-chunk
payload, copied unchanged as raw little-endian float32.

| | |
|---|---|
| Samples | 7 chapters (4 from *Divine Names* by Pseudo-Dionysius, 3 from *Buddhist Psalms* by Shinran) |
| Values | 228,480,000 float32 (19.8 min at 192,000 Hz) |
| Primary bytes | 913,920,000 |
| Download | 913,931,228 B of audio, plus about 1 MB of metadata and evidence |
| Recorder | Sound Devices MixPre-3 II, serial TE14241654, firmware 9.02.1544 (from the `bext` chunk of the 6 files that have one) |

## Source and selection

- Items: <https://archive.org/details/pseudodionysius> (2026-08-28) and
  <https://archive.org/details/buddhistpsalms> (2026-04-16), both uploaded by
  edwards.geoffrey@gmail.com.
- `discover.sh` lists all 82 audio items of this uploader. They hold 482
  `.w64`/`.wav` files. Grouped by byte rate:
  - 153 files at 768,000 B/s (32-bit mono 192 kHz)
  - 140 files at 576,000 B/s (24-bit), excluded
  - 137 files at 88,200 B/s (16-bit/44.1 kHz), excluded
- The 2013-2014 float uploads are also excluded, because they come from an
  older production chain.
- From the 2024-2026 float items (pseudodionysius, buddhistpsalms, yiking,
  kojiki, greatlearning), the recipe takes the smallest chapters first while
  the primary total stays under 1 GB. That gives 7 chapters. The 8th smallest,
  `divinenames_21` (182 MB), would push the total past the cap.
- A 1 KiB head range read and a tail range read checked each selected file:
  fmt tag 3, 1 channel, 192000 Hz, 768000 B/s, block align 4, 32 bits. The
  data offset and length were checked the same way.
- Header checks found two layouts:
  - **Wave64**: `fmt`, `bext` (absent in `buddhistpsalms_12`), `data`, then a
    trailing W64 `list` chunk.
  - **RIFF/WAVE** (`buddhistpsalms_05_shinran.WAV`): `JUNK`, `fmt`, `bext`,
    `data`, then `cue`, `LIST`, `smpl`, `LIST`, `JUNK`, `iXML`, `acid`.
- Small mid-file probes of all 7 show the same regime:
  - no exact zeros
  - about 99.9% of values are distinct
  - only about 0.1-4% of values lie on the 24-bit lattice, so the data is
    float-processed rather than widened integers
- `scripts/pinned_files.tsv` pins name, size, IA md5 and sha1, container,
  data offset and data length for each file.

## Rights

- Both items declare `licenseurl` =
  <https://creativecommons.org/publicdomain/mark/1.0/>. Their description
  reads "High-resolution WAV64 version of the LibriVox.org public domain
  audiobook."
- The official LibriVox IA items for the same books carry the same Public
  Domain Mark and credit "Read in English by Geoffrey Edwards":
  - `divinenames_2608_librivox` (uploader info@librivox.org)
  - `buddhistpsalms_2603_librivox` (uploader info@librivox.org)
- LibriVox's policy page (<https://librivox.org/pages/public-domain/>) states
  that "all our recordings are public domain". It also notes that this is
  certain in the USA and may differ elsewhere.
- `download.sh` re-checks all of these statements on every run.

## Scripts

- `download.sh`:
  - runs the parser self-test
  - fetches the item metadata, the official LibriVox item metadata and the
    policy page, and checks rights and pins
  - fetches each audio file with `curl -C -` and stall-based limits (no
    `--max-time` on the large files)
  - checks size and md5, then checks the header regime and data-chunk
    position
- `build.sh`:
  - uses local files only
  - `scripts/build_samples.py` walks each container with
    `scripts/wavecodec.py`
  - copies the data payload byte for byte to
    `samples/<id>/edwards_read_speech_pcm_f32_192k_mono/<sample_id>.bin`
  - writes `index/<id>/samples.jsonl` with stored-float32 min/max, rms, zero
    count, distinct values in the first 1M, 24-bit-lattice fraction and sha256
- `verify.sh`:
  - `scripts/verify_samples.py` uses its own chunk walker and compares every
    stored sample byte for byte with the source data chunk
  - recomputes the statistics from the stored float32 values
  - re-applies the degeneracy policy
  - checks that the manifest totals match the realized output
- Degeneracy policy, identical in build and verify: any of the following is
  fatal.
  - NaN or Inf values
  - an all-zero or constant chapter
  - more than 50% zero values
  - rms below 1e-4
  - a peak beyond ±16
  - fewer than 10,000 distinct values among the first 1,000,000
- `python3 scripts/wavecodec.py selftest` exercises synthetic files:
  - Wave64 with fmt/bext/data/list chunks and an unpadded final chunk
  - RIFF with JUNK, an odd-sized bext, data and acid
  - 8 regime rejections: PCM tag, stereo, 24-bit and 96 kHz, each in both
    layouts
  - 6 structural rejections

## Caveats

- **Few, large samples.** Chapters are 76-180 MB each, so the 1 GB cap admits
  only 7 whole natural records. They are never truncated or tiled.
- **Breadth risk.** At 192 kHz, everything above about 20 kHz is mostly
  recorder noise floor. At the byte level the family may sit close to other
  oversampled float32 waveforms (GWOSC strain, DAS). `zlsim` decides.
- **Leading and trailing room tone** is kept as recorded.
- **One deliberate departure from a single container type:** one chapter is a
  RIFF `.WAV` rather than Wave64. Its fmt block and recorder are identical,
  and only the container wrapper differs.
