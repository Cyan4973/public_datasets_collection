# The Open Goldberg Variations (Kimiko Ishizaka, 2012, CC0, Internet Archive): Studio Solo-Piano Recording, Native 24-bit / 96 kHz PCM Decoded Bit-Exact from Original FLAC, Left Channel per Track, Sign-Extended Int32

- Candidate id: `ia_open_goldberg_ishizaka_24bit_piano_pcm_i32`
- Width: int32
- Quantity: Microphone acoustic pressure as 24-bit linear PCM sample codes (studio piano recording, 96 kHz), one channel (left) per track
- Source: https://archive.org/details/OpenGoldbergVariations
- Resources: https://archive.org/metadata/OpenGoldbergVariations, https://archive.org/download/OpenGoldbergVariations/Kimiko%20Ishizaka%20-%20J.S.%20Bach-%20-Open-%20Goldberg%20Variations%2C%20BWV%20988%20%28Piano%29%20-%2001%20Aria.flac
- License: CC0 1.0 Universal (public domain dedication)
- License evidence: https://archive.org/metadata/OpenGoldbergVariations/metadata
- License quote: licenseurl: http://creativecommons.org/publicdomain/zero/1.0/ ; description: 'the first high-quality studio recording and score of J.S. Bach's Goldberg Variations that could be used, shared, and modified as desired: a truly "open" approach to music.'
- Natural record: One complete track (aria or one variation) of the album, left channel, full length including room tone
- Estimated samples: 21
- Estimated primary values: 229,333,440
- Estimated download bytes: 684,452,305
- Estimated primary bytes: 917,333,760
- Decode path: curl the pinned original 24-bit FLACs (IA metadata md5/size pinned) -> ffmpeg -i x.flac -map_channel 0.0.0 (or -af pan=mono|c0=c0) -f s32le -acodec pcm_s32le (ffmpeg is already used by accepted musopen_chopin_solo_piano_pcm_i16), then arithmetic right shift by 8 in stdlib Python to restore native 24-bit codes sign-extended to int32; verify against FLAC STREAMINFO MD5 by re-decoding both channels at s24. All 31 tracks are 96000 Hz, 2 ch, 24 bps (header-probed Aria: 28,753,920 frames = 299.52 s). Keep the 21 shortest tracks so left-channel int32 stays under ~0.95 GB.
- Novelty kind: new_content_same_modality
- Measurement type: pcm_audio
- Instrument line: studio_stereo_piano_recording_24bit_96k
- Archive collection: internet_archive_open_goldberg
- Novelty evidence: novelty.py --url archive.org/details/OpenGoldbergVariations: no URL matches. pcm_audio at 32 bits is only internetarchive_librivox_hires_speech_f32 (192 kHz float speech); downstream 32-bit has edwards_read_speech_pcm_f32_192k_mono only. No 24-bit integer PCM audio at any width (other 24-bit int32 families are BioSemi EEG, OOI CTD counts, MER Moessbauer). Musopen Chopin piano exists at 16 bit/44.1 kHz from a different source; this is a 24-bit/96 kHz studio master, a different representation and scale regime.
- Homogeneity: Single performer, single studio production, one instrument, one sample rate (96 kHz) and bit depth (24) across all tracks; one channel (left) per series, so no interleaved stereo and no symmetric right-channel sibling.
- Risks: Strict v2: 24-bit audio sign-extended to int32 may land near openneuro_ds002778_biosemi_rest_eeg_counts_i32 or seismic_waveform_i32. Piano at 96 kHz is heavily oversampled (smooth, highly predictable) with a noisy low byte, so its regime differs from EEG offsets, but this is unproven. Choosing tracks by length biases toward faster variations; the builder may prefer a different subset of about 0.9 GB. The sample count (21) is capped by the 1 GB limit.
- Probe evidence: IA metadata API: 31 FLAC files, 1,388,680,423 bytes, 4,929.57 s total, all format '24bit Flac', source=original. Range GET of the first 4 KB of 01 Aria.flac: fLaC STREAMINFO sr=96000 ch=2 bps=24 total=28,753,920. One-byte range GET with -L returned HTTP 206. Item licenseurl = CC0 1.0.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_044725_783589.jsonl`).
