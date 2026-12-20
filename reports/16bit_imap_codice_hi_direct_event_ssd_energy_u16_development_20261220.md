# IMAP CoDICE-Hi direct-event SSD energy uint16 development

## Outcome

Accepted `imap_codice_hi_direct_event_ssd_energy_u16`, the first IMAP and the first CoDICE family in the corpus.

The single primary series holds the raw 11-bit solid-state-detector (SSD) energy pulse-height code of each suprathermal-ion direct event recorded by CoDICE-Hi. CoDICE-Hi is the time-of-flight x energy telescope of the Compact Dual Ion Composition Experiment on NASA's IMAP at Sun-Earth L1. The values come from the Level-1A `imap_codice_l1a_hi-direct-events` product. Each sample is one full UTC day, i.e. one natural daily CDF.

Other particle pulse-height families:
- The local 16-bit family `nasa_pds_lro_crater_pha_events_u16` (LRO CRaTER) has the same measurement type but a different mission, instrument and archive.
- Downstream MESSENGER and NICER PHA families are also not near.
- Strict v2 is STRONG: nearest family fdist 0.481.

## Source and rights

- **Source:** IMAP Science Data Center query/download API, `https://api.imap-mission.com/query?instrument=codice&data_level=l1a&descriptor=hi-direct-events`. On 2026-12-20 it listed 270 released files covering 181 days, 2026-02-01..2026-07-31.
- **Access:** `/download/<file_path>` answers with a 302 to a fresh presigned public S3 URL. It is anonymous and resumable.
- **Pinned files:** 46 files, the highest version per day (v001.0002..v001.0009), every 4th day. Total 492,397,285 bytes.
- **Pinning:** `sources.tsv` records day, version, path, size, S3 MD5 ETag and Last-Modified, and is itself pinned by SHA-256 `bb41cc9501bea941f720018688639cd7813c309e6ddb35a8cebdef9b9871c2b0`.
- **License:** CC0-1.0.
  - The NASA Science Data license page says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." IMAP is a NASA Solar Terrestrial Probes mission (in-file `Project`).
  - The in-file `Rules_of_use` is pinned and is not restrictive.
  - In the SPASE record for an IMAP product, the data-level AccessInformation RightsList gives CC0-1.0, "applicable to all publicly available NASA Heliophysics data products".
  - `download.sh` re-checks both pages.
- **Gaps in the rights trail:** there is no CoDICE-specific SPASE record or product DOI yet.

## Shape and conversion

- **Decoding:** a pure-stdlib CDF v3 reader walks the zVDR chain and VXR tree down to GZIP CVVRs. The file is little-endian and row-major. The variable `ssd_energy` is CDF_UINT2 `[epoch, priority=6, event_num=10000]`.
- **Emission:** for each record (epoch order), priority bucket 0..5 and slot below `num_events[r,p]`, the value is emitted unchanged as `<H`.
- **Fill slots:** slots after `num_events` must be exactly 65535. A violation is fatal, and the rule held on every bucket.
- **Suspect buckets:** buckets with nonzero `data_quality` would be dropped whole; none occurred.
- **Full-day policy:** identical in build and verify, with these conditions:
  - monotonic epochs;
  - all epochs within the UTC day ± 600 s;
  - at least 342 records;
  - start by 00:30 and end at or after 23:30;
  - no gap longer than 900 s;
  - at least 1,000 events.
- **Code 0:** kept as a native code. It marks TOF-only events with no SSD deposit (priority 1, type 1, gain 0, ssd_id 0), which L2 maps to NaN energy. It is counted per sample.
- **Code 2047:** the top 11-bit code. It is kept and counted.
- **Not emitted:** `tof` (81-99% zeros on probe days) and CoDICE-Lo (a different sensor).

## Accepted output

- Pinned days: 46. Realized samples: 45. Dropped: 2026-04-30, `partial_day_records` (229 records).
- Primary values: 160,515,412 uint16, i.e. 321,030,824 bytes, little-endian.
- Per sample:
  - minimum 3,230,019 values (2026-02-01);
  - median 3,588,145;
  - maximum 3,619,245 (2026-03-29).
- Records per day: 349-363. The onboard budget saturates near 10,000 events per 4-minute record.
- Distinct codes per sample: 1,912-1,930.
- Zero share: 6.47% overall, ranging from 8 events (2026-07-03) to 18.83% (2026-02-17).
- Code 2047 count: 43,626 in total, 142-1,999 per sample.
- Strict v2 (driver):
  - Verdict STRONG: best_bf 1.687, top op `zl.sparse_num`, production gap -0.49%, mode_share 0.177.
  - Nearest family is `tr_train:bts_crs_arr_minute` at fdist 0.481 (d_bf 1.17, c_top3 1.23).
  - No redundant series, sibling clones, fill warnings or interleave warnings.
- SHA-256 over the concatenated per-sample SHA-256 values, in day order: `78f77f23fae542a22d0d5f1a4d23fc77d8b79e934132a9332dcfb91960a469b9`.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/imap_codice_hi_direct_event_ssd_energy_u16` gives PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it passed. The independent MiniCDF walker shares no code with the build. It re-derived all 45 samples byte for byte and confirmed that the drop reason matches.
- **build.sh:** it and its scripts contain no network calls and read only the local downloads and the pinned `sources.tsv`.
- **Bytes:** stdlib `struct` over 8 samples (2026-02-01, 03-25, 04-02, 04-10, 05-28, 06-05, 07-03, 07-31):
  - Nonzero q01 is 172-189, q50 326-528 and q99 1432-1964, which is consistent.
  - Non-decreasing adjacent share is 0.50-0.57, so the data are not sorted.
  - The low 3 bits are close to uniform (about 0.125 each), so the 11-bit code is fully used and not widened.
- **Source CDF:** I decoded the 2026-05-12 file myself. Every record holds exactly 10,000 events, and there are 0 duplicate records. All 103 duplicate buckets are all-zero priority-1 buckets.
- **Zero and gain cross-tab:** priority 1 is 100% type 1, gain 0, ssd_energy 0. The other buckets have essentially no zeros. Gain 3 is about 96% of events, gain 2 about 4%, gains 0/1 are rare.
- **Rights:** I read both downloaded license pages. The SPASE data-level RightsList is CC0 for all publicly available NASA Heliophysics data products. More than 20 accepted NASA recipes use the same license-page basis.
- **Novelty:** I ran novelty.py through a URL-tolerant wrapper. The stock tool crashes on an unparseable URL in another recipe; this is unrelated to the candidate. There are no matches for `api.imap-mission.com`, imap, codice or hi-direct-events outside this staging recipe and its ledger row. `--type particle_detector_pulse_height` lists only CRaTER. Instrument and archive lookups return 0.
- **Caveats carried forward:**
  - The data are young: one ground-software version, and newer file versions may appear (the pinned versions remain downloadable).
  - The meaning of the 0 code comes from the type/gain cross-tab and the L2 code rather than from L1A metadata.
  - The per-day event counts are nearly constant because the onboard event budget saturates.
