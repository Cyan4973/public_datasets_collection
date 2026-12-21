# VitalDB Draeger Primus measured tidal volume trends (uint16 mL)

One uint16 series per surgical case: the complete `Primus/TV` track (measured
tidal volume in integer mL, about one value per 6 s) reported by the Draeger
Primus anaesthesia workstation ventilator during non-cardiac surgery at Seoul
National University Hospital, 2016-2017, from the VitalDB open dataset.

## Source and license

- VitalDB open dataset, <https://vitaldb.net/dataset/>, served by the public
  API `https://api.vitaldb.net/` (static S3 objects behind CloudFront, last
  modified 2023-01-21).
- License: CC BY 4.0. Quote from vitaldb.net/dataset: "The dataset will be
  released to Users under a Creative Commons Attribution 4.0 International
  (CC BY 4.0) license." Credit VitalDB, link the license, indicate changes,
  and do not attempt re-identification. The PhysioNet copy
  (physionet.org/content/vitaldb/1.0.0) is also CC BY 4.0. This is the same
  source, API and license as the accepted `vitaldb_solar8000_etco2_mmhg_u8`
  and `vitaldb_orchestra_rftn20_infusion_rate_f32` recipes.
- Citation: Lee HC et al., "VitalDB, a high-fidelity multi-parameter vital
  signs database in surgical patients", Scientific Data 9, 279 (2022).
- The provider de-identified the data under SNUH IRB approval
  H-1408-101-605. Only the anonymous case number and the TV numbers are used.

## Resources (pinned)

| resource | pin |
| --- | --- |
| `https://api.vitaldb.net/trks` (gzip CSV `caseid,tname,tid`) | 13,857,879 B, sha256 `6bfda7ac...0bd` |
| `https://api.vitaldb.net/<tid>` for the 6,018 rows with `tname == "Primus/TV"` | `sources.tsv` (sha256 `70ddfe61...6244`): caseid, tid, byte size, MD5 (= S3 single-part ETag); 45,925,441 B total |

`sources.tsv` was resolved on 2026-12-20 from the trks snapshot (exactly one
`Primus/TV` tid per case, 6,018 of 6,388 cases) and HEAD requests for size and
ETag (all 6,018 single-part, all last-modified 2023-01-21). 200 probe GETs
(every 30th case) confirmed that body MD5 equals the ETag. The bodies are gzip
bytes even when no `Content-Encoding` header is sent (4,466 objects send none,
1,552 send `gzip`). curl runs without `--compressed`, so each stored file is
the S3 object byte for byte. Total download: 59,783,320 bytes.

Only the exact track name `Primus/TV` is used. `Primus/SET_TV_L` (the set
tidal volume, a step function), `Solar8000/VENT_TV` and
`Solar8000/VENT_SET_TV` (the same ventilator relayed through the GE Solar
8000M monitor with its own sampling) are excluded rather than mixed in.

## Scripts

- `download.sh`: fetches and checks the trks snapshot (size and sha256), then
  fetches the 6,018 objects with 4 parallel curl workers (`VITALDB_PARALLEL`)
  that pause 0.1 s after each request (`VITALDB_DELAY`). Each file is retried
  and resumes on re-run: files that already match their pinned size and MD5
  are kept. A file is rejected unless its size, MD5 and gzip magic match, so
  S3 AccessDenied XML is rejected too. A final Python pass checks that the
  trks `Primus/TV` selection equals `sources.tsv`, that every object
  decompresses to the header `Time,Primus/TV`, and that the byte total
  matches. It writes per-file sha256 values to
  `downloads/<id>/download_ledger.tsv`.
- `build.sh`: runs `scripts/vitaldb_tv.py selftest`, then `build`. It writes
  `samples/<id>/primus_tidal_volume_ml_u16/case_<caseid>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_tv.py` decodes every source object again with
  a separate parser (`csv` module, `struct` packing) and re-applies the
  policy, including its own implementation of the prefix-duplicate rule
  (byte-lexicographic sort of payloads instead of the build's 64-value
  grouping). It checks that sample bytes, hashes, per-case counts,
  min/max/distinct/zero/mode statistics, drop counts, prefix-duplicate pairs,
  stats and manifest totals agree. It rejects duplicate payloads, any emitted
  sample that equals or is a prefix of another, constant series, a population
  where one value reaches 80% (fill), and output below the floor.

## Conversion and policy

- Decode steps: gunzip, then strict ASCII. The header must be exactly
  `Time,Primus/TV`. Every row must have two fields, and Time must be a finite
  float. Lines end in LF; a trailing CR is tolerated.
- A value token that is a decimal integer in 0..65535 is kept as one
  little-endian uint16, in stored row order. The source is float32 holding
  integer values, so the narrowing is exact. Values are never clipped or
  rescaled.
- Blank value fields are skipped and counted. Any other token is skipped and
  counted as invalid; the build fails if invalid tokens exceed 0.1% of
  non-blank rows overall. The 200 probe cases had none of either.
- Adjacent exact duplicate rows (same Time token and value token) are the same
  reading exported twice; they are skipped and counted (`duplicate_rows` per
  case). The probes found only one such row in 200 cases. The full build found two cases that export every row twice after a certain point (see Realized output). Rows that share a
  timestamp but carry different values are kept and counted as
  `time_nonincreasing_steps` (one occurrence in the probes, case 1963 at
  14,977.1 s). Time gaps are not filled, Time is not emitted, nothing is
  resampled.
- Range and sentinels: there is no sentinel. The realized population spans
  3..3,323 mL with no zeros. A small low population (below 20 mL, 0.09% of
  values) appears during disconnection or spontaneous breathing, and values
  above 2,000 mL (0.004%) appear in short transients (manual bag ventilation,
  recruitment, leak). Both are native ventilator outputs and are
  kept. `ingest_stats.json` records the population counts of values equal to
  0, below 20, above 1,500, above 2,000 and above 3,000.
- Case selection: emit a case only if it has at least 1,000 kept values
  (about 1.7 h at the ~6 s cadence), a zero share of at most 0.5, and a mode
  share of at most 0.5 (guards against standby or stuck readings; probe mode
  shares were all at most 0.11). A case whose emitted bytes equal those of an
  earlier kept case is dropped as `duplicate_payload_of_earlier_case`.
  After that, a case whose emitted uint16 sequence is a proper prefix of
  another remaining case's sequence is dropped as
  `prefix_duplicate_of_longer_case` and the longer case is kept (candidates
  are grouped by their first 64 values and compared within each group; the
  pairs are listed as `[dropped, containing]` in `prefix_duplicate_pairs`).
  Dropped case ids are listed by reason in `ingest_stats.json`. About a third
  of cases are shorter than 1,000 values (68 of the 200 probes) and are
  dropped; they are short operations, not defective tracks.

## Realized output (build of 2026-12-20)

- 3,888 samples from 6,018 source cases, 7,742,624 values, 15,485,248 bytes.
  Aggregate sha256 of the per-sample sha256 values (caseid order):
  `33fcf67e5a15cd4e4cbd73e145b034ec9dbeed364faf75ac6f40e28a882a7704`.
- Dropped: 2,128 cases with fewer than 1,000 values (short operations);
  1 exact duplicate (case 5327 carries exactly the value sequence of case
  1773 with shifted timestamps); 1 prefix duplicate (case 5617, 2,680 values,
  equals the first 2,680 values of case 980, 4,933 values, with the same
  timestamps starting at Time 291.479). Both look like duplicate recordings
  on the provider's side; the longer/earlier case is kept. No case was
  dropped by the zero-share or mode-share rule.
- A 48-value shingle scan of all 6,018 source tracks (run during repair
  review) found no other overlapping pairs: the only other one, 874/2640,
  has both cases dropped as short.
- Values per case: median 1,797 (1,000-8,703). Distinct values in the median
  case: 206. Mode share: median 0.038, p95 0.073, max 0.282. Population
  most-frequent-value share: 0.48%, far below the 80% fill limit.
- Range: 3..3,323 mL, no zeros. 7,041 values are below 20 mL (0.09%), 1,343
  are above 1,500, 310 above 2,000, and 7 above 3,000 (one each in cases 800,
  2993, 4197, 4482, 4490, 5575 and 5607, all isolated transients). All of them
  are kept as native readings.
- Export duplicates: 5,598 adjacent identical rows collapsed overall, most of
  them in dropped short cases. In the kept set, cases 3865 (1,529) and 5595
  (2,460) export every row twice after a certain point (identical Time and
  value tokens, for example `4198.78,355` twice). Collapsing them restores the
  ~7 s cadence. Case 1963 keeps one same-timestamp pair with different values.
- No blank or invalid tokens were found.

## Caveats

- Breadth risk: this is noisy integer level data around ventilator-set
  plateaus. Strict v2 may find it close to other noisy 16-bit integer
  families (FLIR raw counts, gauge heights). The rejected
  `physionet_vitaldb_primus_awp_u16` (62.5 Hz airway pressure waveform) was a
  clone of FLIR counts; this track is a different quantity (breath-level
  volume numerics at ~0.16 Hz). The data is not reshaped to avoid a WEAK
  verdict.
- About 11 of the 16 bits are used (values rarely exceed 2,000).
- The API is a live endpoint, not a versioned archive. The objects have not
  changed since 2023-01-21, and the pins catch any drift.
