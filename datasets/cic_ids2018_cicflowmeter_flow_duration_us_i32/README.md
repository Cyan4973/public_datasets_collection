# CSE-CIC-IDS2018 CICFlowMeter-V3 Flow Duration (µs, int32)

Per-flow `Flow Duration` (integer microseconds) from the CSE-CIC-IDS2018
"Processed Traffic Data for ML Algorithms" CICFlowMeter-V3 CSVs, published by
the Communications Security Establishment (CSE) and the Canadian Institute for
Cybersecurity (CIC, University of New Brunswick) on AWS Open Data.

- One sample = one capture-day flow table: every flow row of that day's CSV,
  in file order, stored as little-endian signed int32.
- 9 samples: 2018-02-14, 02-15, 02-16, 02-21, 02-22, 02-23, 02-28, 03-01, 03-02.
- Excluded: `Thuesday-20-02-2018_TrafficForML_CICFlowMeter.csv` (4,054,925,350
  bytes; "Thuesday" is upstream's spelling). With it the download would be about
  6.9 GB, above the 5 GB per-candidate cap. Without it the download is
  2,831,724,157 bytes.

## Licence and required attribution

UNB dataset page <https://www.unb.ca/cic/datasets/ids-2018.html>, section
"5. License" (fetched 2026-12-20):

> You may redistribute, republish, and mirror the CSE-CIC-IDS2018 dataset in
> any form. However, any use or redistribution of the data must include a
> citation to the CSE-CIC-IDS2018 dataset and a link to this page in AWS.

The licence links to the AWS registry page: <https://registry.opendata.aws/cse-cic-ids2018>.

Citation (required):

> Iman Sharafaldin, Arash Habibi Lashkari, and Ali A. Ghorbani, "Toward
> Generating a New Intrusion Detection Dataset and Intrusion Traffic
> Characterization", 4th International Conference on Information Systems
> Security and Privacy (ICISSP), Portugal, January 2018.
> Dataset: CSE-CIC-IDS2018 on AWS, <https://registry.opendata.aws/cse-cic-ids2018>.

## Source

- Bucket listing: `https://cse-cic-ids2018.s3.amazonaws.com/?list-type=2&prefix=Processed`
  (anonymous, not requester-pays). The nine objects are pinned in
  `scripts/days.tsv` by size and S3 multipart ETag (all LastModified 2018-10-11).
- The objects were uploaded in 16 MiB parts. A `HEAD ?partNumber=1` request
  returned `Content-Length: 16777216`. `download.sh` therefore recomputes the
  multipart ETag locally (the MD5 of the concatenated per-part MD5s, plus
  `-<parts>`) as a full-content checksum. It also records the SHA-256 in
  `download_inventory.jsonl`.
- All nine files share one 80-column header
  (`Dst Port,Protocol,Timestamp,Flow Duration,...,Label`). Its MD5 with CR/LF
  stripped is `d8434b53de72c6a7f4b3ee19ba28381d`. Friday-02-03 uses CRLF line
  endings and the others use LF.

## Conversion

`build_samples.py` streams each CSV in binary mode, so a file is never loaded
whole:

1. Locate `Flow Duration` by header name.
2. Skip any line byte-identical to the header. Some CICFlowMeter exports repeat
   the header mid-file. These lines are counted per day.
3. Every other line must have exactly 80 fields and no quotes. Its Flow
   Duration token must match `-?[0-9]+`. Anything else (`1.2e+07`, `12.0`,
   empty, `NaN`, `+12`, whitespace) makes the build fail.
   A valid integer outside int32 drops that row (see below).
4. Pack the value as signed little-endian int32 in file order. There is no
   sorting, de-duplication, label filtering or splitting.

**Out-of-int32 rows (dropped, counted, listed).** Upstream contains 14 rows
whose Flow Duration is a huge negative number: 5 on 2018-02-14 (lines
410958–410961 and 412186) and 9 on 2018-02-22 (lines 246435–246441, 246717
and 248316). They run from −4,834,000,000 to −919,011,000,000 µs, i.e. −1.3 to
−255 hours, all exact multiples of 1000. These are CICFlowMeter clock-skew
artifacts, not durations, and none fits int32. These were the only negative
values in the nine files; every other value lies in [0, 120,000,000]. The build
drops these rows rather than widening the whole series to int64 or clamping.
Each dropped row's line number and value goes into `build_stats.json`
(`dropped_rows`), and the build fails if more than 0.01% of a day's rows would
be dropped. In-range negative and zero durations would be kept with their
native values. In practice there are none of the former and 36,307 zeros.
They are counted per day in `filtered/<id>/build_stats.json`, together with
row count, header repeats, values above 65535, distinct count and min/max.

`verify_samples.py` re-parses every CSV independently with `csv.reader`,
applies the same policy, and re-packs the values with `struct`. It then checks:

- every sample's SHA-256 matches the re-derived bytes;
- index fields and stored min/max;
- all per-day counts agree with `build_stats.json`, including the exact list
  of dropped out-of-int32 rows;
- each day has at least 1,000 values and at least 100 distinct values;
- at least 1% of values are above 65535 (the upper bytes are used);
- no two samples are identical;
- `sample_count` and `total_size_bytes` match the manifest.

## Only one column

Only `Flow Duration` is emitted. The other ~76 CICFlowMeter columns are
excluded:

- derived rates, means, standard deviations and variances (floats computed from
  the same packets);
- flag and packet counts, which are proxy counts;
- `Dst Port` and `Protocol`, which are identifiers;
- `Timestamp`, which is calendar data;
- `Label`.

## Notes and caveats

- Several upstream day files appear cut at the spreadsheet row limit
  (~1,048,575 rows). That is how they were published, so the recipe keeps them
  as they are.
- Days differ in their attack mix. DoS/DDoS days are dominated by 0–10 µs
  flows, and benign days have a mass near the 120 s flow timeout. The tool,
  unit and testbed are the same throughout, so this is one series.
- Realized scope: 9 samples, 8,284,181 values, 33,136,724 bytes. Per day:
  02-14 1,048,570; 02-15 1,048,575; 02-16 1,048,574; 02-21 1,048,575;
  02-22 1,048,566; 02-23 1,048,575; 02-28 613,071; 03-01 331,100;
  03-02 1,048,575. There are 59 repeated header rows (1 on 02-16, 33 on 02-28,
  25 on 03-01) and 14 dropped out-of-int32 rows. About 39.1% of values are
  above 65535. 2018-02-21 (DDoS HOIC/LOIC-UDP) is the exception: only 4,085
  of its values are above 65535.
