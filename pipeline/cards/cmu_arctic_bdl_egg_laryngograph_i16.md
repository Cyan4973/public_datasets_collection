# CMU ARCTIC BDL WAVEGG Release: Simultaneous Electroglottograph (EGG/Laryngograph) Channel of 1132 Read-Speech Utterances, 32 kHz Native PCM16 (Int16)

- Candidate id: `cmu_arctic_bdl_egg_laryngograph_i16`
- Width: int16
- Quantity: Electroglottograph signal: transverse electrical admittance across the larynx (vocal-fold contact area) recorded by a laryngograph at the same time as the microphone signal. Signed 16-bit PCM codes in the second channel of each 2-channel 32 kHz WAV.
- Source: http://festvox.org/cmu_arctic/
- Resources: http://festvox.org/cmu_arctic/cmu_arctic/orig/cmu_us_bdl_arctic-WAVEGG.zip, http://festvox.org/cmu_arctic/cmu_arctic/orig/, http://festvox.org/cmu_arctic/cmu_arctic/cmu_us_bdl_arctic/COPYING
- License: CMU ARCTIC permissive license (BSD-like): free for any purpose, commercial or otherwise, with attribution and notice retention
- License evidence: http://festvox.org/cmu_arctic/cmu_arctic/cmu_us_bdl_arctic/COPYING
- License quote: This voice is free for use for any purpose (commercial or otherwise) subject to the pretty light restrictions detailed below. ... Permission to use, copy, modify, and licence this software and its documentation for any purpose, is hereby granted without fee, subject to the following conditions: 1. The code must retain the above copyright notice ... 2. Any modifications must be clearly marked as such. 3. Original authors' names are not deleted.
- Natural record: One utterance: the de-interleaved EGG channel of one orig/arctic_[ab]NNNN.wav (2-channel, 32000 Hz, 16-bit PCM). Median about 95k EGG samples per utterance (about 3 s).
- Estimated samples: 1,132
- Estimated primary values: 108,000,000
- Estimated download bytes: 379,550,478
- Estimated primary bytes: 216,000,000
- Decode path: curl the single zip (Range supported, 379,550,478 bytes, 1137 entries). Python stdlib zipfile reads each deflated orig/*.wav (method 8). Walk the RIFF chunks (fmt: PCM tag 1, 2 channels, 32000 Hz, 16 bits) and read the data chunk with array('h'). Keep channel index 1 (EGG) as little-endian int16. Channel 0 is the speech microphone; drop it, since pcm_audio speech is already well covered. Self-test channel identity per file: EGG has a lower mean |delta| and a slow DC drift. In the probed a0001, ch1 mean|diff| was 113.6 vs 304.8 for speech.
- Novelty kind: new_modality
- Measurement type: electroglottography
- Instrument line: laryngograph_egg_cmu_arctic
- Archive collection: festvox.org/cmu_arctic
- Novelty evidence: novelty.py --url on the WAVEGG zip returned no URL matches. Term hits for 'egg'/'arctic' are false positives only (kegg_hsa_genes, Landsat 'arctic' biome). The vocabulary has no electroglottography or laryngograph type. pcm_audio covers airborne microphone audio, surface_biopotential covers ECG/EMG/EHG, and clinical_monitor_waveform covers PPG/ICP. EGG is a distinct electrical-impedance transducer of vocal-fold contact, with quasi-periodic glottal pulses (sharp closing edges, slow opening) on a drifting baseline.
- Homogeneity: One speaker (bdl, US male), one recording session and rig, one laryngograph, a fixed 32 kHz/16-bit format, and only the EGG channel. Do not mix in the jmk/slt WAVEGG zips (different speakers and F0 regimes, different sessions) unless kept as separate families.
- Risks: About 180 of 113k samples clip at -32768 in the probed file (light saturation, documented). zlsim could match the EGG to a smooth oversampled physiological int16 family (for example CHARIS ICP or BIDMC PPG), but EGG runs at 32 kHz with glottal-cycle periodicity, so distinct delta statistics are likely. Channel order should be verified per file, not assumed. The festvox.org host is plain HTTP; pin size and per-member CRC from the central directory.
- Probe evidence: HEAD 200, Accept-Ranges: bytes, Content-Length 379550478. Tail range read of the central directory: 1137 entries, orig/arctic_a0001.wav deflate 405,577 -> 451,884 bytes, total uncompressed 432,246,492. Range-fetched member a0001 (406 KB) and inflated it: RIFF fmt (1, 2 ch, 32000 Hz, 128000 B/s, align 4, 16 bit), 112,960 frames. ch0 range -15829..18654 (speech). ch1 range -32768..29408, 38,739 distinct values, glottal-pulse waveform. COPYING fetched from the unpacked bdl directory.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_044817_292795.jsonl`).
