# The Mod Archive Public-Domain-Licensed Tracker Modules (ProTracker MOD + FastTracker XM): Native 8-bit Signed PCM Instrument Samples, Int8

- Candidate id: `modarchive_pd_tracker_8bit_instrument_samples_i8`
- Width: int8
- Quantity: Signed 8-bit PCM amplitudes of tracker instrument samples: drum hits, synth and chip waveforms, sampled instruments, often with loop regions. These are native 8-bit audio data. MOD samples are raw two's-complement; XM 8-bit samples are delta-coded and decoded back to absolute int8.
- Source: https://modarchive.org/index.php?request=view_by_license&query=publicdomain
- Resources: https://modarchive.org/index.php?request=view_by_license&query=publicdomain&page=1, https://api.modarchive.org/downloads.php?moduleid=195782, https://modarchive.org/index.php?faq-licensing
- License: Public domain (per-module 'Public Domain license' attribution on The Mod Archive)
- License evidence: https://modarchive.org/index.php?faq-licensing
- License quote: FAQ: "Who owns the copyrights to the modules? The composers do - unless the Public Domain license attribution has been specifically attributed in which case you are free to do with the module whatever you like." Each of the 210 MOD/XM module pages probed reads "Licensed under the Public Domain license".
- Natural record: One instrument sample (one PCM waveform of a module), grouped per module file: one sample per module holding its 8-bit samples in header order, with per-instrument offsets in the index. Skip zero-length and 16-bit XM samples.
- Estimated samples: 210
- Estimated primary values: 40,000,000
- Estimated download bytes: 75,000,000
- Estimated primary bytes: 40,000,000
- Decode path: curl each module via api.modarchive.org/downloads.php?moduleid=N (anonymous, Content-Disposition filename; no range support, files 10 KB-2 MB). MOD: 1084-byte header (31 sample headers with big-endian word lengths, 'M.K.'/'xCHN' signature, pattern count from the order table) → patterns → raw int8 sample data. XM: 'Extended Module:' header → patterns → instruments → sample headers (type bit 4 = 16-bit, skipped) → delta-decode int8. Pure stdlib struct. Pin the module id list, MD5s (shown on module pages) and sizes.
- Novelty kind: new_source
- Measurement type: tracker_instrument_sample
- Instrument line: Amiga ProTracker / FastTracker 2 module instrument samples (8-bit signed PCM)
- Archive collection: The Mod Archive (modarchive.org) Public Domain license subset
- Novelty evidence: novelty.py --url https://modarchive.org/ returned no match, and there are no registry or ledger hits for modarchive/tracker/protracker. pcm_audio exists at 8 bits only as asterisk G.711 mu-law prompts and FSDD 8-bit unsigned speech (local and downstream), both speech at 8 kHz. This is music-instrument waveform material, signed, from a different generation process (looped synthetic and sampled instruments).
- Homogeneity: One quantity: signed 8-bit PCM instrument sample amplitude. Limit to the 53 PD MOD and 157 PD XM modules. Exclude IT (681 PD modules, mostly 16-bit 44.1 kHz and IT214-compressed samples, a different regime), S3M (unsigned), MPTM/MO3/DBM, and all 16-bit XM samples. Sample rates vary per instrument, which is inherent to the format.
- Risks: Rights: the PD dedication is attributed per module by the artist, but some old modules may embed samples ripped from commercial sample CDs or synths, so the judge may question the rights to the sample payload. Volume is modest (~40 MB primary, the whole PD MOD/XM population). Many short loops and near-silent tails, plus possible duplicate stock samples across modules (dedupe by hash suggested). zlsim could find it near fsdd_pcm_u8, although signed versus unsigned centring and the music/synth waveforms differ. The site rate-limits poorly behaved clients, so download sequentially.
- Probe evidence: Paged view_by_license&query=publicdomain (23 pages): 910 PD modules (681 IT, 157 XM, 53 MOD, 7 S3M, 6 MPTM, 4 MO3, 2 DBM). Fetched the 210 MOD/XM module pages: every one says 'Licensed under the Public Domain license'. Uncompressed sizes total 18.6 MB (MOD) and 53.9 MB (XM). HEAD on api.modarchive.org/downloads.php?moduleid=211479 returns 200 application/octet-stream with Content-Length and a filename. One PD IT module downloaded and parsed (IMPM, 6 IMPS headers) shows modern IT is mostly 16-bit, which is why IT is excluded.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_235532_167065.jsonl`).
