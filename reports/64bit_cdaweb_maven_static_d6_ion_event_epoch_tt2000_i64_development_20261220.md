# MAVEN STATIC d6 direct-event TT2000 epoch int64 development

## Outcome

Accepted `cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64` after one repair cycle. The repair fixed documentation only and added a verify grid check; bytes and selection did not change.

The recipe holds one primary series, `event_epoch_tt2000_i64`. It is the native `CDF_TIME_TT2000` time tag of every ion direct event that the MAVEN STATIC electrostatic analyzer and TOF mass spectrometer telemetered through APID d6 on one UTC day, one sample per daily file. It is the first MAVEN STATIC material and the first TT2000 event-epoch series in the corpus. Event time tags are a known kind of material (photon event times, event-camera timestamps, cosmic-ray trigger timestamps), so the novelty is new content in a known modality.

## Source and rights

- Source: NASA SPDF CDAWeb `mvn_sta_l2_d6-events`, read from the public HelioCloud bucket `gov-nasa-hdrl-data1` over anonymous S3 HTTPS (not requester-pays).
- PDS collection: `urn:nasa:pds:maven.static.c:data.d6_events` (v4.27), "MAVEN STATIC Raw Event Data Collection", doi:10.17189/1517756; PI J. P. McFadden (UCB SSL).
- Pinned objects: 106 v02 files, latest rNN per day, 420,021,664 bytes. `sources.tsv` (SHA-256 `1f15577f5ea9defc140762ecfe4cf64cca04b9999a0ee17aa8d791038708f0fc`) pins key, revision, size, single-part S3 ETag (MD5) and LastModified.
- License: CC0 1.0. The DataCite rightsList for the collection carries `cc0-1.0` (SPDX) plus a US Government work statement. The NASA Science Data license page states that data from NASA-led missions are CC0 unless marked with a restrictive notice.
- In-file `Rules_of_use` reads 'Open Data for Scientific Use' in all 106 files. It is not a restrictive notice (ICON precedent) and `download.sh` pins it. `Acknowledgment` is 'None'.

## Shape and conversion

- Natural record: one UTC-day d6-events CDF.
- Selection: days 2015-01-01..2025-12-31, files of at least 1,000,000 bytes (3,809 of 3,830 days), every 36th eligible day. That gives 10 days per year, except 8 in 2022 and 9 in 2023 and 2025.
- Decoding is pure stdlib Python: CDR → GDR → zVDR chain → `epoch` VDR (uncompressed, scalar TT2000) → VXR tree → raw VVRs. The `>q` values are written as `<q`, unchanged and in archived order.
- Day policy, the same in build and verify: drop a day on FILLVAL, a value outside VALIDMIN/VALIDMAX, a backward step, an out-of-day span (±300 s), any `time_unix` disagreement above 512 ns, or fewer than 1,000 events. No day was dropped.
- Grid structure: the L2 software stamps each event at accumulation time + cyclestep × 3.90625 ms + k × 3.90625/64 ms, through float64. Stored values therefore lie on the float64 ulp grid: 64 ns for values below 2^59 ns (before 2018-04-04) and 128 ns above. Within a step, the delta is 61,056 ns alternating with 60,992 ns (64 ns era) or 60,928 ns (128 ns era). The sub-step spacing is software-assigned; the README discloses this.
- Not emitted: the float64 time siblings (`time_met`, `time_unix`, `time_ephemeris`) and all other event fields.

## Accepted output

| Item | Value |
|---|---|
| Pinned days | 106 |
| Emitted samples | 106 |
| Dropped days | 0 |
| Tied consecutive epochs | 0 |
| Primary values | 20,313,070 |
| Primary bytes | 162,504,560 |
| Values per sample | min 64,594, median 193,601, max 306,408 |
| Value span | 473,346,458,975,504,128 .. 814,016,977,701,080,320 ns |
| Value grid | 64 ns: 32 samples (20150101..20180305); 128 ns: 74 samples (20180410..20251017) |
| Sub-step share of deltas | median 82.35% (range 38.8–89.7%) |
| Aggregate decoded SHA-256 (index order) | `6615f9e43499d09c487cebb6a8e0efd08ada9e0abfe752a3cdd165667407f415` |

Strict v2 rates the series **STRONG**:
- best_bf 31.07 (top operation `zl.delta_int`), production gap −9.27%;
- nearest family `dc_lidar_2015_gps_time_f64` at fdist 0.580 (d_bf 0.22, c_top3 0.41), then the SHOALS GPS-time families (0.588 / 0.625) and HiSPARC trigger timestamps (0.722);
- no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64` passes with no warnings.
- **Verify:** ran `bash verify.sh` myself; it passes. The selftest decodes synthetic CDFs byte-exact and catches 11 rejection cases. The independent walker re-derives all 106 samples byte-for-byte; `value_grid_ns_counts` is {64: 32, 128: 74}.
- **Local-only build:** `build.sh` and the Python scripts read only `.data/downloads`, contain no network code and no credentials.
- **Selection:** re-listed the S3 prefix into `/tmp` (4 pages, 3,885 keys) and re-ran `scripts/discover.py`. The regenerated `sources.tsv` is byte-identical (same SHA-256).
- **Bytes:** used struct on 7 samples spread across both grid eras. Strictly increasing values; first and last epochs on the file date; top deltas and grid as documented; 570–1,279 distinct deltas per sample. Sub-step share recomputed over all 106 samples.
- **In-file metadata:** checked all 106 files. `Data_version` '0', `Generation_date` 2014-04-28, `Rules_of_use` 'Open Data for Scientific Use', `epoch` VAR_TYPE support_data. I treat the epoch as the per-event observable of a direct-event list, consistent with accepted photon-time and event-camera timestamp families.
- **Rights:** opened the downloaded DataCite JSON and NASA license page. The cc0-1.0 rightsList is on the d6_events collection itself, and the CC0 sentence for NASA-led missions is present.
- **Novelty:**
  - grepped `datasets/`, `staging/` manifests, `attempts/dataset_status.tsv`, `pipeline/candidates.tsv` and `transformer/source_data` for MAVEN STATIC, mvn_sta and TT2000-epoch primaries: none;
  - `novelty.py --type/--instrument/--archive`: 0 matches;
  - `novelty.py --url` crashes on an existing corpus URL ("Invalid IPv6 URL"), so the URL check was done by manual host and path grep.
- **Cosmetic issue (non-blocking):** the manifest resource note and `download.sh` comment say the files are "1.0-6.6 MB"; the selected files are 1.43–6.19 MB.
