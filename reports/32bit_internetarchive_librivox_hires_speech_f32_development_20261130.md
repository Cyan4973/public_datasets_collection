# LibriVox hi-res read-speech float32 development

## Outcome

Accepted `internetarchive_librivox_hires_speech_f32`: seven whole LibriVox chapter recordings read by Geoffrey Edwards, published on the Internet Archive as high-resolution masters. Each is native IEEE-754 float32, mono, 192 kHz, in Wave64 or RIFF/WAVE. Each sample is one chapter: the WAVE data-chunk payload copied bit-identical.

This is the corpus's first float PCM audio family. Speech is already in the corpus at 16 bits (`librispeech_dev_clean_i16`, 16 kHz int16), and PCM audio exists at 8 and 16 bits. The novelty is therefore new content in a known modality (native 32-bit-float studio capture at 192 kHz), not a new modality.

## Source and rights

- Items: `pseudodionysius` (published 2026-08-28) and `buddhistpsalms` (2026-04-16), uploader edwards.geoffrey@gmail.com.
- License: both items carry `licenseurl` https://creativecommons.org/publicdomain/mark/1.0/ and the description "High-resolution WAV64 version of the LibriVox.org public domain audiobook."
- Corroboration:
  - The official LibriVox IA items `divinenames_2608_librivox` and `buddhistpsalms_2603_librivox` (uploader info@librivox.org) carry the same mark and credit "Read in English by Geoffrey Edwards".
  - The LibriVox policy page states "all our recordings are public domain (definitely in the USA, and maybe in your country as well)".
- `download.sh` re-checks all of these on every run, plus the pinned name, size, md5 and sha1 of each file.
- Source texts: translations from 1920-1921.

## Shape and conversion

- Selection (`discover.sh`):
  - The uploader's 82 items hold 482 .w64/.wav files. Of these, 153 run at 768,000 B/s (32-bit mono 192 kHz).
  - Excluded as different regimes: the 24-bit/192 kHz uploads, the 16-bit/44.1 kHz uploads and the 2013-14 float uploads.
  - From the 2024-26 float items, chapters are taken smallest-first while the primary total stays at or below 1 GB. That gives 7; the 8th, `divinenames_21` at 182 MB, would exceed the cap.
- Containers:
  - 6 Wave64 files: 16-byte GUID ids, uint64 sizes that include the header, 8-byte alignment.
  - 1 RIFF/WAVE file, `buddhistpsalms_05_shinran.WAV`, with JUNK, bext, cue, LIST, smpl, iXML and acid chunks.
- Codec: a pure-stdlib walker that runs a self-test on every download and build (both layouts, 14 rejection cases).
- Build requirements: fmt tag 3, 1 channel, 192000 Hz, 768000 B/s, block align 4, 32 bits. The data offset and length must equal the pins.
- Payload: copied byte for byte. Nothing is resampled, rescaled, trimmed or tiled. Leading and trailing room tone are kept.
- Degeneracy policy, identical in build and verify: NaN/Inf, all-zero or constant, more than 50% zeros, rms below 1e-4, |peak| above 16, or fewer than 10k distinct values in the first 1M are fatal.

## Accepted output

| sample | container | values | s | min | max | rms | zeros |
|---|---|---|---|---|---|---|---|
| divinenames_40_dionysius | w64 | 19,008,000 | 99 | -0.7951 | 0.4371 | 0.0587 | 4 |
| divinenames_29_dionysius | w64 | 22,080,000 | 115 | -0.8779 | 0.5467 | 0.0661 | 1 |
| buddhistpsalms_05_shinran | riff | 32,256,000 | 168 | -0.7490 | 0.4839 | 0.0569 | 4 |
| divinenames_39_dionysius | w64 | 33,792,000 | 176 | -0.8574 | 0.5520 | 0.0596 | 3 |
| buddhistpsalms_11_shinran | w64 | 36,096,000 | 188 | -0.9381 | 0.8556 | 0.0589 | 6 |
| buddhistpsalms_12_shinran | w64 | 40,320,000 | 210 | -0.8604 | 0.5696 | 0.0655 | 7 |
| divinenames_20_dionysius | w64 | 44,928,000 | 234 | -0.8677 | 0.5251 | 0.0581 | 4 |

- Primary samples: 7
- Primary values: 228,480,000. Median sample: 33,792,000 values.
- Primary bytes: 913,920,000. Audio download: 913,931,228 B.
- Duration: 1190 s
- zlsim: verdict OK. Nearest is downstream `era5_v_wind_pressure_levels_f32` (distance 0.0622, loss 0.0166), then `era5_u_wind_pressure_levels_f32` (distance 0.0654).

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0 in 20 s. It confirmed every stored sample is byte-identical to its source data chunk, that sha256, min/max and rms match the index, and that the manifest totals match.
- Float honesty, from about 1.1M strided values per chapter:
  - 1.7-2.6% on the 24-bit lattice and about 0.0001 on the 16-bit lattice, which is what genuine float gives at a median |x| of about 4e-3.
  - Low 4 mantissa bits uniform (0.062-0.063 per bin).
  - Conclusion: native float, not widened int24.
- Spectra: 4096-point Hann FFT over speech windows of each chapter.
  - Energy concentrated below 4 kHz, then a smooth roll-off.
  - No cutoff at 22.05, 24 or 48 kHz, so no chapter is upsampled.
  - Noise floor about -88 dB re peak above 50 kHz.
  - The profile is the same for all 7 chapters.
- Signal character: lag-1 autocorrelation 0.9996. 8-33% of 10 ms windows are pauses (rms below 1e-3). No clipping.
- Duplicates: none. No 64k-value block repeats within or between samples.
- Recorder: the bext chunk of 6 files names "SoundDev: MixPre-3 II TE14241654", firmware 9.02.1544, recorded 2025-11-17 to 2026-05-28. `buddhistpsalms_12` has no bext. Every chapter's length is an exact whole number of seconds, which shows consistent DAW-edited renders.
- Rights: the judge read the downloaded IA metadata for all four items and the LibriVox policy text. No credentials appear in any script.
- Novelty:
  - `novelty.py --url/--terms` found no librivox, w64 or Edwards matches anywhere; the only overlap is the shared archive.org host.
  - `--type pcm_audio` lists 11 families, all 8- or 16-bit.
  - The 32-bit list contains no audio family.
- Caveats:
  - The 1 GB cap limits the count to 7 samples, and whole records may not be tiled.
  - Public-domain status is certain in the USA, per LibriVox.
  - Content above about 20 kHz is mostly recorder noise floor.
