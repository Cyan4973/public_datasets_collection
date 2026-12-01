# Jammertest 2025 GPS L1 C/N0 pass tracks uint8: development

## Outcome

`hf_simulamet_jammertest25_gsv_cn0_u8` is accepted. It holds per-satellite GPS L1 C/A carrier-to-noise density (C/N0, integer dB-Hz) as reported in NMEA 0183 GSV sentences by two Sierra Wireless AirPrime 7455 GNSS modules on one OpenWrt measurement node (node 3102). The data was recorded during the Jammertest 2025 live jamming and spoofing campaign on Andøya, Norway. Each sample is one satellite pass as tracked by one module, stored as raw uint8.

On novelty: GNSS signal strength already exists in the corpus at 64 bits (`noaa_cors_rinex_observations_f64` series `gnss_signal_strength_dbhz_f64`, and downstream `noaa_cors_signal_strength_f64`, both RINEX S-observables from geodetic CORS receivers). This recipe is a different source and receiver class, at the native integer width of the NMEA field. It is new content in a known modality, not width-only. The measured breadth verdict is OK: the nearest 8-bit family is `noaa_asos_1min_pg1_wind_speed_u8`, at distance 0.0587.

## Source and rights

- Source: Hugging Face `SimulaMet/gnss-nmea-jammertest25`, pinned at commit `5d85e0416cb661c27dd931ea84f094a8dcb6b6f4`
- File: `constellation.csv`, 111,329,822 bytes, LFS sha256 `bbcdc275f7ef610e00d93f9c688f68c3d81199164a208d9b89af4e8349781435`. Columns: ts, node_id, module_id, prn, elevation, azimuth, snr, system. 2,119,850 rows.
- License: CC BY 4.0. The pinned dataset card `README.md` (2,909 bytes, sha256 `e3963457…`) declares `license: cc-by-4.0` in its front matter, and `download.sh` re-checks this. The Hub API record shows `cardData.license = cc-by-4.0`, not gated, not private.
- Citation: Mekrache, Evang, Gomola, Cicic, *GNSS Jamming and Spoofing Detection Using NMEA Data*, ICL-GNSS 2026.

## Shape and conversion

- Keep `system == GP` and PRN 1–32. Drop 3,607 GLONASS rows and 20,733 SBAS rows (PRN 33–64, geostationary, so no pass structure).
- Drop 2,511 blank-SNR rows ("in view, not tracked"); none are filled. SNR must be an integral value in 1..99, otherwise the build fails. No such value occurs.
- At most one report per (node, module, PRN, second). Module 2, mostly on 2025-09-16, emits extra partial GSV groups a few ms around the full cycle that repeat the same SNR. Within a second, the row from the largest same-timestamp group wins, with ties going to the earliest row. This drops 122,592 rows: 121,070 with the same SNR as the kept row and 1,522 differing.
- Each (module, PRN) stream is sorted by time and cut at gaps over 600 s. Segments under 1,000 values are dropped (376 segments, 103,920 values); no constant segments occurred.
- Values are written unchanged as uint8, one byte per report. There is no resampling, interpolation or averaging. Modules are never interleaved.

## Accepted output

- Rows read: 2,119,850. Candidates: 2,092,999. Retained after dedup: 1,970,407. Segments: 779.
- Primary samples: 403 (201 module 1, 202 module 2). Per module-day: 15 Sep 33/32, 16 Sep 54/53, 17 Sep 71/72, 18 Sep 43/45.
- Primary values and bytes: 1,866,487.
- Sample size: min 1,032, median 3,848, max 16,077 values.
- Value range: 12–62 dB-Hz.
- Aggregate sha256 of the samples concatenated in index order: `388917303b9c9014826278c7849a7e8bb0ae2138047004fb43eebfca8d408cdb`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` and it succeeded. It independently re-derives every sample byte, the sha256, min/max and drop counts, and checks the manifest totals.
- **Local-only build:** `build.sh`/`build.py` read only the local CSV. No credentials appear in any script.
- **Row accounting:** I parsed the raw CSV myself. The row accounting closes exactly, and my independent first-row-per-second parse gives the same 1,970,407 retained rows (922,793 module 1 + 1,047,614 module 2).
- **Partial GSV groups:** Inspected in the raw data (e.g. module 2, 2025-09-16 16:00:42–46). The 3-PRN groups repeat the full group's SNR exactly, so the dedup is justified. Rare module-1 double full groups a few ms apart are the "late stamp" case the README acknowledges (1,522 rows).
- **Bytes:**
  - Unimodal value histogram peaking at 38–41 dB-Hz.
  - Deltas are 0 for 54.5% of steps and ±1 for 36.6%.
  - About 82% of report intervals are 1 s; the rest are dropouts and jamming outages.
  - Per-sample mode share has p90 0.30 and max 0.69. The flat samples are 51–55 dB-Hz spoofing intervals on 2025-09-17, where several PRNs start at the same instant. That is real receiver output, kept and documented.
- **Duplicates:** Module 1 vs module 2 at the same PRN and second are equal only 12.6% of the time, with differences spread over ±15 dB, so they are not near-duplicates. Sample hashes are unique, and there is one duplicate 256-byte window across the whole output.
- **Natural records:** Elevation over the three longest tracks rises, peaks and sets over 4–6 h, so these are genuine passes, not joined records.
- **Novelty:**
  - `novelty.py --url/--terms` finds no other recipe on this source.
  - `--type/--instrument/--archive` return 0.
  - The existing f64 C/N0 families (CORS RINEX) are a different source.
- **Volume:** 1.87 MB is the whole population (one node, two modules, four days). It is in line with other accepted u8 families such as `movebank_lotek_collar_activity_xy_u8` (1.84 MB) and `uci_mhealth_activity_state_u8` (1.22 MB).
- **Minor notes, no repair needed:**
  - The manifest says "UTC second", but the card describes the timestamps as local node clock. Grouping by second is unaffected by a whole-hour clock offset.
  - Internal outages under 600 s stay inside a track without markers. This is documented.
