# Snapshot Serengeti camera-trap capture time uint32 development

## Outcome

`lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32` was accepted with no repair cycles.

It has one primary series, `capture_time_s_u32`:
- **Value:** the capture time of every Snapshot Serengeti image in seasons S1–S11, in whole seconds since 1970 on the naive camera clock (UTC+3, stored as if UTC).
- **Order:** camera counter order (roll, then frame counter), never sorted by time.
- **Sample:** one camera site × season deployment.
- **Storage:** little-endian uint32.

Novelty kind is `new_source`. It is the first camera-trap trigger log and the first LILA BC material in the corpus. u32 epoch-second event-time families already exist, so it is not a new modality:
- local: `imos_atf_pinger_tag_detection_timestamp_s_u32`, `hf_yandex_yambda50m_listen_timestamp_s_u32`, `routeviews_linx_rib_route_originated_time_u32`
- downstream: `metadata_epoch_u32`

## Source and rights

- **Page:** LILA BC Snapshot Serengeti, https://lila.science/datasets/snapshot-serengeti. It says: "This data set is released under the Community Data License Agreement (permissive variant)". Its schema.org block has `"license" : "https://cdla.dev/permissive-1-0/"` and lists `SnapshotSerengeti_S1-11_v2_1.json.zip` as a distribution. `download.sh` re-checks this text on every run.
- **Citation:** Swanson et al. 2015, *Sci. Data* 2:150026.
- **Resource:** `https://storage.googleapis.com/public-datasets-lila/snapshotserengeti-v-2-0/SnapshotSerengeti_S1-11_v2_1.json.zip`, with the Azure mirror as fallback.
  - Size 188,504,736 B, MD5 `bbf087be2ebfe83916a741ed33b53aa6`, sha256 `08cdc48f…6d61`.
  - One zip64 member, `SnapshotSerengeti_S1-11_v2.1.json`: 5,553,481,285 B, CRC 0x22d61cad, checked by a full read.
  - Only metadata is fetched; no images.
- **Safety:** LILA removed the human images. Only capture times are emitted: no labels, coordinates or people. The grid cell code appears only in sample names.

## Shape and conversion

- **Natural record:** one camera site × season deployment, made of all its rolls (SD-card retrievals, 1–6 per sample).
- **Conversion:** `images[].datetime` `YYYY-MM-DD HH:MM:SS` → `calendar.timegm` → `<I`. It is lossless at the source's 1 s resolution, with no offset, delta coding, time sort or dedup.
- **Parsing:** the 5.55 GB member is streamed with `json.JSONDecoder.raw_decode`.
  - `file_name` must match a strict regex; S11 uses a `SER_` prefix, accepted only when the season directory and the base name agree.
  - `location` must equal the site directory, and a duplicate counter key is fatal.
- **Drops:**
  - 0 missing or unparseable datetimes.
  - 1 filesystem copy, `SER_S11_G06_R2_IMAG0575 (2).JPG`, with the same timestamp as its listed base frame.
  - 1 constant group, `S09_J10` (3 images).
- **Kept as published:** clock errors and the 170 negative steps.
- **Order check:** counter order equals the published JSON order everywhere except `S11_G01`.

## Accepted output

- Samples: 1,900. Values: 7,178,436 (from 7,178,440 images). Bytes: 28,713,744.
- Images per season: S1 411,414, S2 573,200, S3 392,507, S4 531,554, S5 827,224, S6 462,846, S7 832,153, S8 980,256, S9 982,404, S10 685,481, S11 499,401 (499,400 kept).
- Values per sample: median 2,731, min 4, max 23,757. 451 samples have fewer than 1,000 values; they are kept at the natural boundary.
- Value range: 1,262,718,174 to 1,526,851,755. Both extremes are camera date errors.
- Steps between consecutive values:

| step | count |
| --- | --- |
| 0 s | 4,519,223 (62.97 %) |
| 1–59 s | 13,672 |
| 1–60 min | 2,367,264 |
| 1 h or more | 276,207 |
| negative | 170 |

- Counter prefixes: IMAG 6,459,977, PICT 718,462. No roll mixes the two.
- Strict v2: **OK**.
  - Own best ratio 4.25 (top op `zl.delta_int`), production gap -4.47 %.
  - Nearest neighbours: local `hf_musicnet_note_onset_sample_index_u32` (fdist 0.330, d_bf 0.51) and `tr_train:metadata_epoch_u32` (fdist 0.357).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it exited 0 in 2 min. It is an independent line-based parser with `strptime` arithmetic and re-derives all 1,900 samples byte for byte, the index min/max, the floors and the manifest totals.
- **Byte scan (struct, all samples):**
  - The top byte spans 75–91, so the values use the upper bytes.
  - No two sample files are identical.
  - Per season, the zero-step share is 0.623–0.644, 1–60 min steps are 0.31–0.34 and steps of 1 h or more are 0.033–0.048. The material is homogeneous across seasons and camera models.
  - `S01_B04` decodes exactly to `timegm` of the raw JSON datetimes (1279470374, 1279470390, 1279606446).
- **Repeated values (corrects the builder's framing):**
  - In a raw JSON scan of the first 1.5 M images (545,867 seq_ids: 476,809 of 3 frames, 68,607 of 1), `datetime` is constant within every sequence.
  - Swanson et al. 2015 document `DateTime` per capture event (`CaptureEventID`, `NumImages`, "Time zone is UTC + 3:00"), with image sets of "1–3 photographs taken in a single burst of ~1 s".
  - So the zero steps are the event stamp repeated across the frames of a burst, which is how the source publishes it, rather than independent per-frame EXIF seconds.
  - It is still the native per-image field, with nothing added locally. Collapsed to one value per event, the median sample would still be about 1,018 values (about 2.66 M total), so passing the floor does not depend on the repeats.
- **Rights:** I read the license sentence and the schema.org license field in the saved LILA page; both cover this exact metadata zip.
- **Novelty tooling:**
  - `novelty.py --terms` finds only this candidate.
  - `--url` crashes in the tool's `normalize_url` (Invalid IPv6 URL on an existing corpus URL), so I grepped manifests, the registry and the ledger by hand: no LILA or Serengeti hosts.
  - `--type`/`--instrument`/`--archive` give 0 matches.
- **Documentation nits (not blocking):**
  - The card's "single camera model family (ScoutGuard SG565)" and the manifest's "ScoutGuard-type … EXIF time" are imprecise. The paper says S1 used DLC Covert II cameras, 2011 a mix of DLC Covert Reveal and SG565, and SG565 only from 2012. `DateTime` is published per capture event.
  - The card claims `new_modality`; the correct label is `new_source`.
