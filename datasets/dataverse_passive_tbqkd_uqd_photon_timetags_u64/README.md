# Passive time-bin QKD: UQDevices time-tagger photon detection time tags (uint64)

Native little-endian `uint64` detection time tags from the UQDevices time
tagger of a passive time-bin quantum-key-distribution (QKD) experiment at the
University of Waterloo (R. Tannous et al., "Towards Fully Passive Time-Bin
Quantum Key Distribution over Moving Free-Space Channels" and the multimode
fibre study "Towards Fully Passive Plug and Play Time-Bin QKD over Multi-Mode
Channels"). The data are deposited on Harvard Dataverse:
[doi:10.7910/DVN/3ODODO](https://doi.org/10.7910/DVN/3ODODO), version 2.0,
released 2025-05-22, license **CC0 1.0**.

There are two primary series, one per station:

| series | samples | what one sample is | values | bytes |
|---|---|---|---|---|
| `bob_timetag_u64` | 7 | one Bob receiver acquisition file, **whole** | 302,911 to 7,940,270 (15,096,672 total) | 120,773,376 |
| `alice_timetag_u64` | 7 | the **first 8,000,000 records** of one Alice-station acquisition file (a bounded prefix, **not** the whole run) | 8,000,000 each (56,000,000 total) | 448,000,000 |
| `channel_u8` (auxiliary) | 14 | the channel byte of the same records | 71,096,672 | 71,096,672 |

Primary output: 568,773,376 B. Download: 639,870,048 B of `.dat` data plus
about 25 KB of metadata.

## Source and format

The dataset README (datafile 6933509, MD5 `200bab2834c833e5c986c09c9f875221`) says:

> Binary Little-Endian. Each time tag is 9 bytes long: First byte is an integer
> representing the channel number. Next 8 bytes are an integer representing the
> time tag in time tag units of 156.25ps. ... channel 11 is a GPS channel for
> synchronization and occurs at roughly 1 pulse per second. ... scenario 1 data
> is labelled nopiezo, scenario 2 data is labelled piezo.

Probes made on 2026-12-20 confirmed the following:

- Every one of the 14 `.dat` sizes is a multiple of 9.
- Each file starts with a channel-11 tag at time 0, so tags restart at 0 per
  acquisition.
- Bob files use channels 12 and 13 (the two detectors) plus 11 (GPS). GPS tags
  fall exactly on multiples of 6,400,000,000 ticks (1 s at 156.25 ps). The full
  build confirms this for all 14 samples, Alice included.
- Alice files use detector channels 1, 2, 4, 5, 6, 7, 8 (plus a few 9) and 11.
  Coincident tags (zero steps) occur.
- `free-space-moving-2_Bob.dat` was decoded in full: 401,864 tags, 0 backward
  steps, last tag 5.632e11 (≈ 2^39, 88 s). It still has the epoch-10/13
  labelling defect described below.

`sources.tsv` pins the 14 files. For each file it records the datafile id,
directory, name, size and Dataverse MD5, plus the fetched byte count. For each
Alice prefix it also records the SHA-256 of the head and prefix-tail windows
(65,529 B = 7,281 records each), taken from range probes. The receiver/transmitter
`Motion (*.tab)` files are platform-motion logs. They are a different material,
so they are not fetched.

| station | scenario | file | datafile | size (B) | fetched |
|---|---|---|---|---|---|
| Bob | free-space moving 1..5 | `free-space-moving-{1..5}_Bob.dat` | 10218976, 10218983, 10218989, 10218990, 10218980 | 2,726,199 to 4,284,684 | whole |
| Bob | mmf 15 m, no piezo | `mmf-15m-nopiezo-tags-Bob.dat` | 6933512 | 45,564,075 | whole |
| Bob | mmf 15 m, piezo | `mmf-15m-piezo-tags-Bob.dat` | 6933508 | 71,462,430 | whole |
| Alice | free-space moving 1..5 | `free-space-moving-{1..5}_Alice.dat` | 10218975, 10218991, 10218988, 10218972, 10218971 | 954,037,431 to 1,469,119,068 | bytes 0-71,999,999 |
| Alice | mmf 15 m, no piezo | `mmf-15m-nopiezo-tags-Alice.dat` | 6933510 | 564,168,060 | bytes 0-71,999,999 |
| Alice | mmf 15 m, piezo | `mmf-15m-piezo-tags-Alice.dat` | 6933511 | 296,325,567 | bytes 0-71,999,999 |

## Why the Alice samples are bounded prefixes

Taken whole, the 7 Alice files are 7.27 GB upstream (32.9M to 163.2M records
each). As uint64 they would be about 6.5 GB, well over the 1 GB primary cap. Each
Alice sample is therefore the first 8,000,000 records of its file (72,000,000 B,
9-byte aligned), fetched with an HTTP range request (`bytes=0-71999999`, answered
206). This is a coherent leading part of each acquisition, as the tagger stored
it. It covers about the first 5 s of the free-space runs (≈1.56 M tags/s) and
about 7.7 s (no piezo) and 14.6 s (piezo) of the fibre runs. Tag values reach about 2^35 to 2^37 ticks. The
README, manifest and index (`is_bounded_prefix`, `byte_range`, `source_file_bytes`)
all describe these samples as prefixes, not runs.

## Source-side 2^32-epoch labelling defect (kept as stored)

Call `tag // 2^32` the tag's *epoch* (one epoch = 2^32 ticks ≈ 0.671 s). Nine
acquisitions run past 10·2^32 ticks (≈ 6.71 s): all 7 Bob files and the 2 mmf
Alice prefixes. In every one of them, **no detector tag lies in epoch 10**, that
is in [10·2^32, 11·2^32) = [42,949,672,960, 47,244,640,256) ticks (≈ 6.71-7.38 s).
The only record there is the 7 s GPS tag. Epoch 13 holds roughly one extra
epoch's worth of detector tags. About 0.67 s of detections per run are therefore
stored with the upper 32-bit word 3 too high, that is +3·2^32 = 12,884,901,888
ticks (≈ +2.01 s) late. The defect is in the source files. The recipe keeps those
tags exactly as stored: no relabelling, no sorting and no removal, because
"correcting" them would be a local remap.

Per-sample counts of non-GPS tags, from the realized build (index fields
`detector_tags_epoch10` / `detector_tags_epoch13`). Epoch 9, 11, 12 and 14 counts
are shown for comparison:

| sample | epoch 9 | epoch 10 | epoch 11 | epoch 12 | epoch 13 | epoch 14 |
|---|---|---|---|---|---|---|
| bob_free_space_moving_1 | 2,968 | 0 | 2,956 | 3,121 | 5,957 | 3,098 |
| bob_free_space_moving_2 | 2,995 | 0 | 2,953 | 2,979 | 5,954 | 2,959 |
| bob_free_space_moving_3 | 3,187 | 0 | 3,095 | 2,960 | 5,736 | 2,188 |
| bob_free_space_moving_4 | 3,399 | 0 | 2,980 | 3,001 | 7,717 | 3,078 |
| bob_free_space_moving_5 | 3,136 | 0 | 3,081 | 3,133 | 6,294 | 3,133 |
| bob_mmf_15m_nopiezo | 54,559 | 0 | 56,010 | 56,486 | 111,321 | 56,705 |
| bob_mmf_15m_piezo | 89,152 | 0 | 89,459 | 89,272 | 178,160 | 88,655 |
| alice_mmf_15m_nopiezo (prefix) | 697,961 | 0 | 315,044 | 0 | 700,020 | 0 |
| alice_mmf_15m_piezo (prefix) | 369,680 | 0 | 370,130 | 368,989 | 738,449 | 369,430 |

The record placement of the relabelled tags differs between files:

- **Bob free-space 1-5 and `bob_mmf_15m_nopiezo`:** the relabelled tags sit in
  time order among the genuine epoch-13 tags, so these files have 0 backward
  steps even though they contain the defect.
- **`bob_mmf_15m_piezo`:** the relabelled tags form an out-of-order block of
  89,117 records (records 910,772-999,888). It sits inside the genuine epoch-11
  records and ends at a ~1M-record tagger buffer boundary. This block causes the
  file's single backward step (11,849,665,873 ticks ≈ 1.85 s, epoch 13 → 11).
- **`alice_mmf_15m_piezo` (prefix):** a relabelled block of 308,777 records
  directly follows the epoch-10 GPS tag. Both backward steps come from relabelled
  blocks: 12,180,019,948 ticks (13 → 11) at record 3,999,556, and 1,966,516,549
  ticks (13 → 13) at record 4,999,445, where relabelled and genuine epoch-13 tags
  meet at a buffer boundary.
- **`alice_mmf_15m_nopiezo` (prefix):** the prefix ends inside genuine epoch 11
  (last tag 49,176,660,748 ticks ≈ 7.68 s), so it never reaches genuine epoch 12
  or 13. All 700,020 of its epoch-13 tags are relabelled epoch-10 detections, in
  two blocks (14,288 and 685,733 records). Each ends at a buffer boundary and
  gives one of the two backward steps (8,678,384,465 and 10,957,937,331 ticks,
  13 → 11). Its maximum tag (60,129,093,002 ≈ 9.40 s, 36 bits) is a relabelled
  tag.
- **The 5 free-space Alice prefixes** end at ≈ 5.1 s (35 bits), before epoch 10.
  They are unaffected: epoch 10 and epoch 13 counts are both 0.

Every backward step in the output comes from these relabelled blocks. Backward
steps are counted per sample (`backsteps`, `max_backstep_ticks`), and build and
verify allow at most 10,000 per sample. The epoch counts are descriptive. Verify
recomputes them and they must match the index, but no threshold is applied to
them.

## Other realized-build facts (2026-12-20, every record checked)

- GPS channel-11 tags lie exactly at multiples of 6,400,000,000 ticks (1 s) in
  **all 14** samples, Bob and Alice. The published time base is GPS-referenced
  and every file starts with a GPS tag at 0. Each Bob file also ends on a GPS
  tag.
- Each Alice file's first detector tag sits at a fixed offset from the initial
  GPS tag: 0 ticks in all 5 free-space files and 828 ticks in both mmf files.
  The Bob files' first detector tags vary (10,221 to 2,562,764 ticks).
- Equal (coincident) steps: 0 in the Bob free-space files, 17 in
  `bob_mmf_15m_nopiezo`, 46 in `bob_mmf_15m_piezo`, and 328 to 866 per Alice
  prefix.
- Extent: Bob free-space runs last 68-105 s and Bob mmf runs 60 s. These reach
  39-40 bits. The Alice prefixes reach 35 bits (free-space, ≈ 5.1 s), 36 bits
  (mmf nopiezo, genuine extent ≈ 7.7 s) and 37 bits (mmf piezo, ≈ 14.6 s).

## Conversion

- `bob_timetag_u64` / `alice_timetag_u64` (**primary**): bytes 1-8 of every
  record, read as uint64 LE and written in record order, bit-exact. There is no
  offset removal, no sorting, no deduplication, no deltas and no split by
  channel. The GPS channel-11 tags stay in the stream. There is one sample per
  acquisition file per station.
- The two stations are separate series. They share the tagger, the tick and the
  record format, but Bob has 2 detectors and Alice has 6 to 8, at higher
  density and with coincident tags, so their step statistics differ. They are not
  symmetric siblings. Splitting by detector channel would only produce redundant
  sibling streams, so it is not done.
- Within each station, the free-space and the 15 m multimode-fibre scenarios
  share the instrument and tick lattice and differ in click rate. This is
  regime variety within one material. The scenario is recorded per sample in
  the index (`scenario`).
- `channel_u8` (**auxiliary**): byte 0 of every record, unchanged, for
  demultiplexing. It does not count toward floors.

## Validation

- `download.sh` validates every file and refetches on failure:
  - the version-2.0 dataset record (CC0-1.0, RELEASED; every pinned datafile has
    the pinned name, directory, size and MD5, and is unrestricted)
  - the README MD5 and its 156.25 ps statement
  - for Bob: exact size and MD5
  - for Alice: exact size and both window SHA-256 values
  - for all files: 9-byte framing, the station channel set (Bob ⊆ {11,12,13}
    with ≥ 2 detectors; Alice ⊆ {1..9, 11} with ≥ 4 detectors), GPS present,
    first tag 0, ≥ 100,000 records and ≤ 10,000 backward steps
- `build.sh` re-runs these checks from local files only. It records per-sample
  statistics in the index (min, max, first, last, bit length, increasing, equal
  and backward steps, GPS count, descriptive `detector_tags_epoch10` /
  `detector_tags_epoch13`, SHA-256) and the full fetched-file SHA-256 in
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` is a separate implementation. It splits the records into byte
  lanes with extended slicing (no `struct`), compares both series byte for byte,
  recomputes every index statistic from the stored words (the epoch counts from
  the upper-word byte lanes, compared with the index but not thresholded), and requires tags to
  exceed 2^32 in every sample. It also rejects duplicate or degenerate samples
  and checks the sample inventory, the manifest totals, the floors and the
  1 GB cap.

## Scripts

```
bash staging/dataverse_passive_tbqkd_uqd_photon_timetags_u64/download.sh
bash staging/dataverse_passive_tbqkd_uqd_photon_timetags_u64/build.sh
bash staging/dataverse_passive_tbqkd_uqd_photon_timetags_u64/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/dataverse_passive_tbqkd_uqd_photon_timetags_u64/`.
`scripts/tbqkd.py selftest` checks the parser on synthetic records, including
corrupted framing, channel and first-tag cases.

## Citation

Tannous, Ramy, 2023, "Data from: Towards Fully Passive Time-Bin Quantum Key
Distribution over Moving Free-Space Channels", https://doi.org/10.7910/DVN/3ODODO,
Harvard Dataverse, V2. CC0 1.0: no attribution is required, but this citation
is given as a courtesy.
