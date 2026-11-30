# Safecast bGeigie drive-log Geiger CPM uint8 development

## Outcome

Accepted `safecast_bgeigie_nano_cpm_u8`, the first terrestrial ionizing-radiation count-rate family in the corpus. Each sample is the device-reported counts-per-minute stream of one approved Safecast bGeigie mobile-survey log. CPM is a 60 s sliding sum of twelve 5 s Geiger–Müller count bins, logged every 5 s.

The raw 5 s count field is deliberately not emitted, because it was redundant with an existing u8 photon-count family. The CPM stream is the instrument's primary logged output, and its sliding-window construction makes it strongly autocorrelated.

## Source and rights

- Source: approved bGeigie imports listed by `https://api.safecast.org/bgeigie_imports.json` (order=id asc, by_status=done, status=approved), fetched from the public import bucket `safecastapi-imports-production-us-west-2.s3.amazonaws.com/uploads/bgeigie_import/source/`.
- Pinned objects: 1,644 `.LOG` files, 589,891,579 bytes. Each has its exact size and MD5 (= API md5sum = S3 ETag) recorded in `sources.tsv`.
- Selection: every 4th API page (509 pages, 12,700 imports). Eligibility: Drive/None subtype, at least 1,000 lines, unique MD5 (7,565 eligible). From those, 2,000 were taken at evenly spaced id ranks, and a 4 KiB head probe was required to show only checksum-valid `$BNRDD` sentences. That probe dropped 237 `$BMRDD` (Mini), 101 `$CZRDD`, 7 `$BGRDD`, 2 `$BNXRDD`, 1 unreachable object and 8 failing heads.
- License: CC0 1.0. safecast.org/data/: "Safecast data is published under a CC0 designation This is a public domain designation and means the data is free and open for anyone to use under any circumstance." safecast.org/licenses/ applies CC0 to "Data (including measurement data)" and states that contributors of "data from your Safecast device" license it to all the world under these licenses.

## Shape and conversion

- Natural record: one bGeigie import, i.e. one uploaded `.LOG` file.
- Line policy: a valid sentence is `$...*HH` with a correct XOR checksum. For `$BNRDD`, CPM is the digits-only field index 3. Status `A` is kept. Status `V` is dropped: per the firmware it means the window is not yet full after power-on, or CPM is 0.
- A log is rejected whole if it has:
  - any checksum-valid foreign sentence;
  - more than 1% corrupt or malformed lines;
  - fewer than 1,000 kept values;
  - any CPM above 255 (no clamping, as in the accepted SNOTEL u8 precedent);
  - a constant series.
- Values are written as raw uint8 in file order, one `<import_id>.bin` per log. No coordinates, timestamps, device ids or names are emitted.
- Known biases: excluding logs above 255 CPM (about 0.77 µSv/h) under-represents high-dose Fukushima-zone drives. Dropped V and bad-checksum sentences leave unmarked gaps in the 5 s cadence.

## Accepted output

- Source logs validated: 1,644
- Kept: 1,587. Rejected: `cpm_over_255` 51, `short` 3, `corrupt` 3, foreign/constant 0.
- Primary samples: 1,587
- Primary values = bytes: 6,345,083
- Minimum / median / maximum sample: 1,000 / 2,982 / 100,709 values
- Value range 1–238, 235 distinct values, largest single-value share 4.09% (32 CPM)
- Upload years 2012–2026. Firmware: 1.0.0–1.4.5 nano, about 26 bGeigieZen logs, 92 without a format header.
- Aggregate SHA-256: `8e7886adc935b949b10ec6615e03fd3db2036896e2d2c257745625a66f6b0c8e`
- zlsim verdict OK: nearest `downstream:midi_note_pitch_u8` at 0.086.

## Judge checks

- **Mechanics:** `gate.py` passed with no warnings. The judge ran `verify.sh`, which passed with every decision and byte re-derived by the independent regex parser and the aggregate SHA equal to build.
- **Bytes:** inspected 8 random samples and the per-sample statistics of all 1,587 logs.
  - Per-log median CPM: 28–46 between the 10th and 90th percentile.
  - The lowest median (7) is a sea-level log off Queensland, where background is genuinely low.
  - Distinct values per log are at least 26, and the largest single-value share is at most 10.3%.
- **Generation process, on the raw logs:** CPM equals the sum of the last twelve 5 s count fields in 5,011,832 of 5,011,833 checkable windows across all kept logs. Cadence is exactly 5 s in 97.5% of intervals.
- **Device mix:** the recipe calls the family Nano-only, but about 26 kept logs carry bGeigieZen firmware headers (`0.1.1zen`, `3.2.x-zen`, `bGeigieZen3.x`). Treat the family as "bGeigie `$BNRDD` / LND7317" rather than strictly Nano hardware. It is still homogeneous:
  - The Zen uses the same LND-7317 2-inch pancake tube (bgeigiezen.safecast.jp/features).
  - It writes the identical `$BNRDD` sentence and the same sliding sum (verified above).
  - Background medians agree across device-ID ranges: 34–41 CPM, and 31 for the 5000 range.
- **Duplicates:** largest cross-log (device, timestamp) overlap for any pair is 0.3%, so there are no re-upload near-duplicates. Four logs (39400, 46929, 35921, 23669) write each sentence twice in the source. That is 0.16% of all values, a faithful source quirk, tolerated.
- **Rights:** CC0 confirmed on safecast.org/data and /licenses. No credentials in any script. `sources.tsv` holds only ids, MD5s, sizes, upload dates, firmware strings and public object URLs.
- **Novelty:** `novelty.py` (URLs, terms, type/instrument/archive) finds no Safecast, Geiger-counter or dose-rate family locally, in staging, in the registry, in the ledger or downstream. Detector-count modalities exist at other widths (BATSE i16, NICER), hence the `new_source` label.
- **Volume:** 6.3 MB kept behind 590 MB (about 93:1, inherent to about 90-byte text lines). The full eligible population (about 9 GB) exceeds the 5 GB cap, so a bounded deterministic subset is justified. Comparable in size to accepted `bam_read_mapq_u8` and `zenodo_mturk_fitbit_heartrate_u8`.
