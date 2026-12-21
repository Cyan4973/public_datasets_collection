# Sleep-EDF Database Expanded (PhysioNet sleep-edfx 1.0.0, ODC-By 1.0), Sleep Cassette Study: Manually Scored Rechtschaffen & Kales Sleep-Stage Hypnograms as Per-30-s-Epoch Stage Codes (0 W, 1-4 = NREM stages 1-4, 5 REM, 6 movement time, 9 unscored '?'), Whole Recording (~20 h ambulatory PSG incl. wake bookends), One Subject-Night Hypnogram per Sample (all 153 SC*-Hypnogram.edf files), UInt8

- Candidate id: `physionet_sleep_edfx_cassette_rk_hypnogram_stage_codes_u8`
- Width: uint8
- Quantity: Sleep stage per 30-second epoch, scored by trained technicians from Fpz-Cz/Pz-Oz EEG, EOG and submental EMG under the R&K manual. The EDF+ annotation runs are expanded into an epoch-by-epoch stage code sequence, with R&K numeric stages kept as 1-4.
- Source: https://physionet.org/content/sleep-edfx/1.0.0/
- Resources: https://physionet.org/files/sleep-edfx/1.0.0/sleep-cassette/, https://physionet.org/files/sleep-edfx/1.0.0/sleep-cassette/SC4001EC-Hypnogram.edf, https://physionet-open.s3.amazonaws.com/sleep-edfx/1.0.0/sleep-cassette/SC4001EC-Hypnogram.edf
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0)
- License evidence: https://physionet.org/content/sleep-edfx/1.0.0/
- License quote: Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0
- Natural record: One subject-night hypnogram file (SCxxxxEx-Hypnogram.edf), i.e. one complete scored PSG recording
- Estimated samples: 153
- Estimated primary values: 405,000
- Estimated download bytes: 720,000
- Estimated primary bytes: 405,000
- Decode path: Pure stdlib: parse the EDF+ header (256 + 256*ns bytes, with 'EDF+C' in the reserved field and one 'EDF Annotations' signal), then split the data record into TALs ('+onset\x15duration\x14label\x14\x00'). For each 'Sleep stage X' or 'Movement time' TAL, emit duration/30 epochs of the code (W->0, 1..4->1..4, R->5, Movement time->6, ?->9), checking that onsets are contiguous and durations are multiples of 30 s. Pin the mapping in the manifest as a derived operational numeric stage code.
- Novelty kind: new_quantity
- Measurement type: sleep_stage_hypnogram
- Instrument line: Manual R&K scoring of ambulatory PSG (Fpz-Cz/Pz-Oz EEG, horizontal EOG, submental EMG), Sleep-EDF cassette recorder, Leiden
- Archive collection: physionet
- Novelty evidence: novelty.py --terms hypnogram 'sleep stage' sleep-edf returns nothing in recipes, registry, ledger, downstream or downstream_registry. The vocabulary has no sleep or hypnogram type. The only 'sleep' hit is dandi_000041 spike snippets (i16). --type sleep_stage_hypnogram --archive physionet: 0 and 0. Nearby local categorical timelines (uci_mhealth_activity_state, metropt3 digital states, mitbih beat annotation codes) are other processes: activity labels with very long runs, compressor binary states, per-beat symbols.
- Homogeneity: Sleep Cassette arm only: 153 files from 78 healthy subjects aged 25-101, the same ambulatory recorder, the same lab (Leiden) and the same R&K scoring protocol. The 44 Sleep Telemetry (temazepam, in-hospital, night-only) hypnograms are left out as a different recording regime. One quantity on one fixed code set and one 30-s epoch lattice. Each record has a long wake run at the start and end plus 90-min NREM/REM cycles with short stage alternations, as the SC4001 probe shows.
- Risks: (1) The stage labels are categorical text in EDF+ TALs, so the judge may call the integer coding an arbitrary remap. Defence: R&K stages 1-4 are native ordinal numbers, and W=0/REM=5 is the field-standard coding (ISRUC, MASS, etc.). Declare it as derived_operational_numeric. (2) Small family (about 0.4 MB primary), though above floor: median about 2,600 epochs per sample, 100 KB total. (3) Wake dominates the ~20 h records (the SC4001 probe opens with a 1,021-epoch W run), so per-file W fill can approach 65-75%. Check the 80% fill warning at build. (4) Strict v2 could pair it with other low-cardinality run-heavy state streams. Its cyclic ultradian structure and stage-alternation statistics are distinct, but this is unproven.
- Probe evidence: The sleep-cassette directory listing has 153 *-Hypnogram.edf links (sleep-telemetry has 44). physionet.org/files redirects (302) to physionet-open.s3.amazonaws.com, which answers HTTP 200 with Content-Length 4,620 for SC4001EC-Hypnogram.edf. A 1,200-byte range GET shows 'EDF+C' and one 'EDF Annotations' signal, then TALs '+0 30630 Sleep stage W', '+30630 120 Sleep stage 1', '+30750 390 Sleep stage 2', '+31140 30 Sleep stage 3', ... with contiguous onsets and 30-s multiple durations. The content page shows ODC-By v1.0 and DOI 10.13026/C2X676.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_062451_565781.jsonl`).
