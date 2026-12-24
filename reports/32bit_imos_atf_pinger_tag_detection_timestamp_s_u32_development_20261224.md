# IMOS ATF PINGER-tag detection timestamp uint32 development

## Outcome

Accepted `imos_atf_pinger_tag_detection_timestamp_s_u32` after two repair cycles. It is one primary series, `detection_timestamp_s_u32`: the UTC Unix-second detection times of each ID-only (PINGER) coded acoustic transmitter deployment, as logged by the IMOS Animal Tracking Facility's Vemco 69 kHz receiver network. Values are stored in the CSV's stored, non-decreasing order as little-endian uint32.

The recipe differs from the accepted `imos_atf_acoustic_tag_pressure_adc_u8`, which takes the 8-bit sensor ADC column from the PRESSURE/TEMPERATURE tag files. This recipe takes the `detection_timestamp` column from the disjoint set of PINGER-only files; the overlap is 0, checked by construction. Novelty is new content in a known modality (u32 epoch-second event times already exist), not a new quantity.

Repair history:
- **Cycle 1** collapsed repeats of the same (transmitter, receiver, second): 1,437,074 exact duplicate lines and 70,370 same-receiver rows attributed to two stations. These had made up 8.4% of the values.
- **Cycle 2** removed receiver VR2W-101775 (Mangrove Bay MBS6). From 2013-03 to 2014-05 it logged each detection a second time, truncated to the minute and sometimes shifted by 1-5 minutes. A receiver-level rule (at least 200 rows and at least 10% at seconds 00) flags only this receiver.

## Source and rights

- Source: IMOS AODN public S3 bucket `imos-data`, prefix `IMOS/AATAMS/acoustic_tagging/`. This is the static QC release 2007-2017, doi:10.4225/69/5979810a7dd6f (data paper: Hoenner et al. 2018, *Sci. Data* 5:170206).
- Pins:
  - `TagMetadata.txt`: 974,366 B, SHA-256 `a3422d49…3308`.
  - `AA_README.txt`: 641 B.
  - `scripts/pinger_files.tsv`: name, size and ETag of all 2,786 PINGER-only CSVs.
- Download: 620 picked CSVs, 2,278,627,425 B, each checked for size and ETag MD5. The 38 objects with multipart ETags are checked for size only.
- License: CC BY 4.0, from AODN record `0ede6b3d-8635-472f-b91c-56a758b4e091`. The record carries the license field, an attribution-only otherConstraint and the DOI, and its `related` link points at this exact S3 prefix. download.sh re-verifies the record on every run, either from the GeoNetwork XML or from the AODN OGC API fallback, and fails if neither verifies.
- Safety: only animal detection times are emitted. There are no positions, station or receiver names, or species. No protected or embargoed tags exist at pin time.

## Shape and conversion

- **Natural record:** one per-tag detection CSV, i.e. one tagged-animal deployment.
- **Selection:**
  - Tags whose every TagMetadata row is `sensor_type == PINGER`.
  - S3 object of at least 130,000 B (about 1,000 rows); 1,239 qualify.
  - The u8 recipe's 316 files are excluded.
  - Every 2nd qualifying name in byte order, giving 620 picks.
- **Row rules:**
  - The row must belong to one of the tag's own transmitter IDs.
  - Detection_QC must be 1 or 2.
  - Repeats of (transmitter, receiver, second) are collapsed; the first occurrence wins.
  - All rows of a flagged receiver are dropped (pass 1 flags, pass 2 extracts).
  - A deployment is dropped if any kept row carries a sensor value (63 dropped), if a step decreases (0), or if it keeps fewer than 1,000 values (12).
- **Conversion:** `YYYY-MM-DD HH:MM:SS` UTC becomes Unix seconds through `calendar.timegm`, with a round-trip check, and is packed as `<I`. The conversion is lossless at the receiver's native 1 s resolution. There is no delta coding, resampling or re-sorting.

## Accepted output

- Picks: 620. Samples: 545. Drops: 63 `sensor_value_present`, 12 `under_min_values`, 0 `non_monotonic`.
- Primary values: 16,090,948. Primary bytes: 64,363,792.
- Values per sample: min 1,021, median 8,878, max 404,177.
- Value range: 1,195,402,897 to 1,482,734,241 (2007-11-18 to 2016-12-26).
- Flagged receivers: exactly `{VR2W-101775}`, with 238,339 collapsed rows, of which 120,492 (50.55%) are at seconds 00. They are removed from 38 picks. The next highest receiver is VR2W-113917 at 3.19%.
- Remaining zero gaps: 26,856 (0.17% of steps). All are same-second detections by different receivers.
- Seconds-00 share of stored values: 1.665% (1/60).
- Receiver models among the kept rows: VR2W 99.26%, VR2 0.47%, VR4-UWM 0.18%, VR2AR 0.09%.
- Strict v2: **OK**.
  - Own best ratio 3.225 (top op `zl.tokenize_numeric`), production geomean 2.947, gap -4.37%.
  - Nearest is `tr_ood:zenodo_marine_dom_mz_f32` (fdist 0.137, d_bf 0.37, c_top3 0.37), so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it exited 0. It is an independent split-based, strptime-based re-implementation that re-derives the flagged set, every sample byte and every counter, and checks the manifest totals.
- **Byte scan (struct, all 545 samples):**
  - Every sample is non-decreasing.
  - Second-of-minute shares are all within ±0.5% of 1/60, and per-sample chi²/df is at most 1.53, so no minute lattice remains.
  - Gap mix: 70% of steps are 60-299 s and 14.6% are 300-3599 s.
- **Decoding:** three spot-checked samples decode exactly to the CSV `detection_timestamp` rows, little-endian.
- **CSV re-scan, same-receiver gaps:**
  - 98.4% of the 1-9 s steps are ties between different receivers.
  - Same-(transmitter, receiver) gaps under 34 s total only 5,859 rows. Most come from A69-1303-3795, a dusky flathead whose tag pings on a fixed ~8.25 s delay with multiples for missed pings (a genuine signal, QC 1). The rest come from old VR2-1768, whose paired offsets vary from 2 to 12 s, so they are not shifted copies.
- **CSV re-scan, offset duplication:** a histogram of all same-stream pairwise offsets from 60 to 900 s has no spike above 1.20× its neighbourhood median, so no fixed-offset duplication remains.
- **Duplicate samples:** none. There are no duplicate sha256 values, each sample has one transmitter, and no tag appears in more than one sample.
- **Rights:** I opened the license record myself (see Source and rights).
- **Novelty tooling:** `novelty.py --url` crashes on a malformed corpus URL, so I used `--terms`, `--type`/`--instrument`/`--archive` and a manifest grep. They show 0 same-type, same-instrument or same-archive families, no downstream IMOS detection-time family, and existing u32 epoch-time families (dewiki revisions, yambda, BGP, event camera), hence `new_content_same_modality`.
- **Non-blocking documentation nits:**
  - The README says the sample set "lands near the roughly 100 MB" and the Caveats section says "65.3 MB realized"; the realized output is 64.4 MB.
  - The pipeline card still says `new_quantity`.
