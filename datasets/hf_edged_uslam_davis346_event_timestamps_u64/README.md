# Edged-USLAM drone dataset: DAVIS346 asynchronous event timestamps (uint64 ns)

These are per-event timestamps of the iniVation **DAVIS346** dynamic vision sensor
(346 × 260) on a quadrotor flying in a Vicon motion-capture room. They come from the
Edged-USLAM dataset (Sarıözkan, Şahin, Álvarez-Tuñón, Kayacan, *Edged USLAM:
Edge-Aware Event-Based SLAM with Learning-Based Depth Priors*, ICRA 2026).

Each sample is one `/dvs/events` `dvs_msgs/EventArray` ROS message, which is one
driver event packet covering about 30 ms and holding about 10k–35k events. The sample
holds the timestamps of all its events in stored order, as little-endian `uint64`
nanoseconds since the Unix epoch.

## Source

- Hugging Face dataset `sebnem-byte/drone-navigation-event-camera`, pinned
  git revision `23fc89c1e188593675b5624dd2bd2e6f7de71811` (lastModified
  2026-02-17): https://huggingface.co/datasets/sebnem-byte/drone-navigation-event-camera
- Project page: https://sebnem-byte.github.io/edged-uslam.github.io/
- License: **CC BY 4.0**. The dataset card's YAML front matter says `license: cc-by-4.0`, and the HF API
  returns the same value as `cardData.license` at the pinned revision. This is
  the only rights statement: the repository has no separate LICENSE file. `download.sh`
  re-checks both sources. Please cite the paper:

  ```
  @inproceedings{sariozkan2026edged,
    title={Edged USLAM: Edge-Aware Event-Based SLAM with Learning-Based Depth Priors},
    author={Sarıözkan, Şebnem and Şahin, Hürkan and Álvarez-Tuñón, Olaya and Kayacan, Erdal},
    booktitle={IEEE International Conference on Robotics and Automation (ICRA)},
    year={2026}
  }
  ```

### Bag subset (`bags.tsv`, chosen with `discover.sh`)

`discover.sh` profiled all 13 bags (12.5 GB) using only their 8 KiB heads and
trailing index sections. The recipe takes three bags with **Unix-epoch ROS time**,
covering two motion conditions and one illumination condition:

| bag_id | repo path | bytes | /dvs/events msgs | condition |
|---|---|---:|---:|---|
| circle_filtered | motion/filtered/circle_filtered.bag | 517,920,567 | 1,232 | IR-filtered lens, circle flight, 2025-05-02, 41 s |
| dark_manual_filtered | motion/filtered/dark_manual_filtered.bag | 458,541,636 | 1,492 | IR-filtered lens, manual flight in the dark, 2025-05-02, 50 s |
| low_lit | illumination/low_lit.bag | 711,753,749 | 1,966 | low light (< 5 lux), 2025-07-16, 66 s |

The download totals 1,688,215,952 B. Each file is pinned by its LFS SHA-256.
Realized output (build 2026-12-16): 4,503 samples, 81,608,568 events, 652,868,544 B of `uint64`
(median 15,099 events per sample, min 1,032, max 134,044), under the 1 GB cap.

Bags left out:
- `motion/unfiltered/auto_circle_unfiltered.bag` records **boot-relative**
  ROS time (t0 = 402.8 s) instead of epoch time. That is a different magnitude
  regime for absolute uint64 timestamps.
- The other nine bags are left out only to keep the output bounded.

The README's lens/folder description does not say, file by file, whether `illumination/` bags
used the IR filter. The `condition` column of each sample's index row
records what is known.

## Format and conversion

Bags are ROS1 bag V2.0 with **uncompressed** chunks. Every chunk is checked, and
`bz2`/`lz4` chunks are fatal. Records used: bag header (op 3), chunk (op 5),
connection (op 7), message (op 2), chunk info (op 6) and index data (op 4).

`dvs_msgs/EventArray` (connection md5 `5e8beee5a6c107e504c2e78903c224b8`) has this layout:

```
std_msgs/Header: uint32 seq, time stamp (uint32 secs, uint32 nsecs), string frame_id (uint32 len + bytes)
uint32 height (=260), uint32 width (=346), uint32 n
n × dvs_msgs/Event, 13 packed bytes '<HHIIB': uint16 x, uint16 y, uint32 ts.secs, uint32 ts.nsecs, uint8 polarity
```

Each emitted value is `ts.secs * 1_000_000_000 + ts.nsecs`. This is ROS's own canonical 64-bit
integer form of the `time` type (`rospy.Time.to_nsec()`, `ros::Time::toNSec()`).
The series is therefore declared `derived_operational_numeric`, since the wire stores
the two uint32 words separately. No other transform is applied. Values stay
absolute: no rebasing, delta encoding, sorting, de-duplication or per-pixel splitting.

What the data looks like (full build, all 4,690 `/dvs/events` messages decoded):
- Timestamps sit on the sensor's 1 µs tick plus a constant sub-µs offset per bag:
  +328 ns (circle_filtered), +688 ns (dark_manual_filtered), +888 ns (low_lit).
  Every one of the 81.6M kept events has its bag's residue. The index records the residues for each sample.
- Within a message, timestamps never decrease: there are 0 backward steps in all three bags.
  Equal consecutive timestamps: 9,900,906 (circle_filtered, 36 %), 4,387,617
  (dark_manual_filtered, 22 %) and 9,720,268 (low_lit, 28 %).
- Had backward steps appeared, they would be kept and counted per sample
  (`backsteps`, `max_backstep_ns`). They are never sorted away.
- Skipped messages with fewer than 1,000 events: 55 in circle_filtered (10,756 events),
  12 in dark_manual_filtered (6,827) and 120 in low_lit (30,789).

## Samples

- One sample per `/dvs/events` message with **≥ 1,000 events**. Smaller start-up
  packets are skipped and counted per bag in
  `filtered/<id>/ingest_stats.json`. Messages are never concatenated.
- Path: `samples/<id>/dvs_event_ts_ns_u64/<bag_id>/<msg_index:05d>_seq<header_seq:06d>.bin`.
  `msg_index` is the message's position among the bag's `/dvs/events` messages
  in file order.
- Each index row in `index/<id>/samples.jsonl` also carries `bag_id`, `condition`,
  `header_seq`, `header_stamp_ns`, `bag_receive_time_ns`, `chunk_pos`,
  first/last/min/max, `backsteps`, `equal_steps`, `max_forward_gap_ns`,
  `distinct_values`, `subus_residues` and `sha256`.
- x, y and polarity are not emitted. Pixel addresses are already covered by
  `tumvie_prophesee_gen4_events_xy_u16`. `/dvs/image_raw`, `/dvs/imu` and the
  pose topics are never decoded.

## Scripts

- `download.sh` runs the following steps:
  1. A liveness check.
  2. HF API listing at the pinned revision: revision sha, `cc-by-4.0`, and each bag's size and LFS sha256.
  3. Dataset card check: `license: cc-by-4.0`.
  4. A resumable, stall-bounded curl of each bag into `.part`. The file is renamed only after it passes these checks:
     - exact size and SHA-256
     - `#ROSBAG V2.0` magic and the pinned bag header
     - a parsable index section with exactly one `/dvs/events` EventArray connection and the pinned message count
     - `compression=none` on every chunk
- `build.sh` runs `scripts/selftest.py`, then `scripts/build_events.py`. The build walks the bag body sequentially
  (`scripts/rosbag1.py`).
- `verify.sh` runs `scripts/verify_events.py`, a separate reader that shares no code with the
  build. It reaches every message through the chunk-info and per-chunk index-data records,
  checks that each indexed offset is an events message with the indexed time,
  and decodes it with a whole-message `struct.Struct`. It then requires:
  - byte equality with every sample, and every index statistic
  - the exact on-disk inventory and equal skip counts
  - manifest totals matching the output
  - floors, ≥ 100 distinct values per sample, and the 1 GB cap
- `discover.sh` documents how the subset was chosen, using small range requests only.

## Breadth check (Strict v2)

Pilot (2026-12-16): 15-chunk range reads from the middle of each bag gave 116 messages.
`zlsim.py gate` returned **STRONG** (nearest fdist 0.55, no clone).

Full build (2026-12-16, all 4,503 samples): `zlsim.py gate` returned **STRONG**, with no redundant
series, no sibling clones, no fill or interleave warnings, top operation `zl.delta_int`,
own ratio 22.3 and gap −0.43 %. Nearest families:

| family | fdist | d_bf | clone |
|---|---:|---:|---|
| `nist_belltest_2015_timetagger_find_sync_timetags_u64` | 0.634 | 1.01 | no |
| `tr_ood:binance_kline_open_time_ms_u64` | 0.640 | 5.66 | no |
| `tr_train:cms__collection6` | 0.648 | 0.68 | no |
| `tr_train:h1__collection1` | 0.652 | 0.017 | no |
| `tr_train:gharchive_event_id` | 0.688 | 0.41 | no |

`h1__collection1`'s compressor compresses this series almost as well as its own compressor does
(d_bf 0.017), but the two feature fingerprints are far apart, so it is not a clone.
`crossref_indexed_ts_u64` is not among the 10 nearest families.
