# CSE-CIC-IDS2018 CICFlowMeter Flow Duration int32: development report

## Outcome

Accepted `cic_ids2018_cicflowmeter_flow_duration_us_i32`. Each sample is the per-flow `Flow Duration` column of one capture day, in integer microseconds. The source is the CSE-CIC-IDS2018 "Processed Traffic Data for ML Algorithms" set of CICFlowMeter-V3 CSVs, published by CSE and CIC (UNB) on AWS Open Data.

This is the first network-flow-record family in the corpus. The quantity is a flow lifetime measured by a flow meter: the time from first to last packet of a bidirectional flow, closed by FIN, by the 120 s flow timeout or by the activity timeout. That is a different generating process from the existing request-latency (Wikimedia TTFB), RTT (Starlink IRTT), P2P RPC latency and aggregate traffic-byte families.

## Source and rights

- **Source:** the anonymous AWS Open Data bucket `cse-cic-ids2018`, prefix `Processed Traffic Data for ML Algorithms/`. Nine of its ten day CSVs are used, all LastModified 2018-10-11.
- **Pinning:** each file is pinned in `scripts/days.tsv` by size and S3 multipart ETag. `download.sh` recomputes the ETag locally from the 16 MiB parts, checks the header MD5 `d8434b53de72c6a7f4b3ee19ba28381d`, and records the SHA-256 in `download_inventory.jsonl`.
- **Download size:** 2,831,724,157 bytes.
- **Excluded file:** `Thuesday-20-02-2018` (upstream's spelling), 4,054,925,350 bytes with 84 columns including IPs. With it the download would be about 6.9 GB, above the 5 GB per-candidate cap.
- **Other bucket material:** the only other content is `Original Network Traffic and Log data/<day>/pcap.zip` (about 44 GB per day) and `logs.zip`. No finer-grained CSVs are published.
- **Licence:** section 5 of the UNB dataset page reads "You may redistribute, republish, and mirror the CSE-CIC-IDS2018 dataset in any form", provided any use carries a citation and a link to the AWS registry page.
  - The AWS registry License field links to the same page.
  - The manifest `[license]` and the README carry the Sharafaldin, Habibi Lashkari and Ghorbani (ICISSP 2018) citation and https://registry.opendata.aws/cse-cic-ids2018.
- **Safety:** the traffic was generated on a testbed. The nine processed CSVs have no IP columns, and only `Flow Duration` is emitted.

## Shape and conversion

**Natural record.** One natural record is one published capture-day flow table. A sample is that day's `Flow Duration` column in file row order, located by header name.

**Conversion.** Every token must match `-?[0-9]+`. It is stored unchanged as signed little-endian int32. There is no sorting, de-duplication, label filtering or splitting.

**Repeated headers.** 59 mid-file header lines are skipped and counted: 1 on 02-16, 33 on 02-28 and 25 on 03-01.

**Dropped artifact rows.** 14 rows have Flow Duration outside int32, all negative, from −4.834e9 to −9.19e11 µs and all multiples of 1000.
- Where: 5 on 02-14 and 9 on 02-22.
- Why they are artifacts: they carry 1970-epoch Timestamps, Dst Port 0 and Protocol 0. They are clock-skew artifacts, not durations.
- How they are handled: they are dropped and listed by line and value in `build_stats.json`. More than 0.01% dropped per day is fatal.
- Why drop rather than widen: widening the whole series to int64 for 0.00017% of rows would be width-dishonest, and clamping would be synthetic.

**Range.** All other values lie in [0, 120,000,000], and no in-range negatives exist.

**Upstream truncation.** Seven of the nine files stop at about 1,048,575 data rows (the spreadsheet limit). They are kept as published.

## Accepted output

- Primary samples: 9 (2018-02-14, 02-15, 02-16, 02-21, 02-22, 02-23, 02-28, 03-01, 03-02)
- Primary values: 8,284,181
- Primary bytes: 33,136,724 (little-endian int32)
- Per-day values: 1,048,570; 1,048,575; 1,048,574; 1,048,575; 1,048,566; 1,048,575; 613,071; 331,100; 1,048,575
- Minimum sample: 331,100 values; median: 1,048,574; maximum: 1,048,575
- Values above 65535: 3,238,249 (39.1%). On 2018-02-21, a DDoS day, only 4,085 are.
- Zeros: 36,307; negatives: 0
- Distinct values per day: 48,660 (02-21) to 552,794 (02-23)
- Strict v2: OK
  - best_bf 2.09 (top operation `zl.range_pack`)
  - transformer gap −0.39%
  - nearest `nd:cms__collection8._0.IsoTrack_pt` at fdist 0.264
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py staging/cic_ids2018_cicflowmeter_flow_duration_us_i32` passed with no warnings.
- **verify.sh:** I ran it myself. It exited 0 in 34 s, matching all 9 SHA-256 sums through an independent `csv.reader` and `struct` re-derivation, plus the exact dropped-row list.
- **Bytes (struct decode of all 9 samples):**
  - per-day quantiles are heavy-tailed and multi-modal: 1–10 µs flood and brute-force modes, ms-scale request flows, and mass near the 112–120 s timeouts;
  - about 12% of values are above 2^24, so int32 is the native width;
  - only 0.1% are multiples of 1000, so there is no ms quantization;
  - the top value share is at most 8.4%;
  - consecutive-repeat rate is at most 8.4%;
  - no duplicate samples.
- **Spot check:** 12 random 02-14 CSV rows matched the bin values exactly. I printed the 5 dropped 02-14 rows: they have 1970 timestamps, port 0 and protocol 0.
- **Rights:** I fetched the UNB licence section and the AWS registry page myself; access is anonymous ("No AWS account required"). The scripts contain no credentials, and the CSV header has no IP columns.
- **Novelty:**
  - `novelty.py --terms` finds no accepted, registry or downstream match. The only hits are unaccepted staging drafts for KDD'99 and UNSW-NB15 f32 features, which are absent from the ledger and registry.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes with "Invalid IPv6 URL" on some corpus URL. That is a tool bug, not a recipe issue.
- **Population:** I listed the S3 bucket and confirmed no per-machine or finer CSVs exist. 9 samples is therefore the source population minus the one capped file.
