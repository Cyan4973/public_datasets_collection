# Edged-USLAM DAVIS346 event-timestamp uint64 development

## Outcome

Accepted `hf_edged_uslam_davis346_event_timestamps_u64`. It holds the per-event timestamps from the iniVation DAVIS346 dynamic vision sensor on a quadrotor flying in a Vicon room. They come from the Edged-USLAM dataset (Sarıözkan, Şahin, Álvarez-Tuñón, Kayacan, ICRA 2026).

This is the first event-camera timestamp family in the corpus, and the first material from this source or sensor at any width. The accepted `tumvie_prophesee_gen4_events_xy_u16` holds pixel addresses from a different sensor and dataset; this recipe emits the time axis of a different event camera. Monotone event time-tag streams already exist at 64 bits (`nist_belltest_2015_timetagger_find_sync_timetags_u64`, `fermi_gbm_tte_nai_photon_arrival_times_f64`). Novelty is therefore labelled `new_source`, not `new_modality`.

## Source and rights

- Source: Hugging Face dataset `sebnem-byte/drone-navigation-event-camera`, pinned git revision `23fc89c1e188593675b5624dd2bd2e6f7de71811`. The 13 ROS1 bags total 12.5 GB.
- Bags used (pinned by exact size, LFS SHA-256, bag header and `/dvs/events` message count):

| bag | bytes | condition |
|---|---:|---|
| `motion/filtered/circle_filtered.bag` | 517,920,567 | IR-filtered lens, circle flight, 2025-05-02 |
| `motion/filtered/dark_manual_filtered.bag` | 458,541,636 | IR-filtered lens, manual flight in the dark, 2025-05-02 |
| `illumination/low_lit.bag` | 711,753,749 | under 5 lux, 2025-07-16 |

- Download total: 1,688,215,952 B.
- License: CC BY 4.0. It is stated in the dataset card's YAML front matter (`license: cc-by-4.0`) and returned by the HF API as `cardData.license` at the pinned revision. The repository is neither private nor gated. `dataset_readme.txt` adds no conflicting terms. `download.sh` re-checks both the API and the card. Attribution: the ICRA 2026 paper.

## Shape and conversion

- **Natural record.** One `/dvs/events` `dvs_msgs/EventArray` ROS message, i.e. one driver event packet covering about 30 ms. Messages with fewer than 1,000 events are skipped and counted. They are pre-takeoff and post-landing idle packets at the edges of each bag: 55, 12 and 120 messages, 0.06% of events.
- **Decode.** Pure-stdlib ROS bag V2.0 reader. Only uncompressed chunks are accepted. Connection type and md5 are pinned, and the sensor geometry must be 346x260. Each event is a 13-byte `<HHIIB` record.
- **Value.** `ts.secs * 1e9 + ts.nsecs`, which is ROS `Time.to_nsec()`: exact, invertible, and guarded by nsecs < 1e9. It is written as little-endian uint64. The series is declared `derived_operational_numeric` because the wire stores two uint32 words.
- **What is not done.** No rebase, delta, sort, dedup or per-pixel split. x, y, polarity, APS frames, IMU and pose are not emitted.
- **Excluded bag.** `auto_circle_unfiltered.bag` records boot-relative time, a different magnitude regime. An epoch window of [1.7e18, 1.8e18] is fatal in both build and verify.

## Accepted output

- Series: `dvs_event_ts_ns_u64`, uint64, little-endian
- `/dvs/events` messages decoded: 4,690 (1,232 / 1,492 / 1,966)
- Samples: 4,503 (circle_filtered 1,177, dark_manual_filtered 1,480, low_lit 1,846)
- Primary values: 81,608,568
- Primary bytes: 652,868,544
- Sample size in events: minimum 1,032, median 15,099, maximum 134,044
- Backward steps: 0 in every bag
- Equal consecutive timestamps: 9,900,906 / 4,387,617 / 9,720,268
- Sub-µs residue: constant per bag, 328 / 688 / 888 ns
- Strict v2: STRONG.
  - Top operation `zl.delta_int`, best ratio 22.31, transformer gap −0.43%.
  - Nearest family `nist_belltest_2015_timetagger_find_sync_timetags_u64` (fdist 0.634).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself: exit 0 in about 32 s.
  - The independent index-based reader (chunk-info → op-4 index data → message offsets, whole-message `struct.Struct`) re-derived all 4,503 samples byte-for-byte.
  - It also matched index statistics, the on-disk inventory, skip counts and manifest totals.
- **Build.** `build.sh` reads only local files.
- **Bytes.** I decoded 5 random samples with `struct '<Q'`.
  - Values are valid 2025 Unix-epoch ns and use the full upper bytes.
  - All deltas are multiples of 1,000 ns. The most common deltas are 0, 1, 2 and 3 µs, with a heavy tail up to 71 µs.
  - Sample duration is about 30 ms.
  - Across all index rows: one residue per bag, 0 backward steps, and no time overlap between consecutive messages.
  - The median distinct fraction is 0.73–0.85, and every sample hash is unique.
- **Skips.** The skipped messages are only at bag edges (idle start-up and landing), and the median clears the floor without the filter.
- **Rights.** I read the downloaded card and API JSON. I fetched `dataset_readme.txt` at the pinned revision: no restrictive terms. A grep found no credentials in any script.
- **Novelty.**
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus (tool bug), so I grepped manually for the source host and repo: no prior use.
  - `--terms` matches only TUM-VIE x/y (16-bit) and an unaccepted 32-bit staging candidate.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
- **Notes for the record.**
  - The selftest exercises only a bz2 chunk, not lz4. Any compression other than `none` is still refused by the code.
  - `h1__collection1` has d_bf 0.017 but fdist 0.652, so it is not a Strict v2 clone.
