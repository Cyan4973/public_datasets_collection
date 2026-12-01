# Freedoom v0.13.0 (BSD-3-Clause free-content Doom-engine game): Native 8-bit Unsigned PCM Digital Sound Effects (ds*.wav, mono, 11025/22050 Hz), One Sample per Sound Effect, UInt8

- Candidate id: `freedoom_v0130_dmx_sfx_pcm_u8`
- Width: uint8
- Quantity: Audio pressure amplitude stored as 8-bit unsigned linear PCM, where 128 is zero. These are original game sound effects: weapons, monsters, doors, items and ambience, authored by Freedoom contributors and kept 8-bit because the deutex/DMX lump format requires it.
- Source: https://github.com/freedoom/freedoom/tree/v0.13.0/sounds
- Resources: https://raw.githubusercontent.com/freedoom/freedoom/v0.13.0/sounds/dsbarexp.wav, https://github.com/freedoom/freedoom/tree/v0.13.0/sounds, https://raw.githubusercontent.com/freedoom/freedoom/v0.13.0/COPYING.adoc, https://raw.githubusercontent.com/freedoom/freedoom/v0.13.0/sounds/README, https://raw.githubusercontent.com/freedoom/freedoom/v0.13.0/CREDITS
- License: BSD-3-Clause (modified BSD), covering all Freedoom game data including the sounds/ directory
- License evidence: https://raw.githubusercontent.com/freedoom/freedoom/master/COPYING.adoc
- License quote: Copyright © 2001-2024 Contributors to the Freedoom project. All rights reserved. Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met: ...
- Natural record: One sound-effect WAV file, i.e. one RIFF data chunk of mono 8-bit unsigned PCM. Probed records range from about 2.7 KB to 79 KB, so the median is well above 1,000 values.
- Estimated samples: 110
- Estimated primary values: 2,503,000
- Estimated download bytes: 2,600,000
- Estimated primary bytes: 2,503,000
- Decode path: Use curl to fetch the 110 sounds/ds*.wav files pinned to tag v0.13.0. The file list comes from the tag's tree page, where the embedded JSON 'path' entries give totalCount 219 (110 .wav, 108 dp*.txt PC-speaker files and a README). In stdlib Python, walk the RIFF chunks with struct, require a 'fmt ' chunk with format=1 (PCM), channels=1, bits=8 and a rate of 11025 or 22050, then copy the 'data' chunk bytes unchanged as uint8. Record the sample rate as auxiliary metadata. Reject any file that is not 8-bit mono PCM.
- Novelty kind: new_content_same_modality
- Measurement type: pcm_audio
- Instrument line: freedoom_dmx_8bit_game_sfx
- Archive collection: github.com/freedoom
- Novelty evidence: novelty.py --url https://github.com/freedoom/freedoom --terms freedoom doom 'game sound' found no URL matches and no downstream matches. The only term hit is the unrelated p(doom) CoinRun frames recipe. The existing 8-bit pcm_audio families are fsdd_pcm_u8 (8 kHz spoken digits) and asterisk_core_sounds_ulaw_u8 (mu-law telephony prompts), both speech. This is synthesized and recorded game sound effects (gunshots, explosions, monster vocalizations, mechanical sounds) in linear 8-bit at 11/22 kHz. The closest precedent is the modarchive 8-bit tracker instrument samples, which built and scored zlsim OK (nearest family 0.0655). They were rejected only because the artist-level PD claims did not cover third-party samples. Freedoom instead carries a project-wide BSD-3 grant on the exact files.
- Homogeneity: One producer and one format: all files are deutex/DMX-compatible 8-bit unsigned mono PCM, and the sounds README requires 8-bit PCM. Probed headers (19 of 110) were all format 1, mono, 8-bit: 10 at 22050 Hz and 9 at 11025 Hz. The quantization lattice and unit are identical across rates. If the judge objects to two rates, the builder can split by rate or keep the larger group. PC-speaker dp*.txt files are excluded.
- Risks: (1) Volume is small, about 2.5 MB, but that is the whole natural population and download is roughly equal to what is kept. It clears the floor easily: about 2.5M values and a median above 10k values. (2) zlsim: same 8-bit PCM modality as fsdd_pcm_u8. Game SFX are loud, normalized and clipping-heavy, and the tracker-sample precedent scored OK, but the result is not guaranteed. (3) Rights: the grant is a BSD-3 copyright licence from contributors. Freedoom's policy forbids non-free material, but individual sounds may derive from external CC0 recordings. The builder should note CREDITS and check for any per-sound third-party attributions. (4) BSD-3 requires keeping the notice, so the recipe should cite COPYING.adoc. (5) The GitHub REST API was rate-limited during probing; discovery should use the tag tree HTML or a pinned file list rather than api.github.com.
- Probe evidence: HEAD on raw.githubusercontent.com/freedoom/freedoom/v0.13.0/sounds/dsbarexp.wav returned HTTP 200 with content-length 22502. HEADs on all 110 tag-pinned WAVs summed to 2,508,410 bytes. 64-byte range GETs on 19 files returned RIFF headers that were all PCM, mono, 8-bit, at 22050 Hz (10 files) or 11025 Hz (9 files). The tree page at tag v0.13.0 lists totalCount 219 entries, 110 of them .wav. COPYING.adoc contains the BSD-3 text, and sounds/README states that the effects must be 8-bit PCM.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_160029_296450.jsonl`).
