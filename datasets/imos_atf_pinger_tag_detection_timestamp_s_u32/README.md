# IMOS ATF PINGER-tag detection timestamps (UTC Unix seconds), uint32

Source: IMOS Animal Tracking Facility, Australian Animal Acoustic Telemetry
Database, static quality-controlled release 2007-2017,
doi:[10.4225/69/5979810a7dd6f](https://doi.org/10.4225/69/5979810a7dd6f)
(data paper: Hoenner et al. 2018, *Scientific Data* 5:170206).

Animals carry Vemco/Innovasea 69 kHz coded acoustic transmitters that send
their ID at a programmed random delay (tens to a few hundred seconds). Fixed
Vemco 69 kHz receivers log each ping they decode with a whole-second clock
stamp. Of the kept rows, 99.3 % come from VR2W receivers; the rest are VR2
(0.47 %), VR4-UWM (0.18 %) and VR2AR (0.09 %), all with whole-second clocks. The
static release publishes one CSV per tagged-animal deployment holding every
QC-flagged detection.

## Series

One primary series, `detection_timestamp_s_u32`: per deployment, the
`detection_timestamp` of every kept detection, read as UTC, converted to Unix
seconds and stored as little-endian uint32 in the CSV's stored order, one
value per (transmitter, receiver, second) event. Repeats are collapsed, and
every row of the one receiver that logs a second, minute-truncated copy of
each detection (VR2W-101775) is removed; see Row rules. The "one per event"
statement holds only after that removal. Values span 1,195,402,897-1,482,734,241 (2007-11-18 to 2016-12-26), so
they use the upper bytes of uint32.

The stream is bursty. While the animal is near a receiver, gaps sit near the
transmitter delay (probe gap medians 110-420 s, 5th percentiles 5-185 s).
Missed pings give multiples of the delay. Absences between visits last hours
to months. The few remaining zero gaps (26,856, 0.17 % of steps) are the same
second detected by two *different* receivers; these genuine multi-receiver ties
are kept. After the receiver rule, 1.665 % of the stored values fall on
seconds 00, which is the 1/60 expected of a whole-second clock.

No positions, station or receiver names, or species are emitted, not even as
auxiliary series or index fields.

## Selection (deterministic; build and verify implement it independently)

1. **PINGER-only tags.** A CSV holds the detections of *all* transmitter IDs of
   its `(tag_id, release_id)`, although it is named after one of them. For
   example, `A69-1105-104_...` also holds rows of the sibling sensor ID
   `A69-1105-105` (sensor_value -0.4 m). A CSV therefore qualifies only when
   **every** TagMetadata row of its tag has `sensor_type == "PINGER"`. 991
   CSVs fail this test and 2,786 pass. Those 2,786 are pinned in
   `scripts/pinger_files.tsv` (name, size, ETag).
2. Rows with `is_protected != FALSE` or a future `embargo_date` are skipped.
   There are none at pin time.
3. **Size floor:** the S3 object must be at least **130,000 bytes** (about 1,000
   rows). The floor is a selection on record size, chosen so that the median
   sample clears 1,000 values. 1,239 CSVs qualify (4.77 GB).
4. The 316 CSVs of the accepted `imos_atf_acoustic_tag_pressure_adc_u8` recipe
   are excluded explicitly (`scripts/exclude_u8_files.txt`). They cannot
   qualify anyway, and download/build check that the overlap is zero.
5. **Picks:** the qualifying names in byte-sorted order, every 2nd starting at
   the first. That gives 620 CSVs and 2,278,627,425 bytes, about half the
   population. The resulting sample set lands near the roughly 100 MB that
   downstream takes per family.

## Row rules

- `transmitter_id` must be one of the tag's TagMetadata IDs. Other rows are
  dropped and counted.
- `Detection_QC` must be 1 (valid) or 2 (likely valid). Rows with 3 or 4 are
  dropped and counted.
- `detection_timestamp` must match `YYYY-MM-DD HH:MM:SS`. It is read as UTC,
  round-trip checked and range checked to (0, 2^32). A malformed value is
  fatal.
- **Pinger assertion:** if a kept row has `sensor_value` or `sensor_unit` other
  than `NA`/empty, the whole deployment is excluded (`sensor_value_present`)
  and listed. Example from probing: `A69-1105-61_...` is registered as PINGER
  but carries ADC codes. All of its rows are QC 3/4, so it already keeps
  nothing.
- **Repeat collapse:** after the transmitter and QC filters, a row whose
  `(transmitter_id, receiver_name, detection_timestamp)` was already kept
  earlier in the same file is dropped. The first occurrence in stored order
  wins, and the check uses a set, not just consecutive rows. Rationale: a receiver
  decodes a given transmitter ID at most once per second, so a repeat on the
  same receiver and second is a database join/upload artifact, not a second
  ping. The accepted sibling `imos_atf_acoustic_tag_pressure_adc_u8` drops
  exact repeats from this same release for the same reason ("one ping logged
  twice"). Drops are counted per file (`ingest_stats.json`, build log, index
  row) as `rows_exact_duplicate` (all 17 fields identical to the kept row) and
  `rows_same_receiver_second` (same receiver and second, but attributed to
  another station or installation, other coordinates or QC flags, e.g.
  VR2W-110020 listed as both JB8 and JB11). Same-second rows from a
  *different* `receiver_name` are kept. The pinger assertion above runs on all
  transmitter+QC-passing rows, before the collapse.
- **Flagged-receiver rule (two passes).** Pass 1 runs the rules above on
  every pick except those dropped as `sensor_value_present`. Picks later
  dropped as `under_min_values` still count. For each `receiver_name` it
  counts the collapsed rows (`n_rows`) and those whose seconds field is `00`
  (`n_min`). A receiver is **flagged** when `n_rows >= 200` and
  `n_min / n_rows >= 0.10`; a whole-second clock gives about 1/60 = 1.67 %.
  Pass 2 drops *every* collapsed row of a flagged receiver and counts them per
  file as `rows_flagged_receiver`. The flagged set, with `n_rows` and `n_min`,
  goes to `ingest_stats.json` (`flagged_receivers`) and to the build log.
  - It flags exactly **VR2W-101775**: station MBS6 (Mangrove Bay Inner), plus
    11 rows at Stanley Pool Turtles. That is 238,339 rows over 38 picks, of
    which 120,492 (50.55 %) are at seconds 00. The next highest receiver is
    VR2W-113917, at 3.19 % (408 rows).
  - Evidence: every month from 2013-03 to 2014-05, each detection of this
    receiver appears twice. One copy has full-second resolution and the other
    is truncated to the minute. In some deployments the truncated copy is in
    the same minute (14:23:00 next to 14:23:05). In others it is shifted by
    1-5 minutes (A69-1601-8770, A69-1601-12981), so the two copies disagree on
    the receiver clock. The `(transmitter, receiver, second)` key cannot catch
    these rows, because their seconds differ.
  - Why both copies are dropped: removing only the `:00` rows would also
    remove the receiver's genuine second-00 detections, and would keep a copy
    whose clock may be mis-corrected.
  - The judge's scan found no hour-offset copies elsewhere: exact-match rates
    at ±1..11 h are background, 0.35-0.55 %.
- Zero-gap counts and the drop rules below apply to the values left after the
  collapse and the flagged-receiver removal.
- **Order policy:** stored order, never re-sorted. If any step among the kept
  rows decreases, the deployment is excluded (`non_monotonic`) and listed in
  the build log and `ingest_stats.json`. All ten probe files were
  non-decreasing.
- Deployments are dropped below 1,000 kept values or below 100 distinct seconds.

## Realized build (2026-12-24)

Rebuilt after repair cycle 2 (flagged-receiver rule). 545 samples from the 620
picks, 16,090,948 values, 64,363,792 bytes. Values per sample: min 1,021,
median 8,878, max 404,177. Range 1,195,402,897-1,482,734,241 (2007-11-18 to
2016-12-26).
- Flagged receivers: exactly `{VR2W-101775}`, 238,339 collapsed rows of which
  120,492 (50.55 %) are at seconds 00. The highest unflagged receivers are
  VR2W-113917 (3.19 %, 408 rows), VR2W-106662 (3.16 %, 285 rows) and
  VR2W-108060 (3.14 %, 318 rows). Its rows are removed from 38 picks
  (238,339 rows): 37 kept samples (237,573 rows) and
  `A69-1601-12984_100577172_128840051`, which falls to 617 values and is
  dropped as `under_min_values`.
- Repeat rows dropped over all 620 picks: 1,507,444, of which 1,437,074 are
  exact duplicate lines (runs of 2-3 on the same receiver, concentrated in a
  few installations such as Obi Obi Creek, Logan, Coral Bay, Upper Logan
  River, Lady Elliot Island SEQ, Orpheus Island) and 70,370 are same receiver
  and second attributed to a second station or installation. Within the 545
  kept samples: 1,436,490 and 70,370. Before the collapse, 8 kept samples were
  more than 40 % repeats (the worst, `A69-1601-28318_...`, 57 %).
- 63 picks dropped as `sensor_value_present`. Each one carries ADC codes in
  every row, although TagMetadata registers it as PINGER. They are mostly
  A69-9002/A69-9004 IDs, which are sensor code spaces; for example
  `A69-9002-15363` (crocodile) has codes 162-201 ADC. These are sensor tags
  with wrong metadata, and the assertion keeps them out.
- 12 picks dropped as `under_min_values`. Most of them have only QC 3/4 rows.
  `A69-1601-4520_38784008_38784006` falls to 825 values once its 584 exact
  duplicates are removed (cycle 1). `A69-1601-12984_100577172_128840051`
  falls to 617 values once its 766 flagged-receiver rows are removed
  (cycle 2).
- 0 picks dropped as `non_monotonic`: every kept deployment is non-decreasing
  in stored order.
- Rows dropped for Detection_QC 3/4 in the kept samples: 195,607 of
  18,030,988 rows (272,601 over all picks).
- Zero gaps left: 26,856 (0.17 % of the 16,090,403 kept steps), all
  same-second detections by different receivers. Before cycle 1 there were
  1,534,640 (8.6 %), almost all of them repeats.
- 1.665 % of the stored values fall on seconds 00 (1/60). Before the receiver
  rule the share was inflated by VR2W-101775's minute-truncated copies.
- Receiver models among the kept rows: VR2W 99.26 %, VR2 0.47 %, VR4-UWM
  0.18 %, VR2AR 0.09 %.

## Files

- `download.sh` fetches and checks `AA_README.txt` (DOI line) and
  `TagMetadata.txt` (pinned size/MD5/SHA-256, exact header, PINGER-only
  re-derivation of `pinger_files.tsv`, u8 disjointness). It then fetches the
  license record, and finally the 620 picks (resumable `curl -C -` with stall
  limits and no `--max-time`, size + ETag MD5 checked, size only for the 38
  multipart ETags), and checks every CSV's header, field count and timestamp
  format.
- **License check:** the AODN GeoNetwork record is tried first. On
  2026-12-24 that host served an HTML "Service Temporarily Unavailable" page
  with HTTP 200. That page is rejected explicitly, and the same record (same
  UUID) is then read from the AODN portal OGC API, which has the license field,
  the acknowledgement clause and the DOI. If neither verifies, the download
  fails, so the recipe is never built without license evidence.
- `build.sh` runs the synthetic self-test, then `scripts/imos_pinger.py build`.
- `verify.sh` runs `scripts/verify_imos_pinger.py`. It uses a split-based
  parser and `datetime.strptime` instead of `calendar.timegm`. It
  re-implements the selection, filters, repeat collapse (on the split fields),
  the pass-1 receiver flagging (seconds field `f[4][17:19]`, same thresholds)
  and drops. It checks that its flagged set equals `ingest_stats.json`'s
  `flagged_receivers`, re-derives every byte, checks each index row's
  `zero_gaps`, repeat counters and `rows_flagged_receiver` against the stored
  bytes and the re-derivation, and checks
  non-decreasing order, degeneracy, the index, the floors and the
  manifest totals.
- `scripts/discover.sh` documents how `pinger_files.tsv` was derived from the
  S3 listing (3,779 objects, 5,809,574,105 bytes on 2026-12-24) and
  TagMetadata.

## License and required attribution

CC BY 4.0 (AODN record 0ede6b3d-8635-472f-b91c-56a758b4e091, the DOI target).
Required acknowledgement:

> Data was sourced from Australia's Integrated Marine Observing System (IMOS) -
> IMOS is enabled by the National Collaborative Research Infrastructure
> strategy (NCRIS). The database is a centralised acoustic telemetry data
> repository maintained by the IMOS Animal Tracking Facility and the Australian
> Ocean Data Network (AODN, https://portal.aodn.org.au/).

Citation: Hoenner X, Huveneers C, Steckenreuter A, Simpfendorfer C, Tattersall
K, Jaine F, Atkins N, Babcock R, Brodie S, Burgess J, Campbell H, Heupel M,
Pasquer P, Proctor R, Taylor MD, Udyawer V, Harcourt R (2017). Australia's
continental-scale acoustic tracking database and its automated quality control
process. Australian Ocean Data Network. doi:10.4225/69/5979810a7dd6f.

## Novelty

Label: **new content in a known modality**, not a new quantity. Sorted u32
epoch-second families are already accepted
(`wikimedia_dewiki_article_revision_timestamp_s_u32`,
`hf_yandex_yambda50m_listen_timestamp_s_u32`,
`routeviews_linx_rib_route_originated_time_u32`). What is new is the content:
event times of acoustic telemetry detections, with bursty transmitter-delay
gaps inside a visit and long absences between visits. The only same-source
recipe is `imos_atf_acoustic_tag_pressure_adc_u8`, which takes a different
column (u8 sensor codes) from a disjoint set of files.

## Breadth probe (author phase, 2026-12-24)

Strict v2 gate run on 9 probe deployments (69,366 values): verdict **OK**.
The nearest family is `tr_ood:zenodo_marine_dom_mz_f32` at fdist 0.199 (d_bf
0.31), then `arxiv_cs_lg_published_at_u32` at fdist 0.234 (d_bf 0.074). No
neighbour is a clone. Own best ratio is 3.05 (top op `zl.delta_int`) and the
production gap is -4.0 %. The u32 timestamp families named by the screener
(dewiki revisions, yambda listens, routeviews originated time) are not among
the ten nearest.

Strict v2 on the pre-repair build output (547 samples, repeats still in), verdict **OK**:
- Own best ratio is 3.26 (top op `zl.tokenize_numeric`). The production
  geomean is 2.94, a gap of -3.85 %.
- The nearest family is `tr_ood:zenodo_marine_dom_mz_f32`: fdist 0.145, d_bf
  0.38, c_top3 0.39. It is close on features only, not on compression
  behaviour.
- Next come `zenodo_marine_dom_positive_ms1_f32` (fdist 0.149, d_bf 0.39) and
  `cern_opendata_atlas_zee_lowlevel_channel_idx_u32` (fdist 0.27, d_bf 0.13,
  c_top3 0.04), then `arxiv_cs_lg_published_at_u32` (fdist 0.33, d_bf 0.14).
- `wikimedia_dewiki_article_revision_timestamp_s_u32` is at fdist 0.40, d_bf
  0.64.
- No clones and no sibling issues.

Strict v2 re-run after the repeat collapse (546 samples), verdict **OK**:
- Own best ratio is 3.49 (top op `zl.tokenize_numeric`). The production
  geomean is 2.98, a gap of -5.09 %.
- The nearest family is still `tr_ood:zenodo_marine_dom_mz_f32`, now at fdist
  0.1395 (below the 0.15 feature threshold), with d_bf 0.45 and c_top3 0.45.
  Compression behaviour differs, so it is not a clone.
- Next come `zenodo_marine_dom_positive_ms1_f32` (fdist 0.143, d_bf 0.45,
  c_top3 0.32), `cern_opendata_atlas_zee_lowlevel_channel_idx_u32` (fdist
  0.28, d_bf 0.20, c_top3 0.11), `tr_train:gdc_ssm_position_u32` (fdist
  0.30) and `arxiv_cs_lg_published_at_u32` (fdist 0.31, d_bf 0.21).
- `wikimedia_dewiki_article_revision_timestamp_s_u32` is at fdist 0.41, d_bf
  0.70.
- No clones, no redundant series and no sibling issues.

Strict v2 re-run after the flagged-receiver rule (cycle 2, 545 samples),
verdict **OK**:
- Own best ratio is 3.23 (top op `zl.tokenize_numeric`). The production
  geomean is 2.95, a gap of -4.37 %.
  - The drop from 3.49 is mostly a file-sampling effect. The engine reads up
    to 12 evenly spaced files, and one fewer sample shifts which files it
    picks.
- The nearest family is still `tr_ood:zenodo_marine_dom_mz_f32`, at fdist
  0.1368 (was 0.1395), d_bf 0.37 and c_top3 0.37. It is under the 0.15
  feature threshold but far apart on compression behaviour, so it is not a
  clone. The same holds for `zenodo_marine_dom_positive_ms1_f32` (fdist 0.139,
  d_bf 0.38, c_top3 0.33).
- Further out:
  - `cern_opendata_atlas_zee_lowlevel_channel_idx_u32`: fdist 0.27, d_bf
    0.12, c_top3 0.11.
  - `tr_train:gdc_ssm_position_u32`: fdist 0.30, d_bf 0.50.
  - `arxiv_cs_lg_published_at_u32`: fdist 0.30, d_bf 0.13, c_top3 0.13.
  - `ucsc_goldenpath_2bit_softmask_block_start_u32`: fdist 0.35. Its
    compression behaviour is close (d_bf 0.087, c_top3 0.049), but its
    features are far apart.
- `wikimedia_dewiki_article_revision_timestamp_s_u32` is at fdist 0.41, d_bf
  0.63.
- No clones, no redundant series and no sibling issues.

## Caveats

- Extraction ratio is about 4 %: CSV text (about 105 bytes per row) to
  4 bytes per detection. The absolute kept signal is large (65.3 MB
  realized), and there is no leaner public route: the ongoing collection is
  much larger and its cloud-optimised copy is Parquet of the same rows.
- One receiver, VR2W-101775 (Mangrove Bay MBS6), is removed entirely
  because it logged each detection twice in 2013-03 to 2014-05, the second
  time truncated to the minute and sometimes shifted by 1-5 minutes. The rule
  is a receiver-level heuristic (>= 200 rows, >= 10 % at seconds 00). It
  catches a minute-truncation artifact, but would not catch clock errors that
  keep second resolution. Its pre-2013 rows (a handful) are dropped too.
- Species and projects are mixed: snapper, bass, bream, reef sharks,
  crocodiles, turtles, and others. The generation process is the same
  everywhere: a coded ID ping decoded by a fixed Vemco receiver with a 1 s
  clock.
- QC 2 ("likely valid") is kept, unlike the u8 recipe, which keeps only QC 1.
  Some QC-2-heavy deployments may be partly code collisions with other
  projects' tags. Their timestamps are still genuine receiver detections of a
  69 kHz coded ping.
- The README says the release is superseded by an ongoing collection. The
  static DOI release is still hosted unchanged.
