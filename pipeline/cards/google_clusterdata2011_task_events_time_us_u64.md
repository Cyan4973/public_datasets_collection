# Google Borg Cluster Trace 2011 (clusterdata-2011-2, CC BY 4.0) Task Events: Per-Event Scheduler Timestamps (SUBMIT/SCHEDULE/EVICT/FAIL/FINISH/KILL/LOST/UPDATE, microseconds since trace start), One task_events Part File per Sample, Native Integer as UInt64

- Candidate id: `google_clusterdata2011_task_events_time_us_u64`
- Width: uint64
- Quantity: Scheduler event time of each task state transition in the Borg cell, in integer microseconds since 600 s before trace start (column 1 'time' of task_events). Values run about 6e8 to 2.5e12 µs, so they use the upper 32 bits for almost the whole 29-day trace. Events in a part are time-ordered at 1 µs resolution and arrive in bursts: a 28k-event probe from part 100 had zero non-positive gaps, a median gap of 14 µs and a largest gap of 9.2 s.
- Source: https://github.com/google/cluster-data/blob/master/ClusterData2011_2.md
- Resources: https://storage.googleapis.com/clusterdata-2011-2/task_events/part-00000-of-00500.csv.gz, https://storage.googleapis.com/storage/v1/b/clusterdata-2011-2/o?prefix=task_events/, https://storage.googleapis.com/clusterdata-2011-2/MD5SUM, https://storage.googleapis.com/clusterdata-2011-2/schema.csv
- License: CC-BY-4.0
- License evidence: https://raw.githubusercontent.com/google/cluster-data/master/ClusterData2011_2.md
- License quote: The data and trace documentation are made available under the [CC-BY](https://creativecommons.org/licenses/by/4.0/) license. By downloading it or using them, you agree to the terms of this license.
- Natural record: One task_events part file (part-NNNNN-of-00500.csv.gz, a contiguous time slice of the trace). Keep its 'time' column in file order as one uint64 series. Drop the trace sentinels 0 (before trace start) and 2^63-1 (after trace end) if present; they should appear only in the first and last parts.
- Estimated samples: 50
- Estimated primary values: 14,400,000
- Estimated download bytes: 165,000,000
- Estimated primary bytes: 115,000,000
- Decode path: curl each part (public, anonymous GCS; verify MD5 against the bucket's MD5SUM file). Python gzip plus csv: take field 0 as int and pack it with struct '<Q'. Suggested selection: every 10th part (50 parts). The 500 parts total 1.62 GB gz; each holds roughly 0.1-3M events.
- Novelty kind: new_quantity
- Measurement type: cluster_scheduler_event_timestamps
- Instrument line: google_borg_scheduler_event_log
- Archive collection: storage.googleapis.com/clusterdata-2011-2
- Novelty evidence: novelty.py --terms clusterdata borg: the only local match is google_clusterdata2011_task_usage_f32 (32-bit CPI/MAI from the task_usage/ files). task_events/ is a different file set, and its timestamp quantity is in no recipe, registry row or ledger row. novelty.py --type cluster_scheduler_event_timestamps returns 0 families, and the archive storage.googleapis.com/clusterdata-2011-2 has only the f32 task_usage recipe. No downstream family from this trace exists at 64 bits.
- Homogeneity: One quantity (event time), one unit (µs), one clock, one Borg cell over one month. Every part is a contiguous time slice from the same scheduler log, so all samples share one scale and one 1 µs lattice. Machine IDs, job IDs, user hashes and normalized resource requests are excluded (IDs and proxies).
- Risks: (1) Timestamp cluster: downstream already holds monotone timestamp families (crossref_*_ts_u64, gharchive_created_us, binance transact_time_ms_u64), and figshare_lerner_usalex_smfret_photon_timestamps_i64 was rejected as a clone of crossref_indexed_ts_u64. Local acceptances of the NIST Bell timetags and the DAVIS346 event-camera u64 show such streams can pass Strict v2. These differ because the values are unscaled µs with no trailing-zero lattice and the gaps are tiny within bursts with heavy-tailed pauses, but a WEAK verdict is possible. (2) Same trace as an accepted 32-bit recipe: different files and quantity, labelled new_quantity, not new_source. (3) Part sizes vary 0.7-38 MB, so sample sizes vary; that's acceptable as natural records.
- Probe evidence: The GCS JSON listing of task_events/ returned 500 objects totalling 1,624.5 MB, with md5Hash per object. A one-byte range GET on part-00499 returned HTTP 206. A 300 KB range of part-00100 inflated to 28,132 rows; time ran 501,720,500,802 to 502,967,442,042 µs, strictly increasing (min gap 1, median 14 µs). Event types seen: 0, 1, 2, 3, 4, 5. schema.csv lists 'task_events/...,1,time,INTEGER,YES'. The accepted google_clusterdata2011_task_usage_f32 manifest cites the same CC-BY statement, and the license page fetched live today still states it.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_031103_357307.jsonl`).
