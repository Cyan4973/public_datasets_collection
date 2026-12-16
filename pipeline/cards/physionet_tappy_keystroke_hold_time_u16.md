# PhysioNet Tappy Keystroke Data v1.0.0 (ODC-By 1.0): Free-Living Per-Keystroke Key Hold Times of 227 Typists (Parkinson's and Control) Logged by the Tappy Windows App, Native Fixed-Point 0.1 ms Values as UInt16 (on a ~3.906/7.8125 ms PC-Timer Lattice)

- Candidate id: `physionet_tappy_keystroke_hold_time_u16`
- Width: uint16
- Quantity: Key hold time per keystroke: time between press and release of the current key, logged as 'mmmm.m' milliseconds. It is emitted as an integer count of 0.1 ms (the lossless fixed-point value of the 1-decimal text), so a value of 781 means 78.1 ms.
- Source: https://physionet.org/content/tappy/1.0.0/
- Resources: https://physionet.org/files/tappy/1.0.0/Archived-Data.zip, https://physionet-open.s3.amazonaws.com/tappy/1.0.0/Archived-Data.zip, https://physionet.org/files/tappy/1.0.0/SHA256SUMS.txt
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0)
- License evidence: https://physionet.org/content/tappy/1.0.0/
- License quote: Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0
- Natural record: One per-user monthly log file 'Tappy Data/<UserKey>_<YYMM>.txt' (tab-separated keystroke lines). The ZIP holds 621 such files with median 188 KB (~3,000 keystrokes). Emit one sample per file with at least 1,000 valid keystrokes (~459 files).
- Estimated samples: 459
- Estimated primary values: 8,800,000
- Estimated download bytes: 89,176,393
- Estimated primary bytes: 17,600,000
- Decode path: curl -L the single 89,176,393-byte ZIP (302 to physionet-open S3; Range supported) and check SHA256SUMS. Python zipfile reads each member, and csv-style tab splitting takes column 5 (HoldTime 'dddd.d'). Parse exactly as a decimal string into int tenths of a millisecond (no float). Reject malformed lines (the archive has some garbled rows) and holds above 6553.5 ms, documented as a missing-value policy. Write little-endian uint16 in file order.
- Novelty kind: new_modality
- Measurement type: keystroke_dynamics_timing
- Instrument line: Tappy Windows keystroke-timing logger (Adams 2017), consumer PC keyboards, free-living typing
- Archive collection: physionet.org/content/tappy
- Novelty evidence: novelty.py --url https://physionet.org/content/tappy/1.0.0/ matches the host only; no Tappy file appears in any recipe. Terms 'keystroke', 'hold time' and 'typing' have zero hits in recipes, registry, ledger and downstream. --type keystroke_dynamics_timing has no members. The closest type, ui_pointer_trace (mouse traces, f32), is a different process. The regime is a very low-cardinality, skewed timing lattice: about 100 distinct hold values in a 31,549-keystroke file, with 70.3/78.1/85.9/62.5 ms dominant, i.e. multiples of 1/256 s. That is a structured discrete 16-bit stream, not a smooth waveform.
- Homogeneity: One quantity (key hold duration), one unit (0.1 ms), one logger app and the same lattice semantics. Per-PC timer resolution may differ (3.906 vs 7.8125 ms granularity), but the unit and generation process are identical. Latency and flight times are excluded: they need more than u16 at 0.1 ms, and flight can be negative. Date, hand and direction columns are proxies and are not emitted.
- Risks: (1) Health-adjacent human data: subjects are anonymised 10-character keys and no typed text is recorded, only L/R/S hand codes and timings. The data are PhysioNet open-access under ODC-By, but the judge may still look at it. (2) Some files are garbled or nearly empty (59-118 B members); the builder must validate line structure. (3) Modest total size (~18 MB), though above floors with a median of ~3,000 values. (4) Strict v2 may find low-cardinality u16 neighbours (e.g. RR intervals on a Holter lattice, physionet_rr_healthy_holter_intervals_u16 in the pipeline). Hold-time distribution (60-130 ms peak, 1/256 s lattice) differs from RR (~600-1000 ms, 7.8 ms lattice), but nobody has measured it.
- Probe evidence: HEAD on physionet.org/files/tappy/1.0.0/Archived-Data.zip returns 302 to physionet-open.s3.amazonaws.com, then 200 with Content-Length 89,176,393. A 300 KB range prefix inflated the first member 0EA27ICBLF_1607.txt (8,415,612 B uncompressed): lines like '0EA27ICBLF 160722 18:41:04.336 L 0101.6 LL 0234.4 0156.3'. 31,549 parsed keystrokes gave 102 distinct hold values; top values were 0070.3 (3449), 0078.1 (3173), 0085.9 (3036) and 0062.5 (2268). A 400 KB tail range read the central directory: 623 entries, 621 files, 549,701,714 B uncompressed, median 188,060 B, 459 files of at least 40 KB.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_034343_648968.jsonl`).
