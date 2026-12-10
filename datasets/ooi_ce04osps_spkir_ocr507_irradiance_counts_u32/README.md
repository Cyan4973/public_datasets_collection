# OOI CE04OSPS SPKIR (Satlantic OCR-507) raw irradiance counts, uint32

Native 32-bit detector counts of the seven spectral channels of the Satlantic
(Sea-Bird) OCR-507 ICSW downwelling spectral irradiance radiometer SPKIRA102 on
the OOI Cabled Endurance Array Oregon Offshore shallow profiler
(CE04OSPS-SF01B). The profiler climbs from 200 m to about 5 m nine times a day,
and the radiometer reports a SATDI7 frame at about 4 Hz around the clock. One
sample is one complete UTC day, arranged channel-planar as a little-endian
uint32 array of shape `[7, N]` (N ≈ 344,000 frames).

- Source: <https://rawdata.oceanobservatories.org/files/CE04OSPS/SF01B/SPKIRA102/>
  (OOI raw archive, one port-agent file per UTC day, anonymous HTTPS).
- License: OOI Data Use Policy 1102-00010 (section 4.1, a broad written grant
  to use, copy, redistribute and create derivative works, plus NSF/OOI
  attribution under 1102-00020). These are the same terms and the same archive
  as the four accepted `ooi_*` recipes. Policy PDF sha256 `52dc5db1…990d2`,
  unchanged on 2026-12-10.

## What is emitted

Each SATDI7 frame (60 bytes, or 61 bytes once the ASCII timer has grown to 11
characters) contains `'SATDI7'`, the 4-character serial, an ASCII timer, an
int16 sample delay, **7 × uint32 big-endian channel counts**, Vin/Va/temperature
housekeeping, a frame counter, a checksum byte and CRLF. Only the seven channel
counts are kept. They are byte-swapped to little-endian and nothing else:

- no subtraction of the ~2^31 dark offset (a0) and no calibration (a1, im);
- the low 6 bits, which are zero on every probed frame (left-justified ADC
  word), are kept as delivered.

Channel order: nominal wavelengths 412, 443, 490, 510, 555, 620, 683 nm (OOI
SPKIR-A). The exact per-unit wavelengths are in the calibration sheets, not in
the raw frame.

## Homogeneity: one instrument unit

The SPKIRA102 port carried five different OCR-507 units over the years
(serials from 1 KB probes of the first file of every month):

| serial | months on CE04OSPS |
|---|---|
| 0251 | 2015-08..11, 2017-08..09, 2019-06..11, 2023-10..2024-08, 2025-08 (swapped in between 08-01 and 08-07)..12 |
| 0267 | 2016-07..2017-07, 2020-08 |
| 0245 | 2018-07..2019-06 |
| 0293 | 2021-08..2022-08 |
| 0292 | 2022-09..2023-08, 2024-09..2025-08-01 |

Each unit has its own dark offsets (a0 differs by up to ~1.5M counts between
units), so only **serial 0251** is kept, and every frame's serial is checked.
The 2023-10..2024-08 deployment of 0251 is excluded: 80 pre-screened days
2023-10..2024-05 (`prescreen_excluded_2023_2024.tsv`; max 490 nm excursion
0.127M) and spot probes on 2024-06-15, 07-10 and 08-05 never rose more than
0.13M counts above dark at any wavelength. Either the profiler was not reaching
the lit layer or the sensor was blind for that deployment. The remaining four
deployments span 2015 to 2025 and every season except mid-winter (no 0251
deployment that saw daylight covers January to May).

## Day selection and screening

`discover.sh` documents the selection (run 2026-12-10, metadata and 4 KB range
probes only). It produced `sources.tsv` (pinned URL, size, ETag,
Last-Modified) and `prescreen.tsv` (every candidate tried and its verdict).

1. Candidate months: the 0251 deployments listed above that saw daylight, plus
   their transition months.
2. Each month has three slots: days 1-10 (target day 5), 11-20 (target 15) and
   21-end (target 25). Complete day files (`T0000`, last modified on their own
   date at or after 23:30, HEAD size ≥ 26,000,000 bytes) are tried in order of
   distance to the target day, at most 6 per slot.
3. Remote pre-screen: 25 range windows of 4 KB, every 30 min from 14:00 to
   02:00 UTC. To pass, every frame must have serial 0251, 490 nm must rise
   ≥ 1.2M counts above its 10th percentile, and each 412-555 nm channel must
   rise ≥ 120k. The first passing candidate fills the slot. Many days fail
   because the profiler did not reach the lit layer on those days; 2015
   commissioning months are mostly dark.

`download.sh` then applies the authoritative **full-day screen** to every
fetched file (and `build.sh` / `verify.sh` apply it again):

- ≥ 340,000 accepted frames; the first frame within 10 min after 00:00 UTC and
  the last within 10 min before 24:00 UTC, with a 5 s edge tolerance (the port
  agent rolls its day files on its own clock, so about a quarter of the files
  begin with one frame stamped 0-2 s before 00:00 UTC; such frames are kept,
  since the port-agent day file is the natural record);
- rejected frames ≤ 0.5 % of frames, and bytes skipped while re-synchronising
  ≤ 0.1 % of the file;
- every channel has ≥ 128 distinct values, mode share ≤ 5 %, and no identical
  run longer than 1,200 frames (stuck-channel test);
- daylight: 490 nm max − p10 ≥ 1,000,000 counts, and each 412-555 nm channel
  ≥ 100,000 (more than 3 × the ~30k dark-noise band).

The red channels (620 / 683 nm) are only required to be live. Red light is
absorbed in the top metres, so even in midsummer they rise only 0.03-0.5M above
dark. A screener suggestion to require ≥ 1e6 in *every* channel would reject
every day, so the rule above replaces it. A day that downloads correctly but
fails the full screen is recorded as `rejected: <reason>` in
`download_plan.tsv` and is not emitted.

Frame validity (each failure skips the frame whole and is counted per reason in
`ingest_stats.json`): port-agent sync, length 76 (10-char timer) or 77 (11-char
timer), port-agent XOR checksum, type 1, `SATDI7` header, serial `0251`, ASCII
timer of the matching width, instrument byte-sum checksum (sum of frame bytes
through the checksum byte ≡ 0 mod 256), and the CRLF terminator.

## Selected days

Selected by `discover.sh` (pre-screen excursions are max − p10 over the 25 sampled windows only, in millions of counts; the full-day figures and the per-day dark fraction are recorded in `ingest_stats.json` by the build):

| slot | UTC day | bytes | 412 | 443 | 490 | 510 | 555 | 620 | 683 |
|---|---|---|---|---|---|---|---|---|---|
| 201508a | 20150805 | 26077956 | 41.25 | 69.34 | 125.35 | 127.24 | 103.24 | 4.75 | 0.65 |
| 201509a | 20150903 | 26085438 | 0.53 | 2.20 | 8.90 | 6.51 | 2.37 | 0.03 | 0.03 |
| 201509c | 20150923 | 26074526 | 1.14 | 3.08 | 9.43 | 9.48 | 6.25 | 0.03 | 0.03 |
| 201510a | 20151001 | 26117628 | 2.20 | 4.76 | 13.41 | 11.48 | 5.35 | 0.03 | 0.04 |
| 201510b | 20151013 | 26150043 | 1.52 | 6.05 | 19.05 | 16.95 | 9.99 | 0.03 | 0.04 |
| 201511a | 20151107 | 26103935 | 0.33 | 0.83 | 1.91 | 1.58 | 0.69 | 0.03 | 0.03 |
| 201708a | 20170806 | 26157300 | 6.66 | 14.60 | 27.06 | 24.02 | 15.48 | 0.23 | 0.06 |
| 201708b | 20170815 | 26157300 | 1.63 | 4.61 | 15.44 | 15.00 | 9.24 | 0.08 | 0.04 |
| 201708c | 20170824 | 26157300 | 0.61 | 2.73 | 11.51 | 11.21 | 6.02 | 0.06 | 0.03 |
| 201709a | 20170905 | 26157300 | 1.30 | 2.38 | 5.53 | 5.67 | 4.34 | 0.07 | 0.03 |
| 201709b | 20170915 | 26157300 | 1.43 | 3.56 | 13.97 | 13.96 | 7.74 | 0.05 | 0.04 |
| 201906b | 20190618 | 26157376 | 0.31 | 1.52 | 6.43 | 5.04 | 3.04 | 0.03 | 0.03 |
| 201906c | 20190625 | 26157300 | 4.28 | 12.90 | 36.91 | 36.53 | 24.31 | 0.11 | 0.10 |
| 201907a | 20190705 | 26157300 | 13.41 | 31.19 | 64.27 | 59.06 | 36.78 | 0.25 | 0.15 |
| 201907b | 20190715 | 26157300 | 19.50 | 45.53 | 82.04 | 71.01 | 40.68 | 0.29 | 0.13 |
| 201907c | 20190724 | 26157300 | 57.40 | 111.58 | 173.04 | 145.80 | 81.92 | 0.61 | 0.19 |
| 201908a | 20190805 | 26157300 | 1.11 | 3.67 | 12.79 | 15.12 | 12.73 | 0.13 | 0.05 |
| 201908b | 20190815 | 26157376 | 2.23 | 8.06 | 26.31 | 27.48 | 24.12 | 0.18 | 0.11 |
| 201908c | 20190825 | 26157300 | 1.18 | 4.16 | 15.73 | 18.54 | 22.44 | 0.20 | 0.07 |
| 201910a | 20191005 | 26157300 | 42.49 | 65.75 | 69.70 | 73.50 | 38.96 | 0.20 | 0.14 |
| 201910b | 20191015 | 26157376 | 11.04 | 17.29 | 17.94 | 19.65 | 10.49 | 0.09 | 0.07 |
| 201910c | 20191025 | 26157300 | 10.16 | 18.65 | 25.73 | 34.39 | 22.06 | 0.14 | 0.12 |
| 201911a | 20191105 | 26157300 | 1.62 | 5.27 | 9.18 | 12.51 | 8.36 | 0.09 | 0.05 |
| 201911b | 20191112 | 26157300 | 1.59 | 4.97 | 8.38 | 12.42 | 8.63 | 0.08 | 0.04 |
| 202508a | 20250807 | 26157300 | 3.28 | 9.34 | 28.56 | 32.49 | 25.96 | 0.22 | 0.10 |
| 202508b | 20250815 | 26117932 | 1.50 | 3.55 | 9.65 | 9.96 | 7.24 | 0.07 | 0.04 |
| 202508c | 20250825 | 26157300 | 1.21 | 4.04 | 13.22 | 14.94 | 11.65 | 0.11 | 0.07 |
| 202509a | 20250905 | 26157300 | 1.14 | 3.66 | 11.66 | 12.84 | 8.30 | 0.09 | 0.04 |
| 202509b | 20250915 | 26157300 | 2.00 | 5.41 | 18.59 | 22.88 | 19.64 | 0.11 | 0.09 |
| 202509c | 20250925 | 26157300 | 22.08 | 33.56 | 51.54 | 55.27 | 47.44 | 6.67 | 1.52 |
| 202510a | 20251005 | 26157300 | 4.24 | 10.82 | 28.73 | 30.01 | 20.17 | 0.14 | 0.09 |
| 202510b | 20251018 | 26157300 | 1.14 | 3.28 | 10.65 | 10.30 | 4.91 | 0.03 | 0.02 |
| 202510c | 20251025 | 26157300 | 0.93 | 3.40 | 11.18 | 10.02 | 4.28 | 0.03 | 0.03 |
| 202511a | 20251107 | 26157300 | 2.40 | 7.05 | 18.30 | 16.09 | 7.51 | 0.04 | 0.05 |
| 202511b | 20251115 | 26157224 | 1.12 | 3.11 | 7.80 | 7.62 | 4.14 | 0.03 | 0.04 |
| 202511c | 20251125 | 26157300 | 0.40 | 0.91 | 2.06 | 2.09 | 1.16 | 0.03 | 0.03 |
| 202512a | 20251205 | 26157224 | 1.06 | 2.35 | 4.44 | 4.03 | 1.99 | 0.03 | 0.03 |
| 202512b | 20251215 | 26157300 | 2.22 | 5.36 | 9.75 | 9.08 | 4.66 | 0.04 | 0.04 |
| 202512c | 20251224 | 26157300 | 1.53 | 3.56 | 7.39 | 7.75 | 4.01 | 0.03 | 0.04 |

39 days, 1,019,761,134 bytes to download; realized primary output 375,693,248 bytes (39 samples, 93,923,312 uint32 values). Empty slots: 2015-08b, 2015-08c, 2015-09b, 2015-10c, 2015-11b and 2019-09c had no sunlit candidate among their first 6 complete days (2019-09 has only 3 complete days); 2017-07a-c and 2019-06a carried other serials (0267, 0245); 2015-11c and 2019-09a/b and 2019-11c have no complete day files.

## Realized full-day statistics (build 2026-12-10)

From `filtered/<id>/ingest_stats.json`: accepted frames, the dark fraction
(share of frames with 490 nm within 100k counts of its p10), the 490 nm raw
count range, the per-channel excursion (max − p10, millions of counts) and the
smallest per-channel distinct-value count. Every day had 0 rejected frames.
The dark fraction ranges from 0.671 to 0.983. All counts lie in
2,146,947,456..2,866,144,128, and the low 6 bits are zero on every emitted value.

| UTC day | frames | dark frac | 490 nm min..max | exc 412 | 443 | 490 | 510 | 555 | 620 | 683 | min distinct |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 20150805 | 343131 | 0.838 | 2147321088..2582817600 | 245.60 | 351.69 | 435.48 | 434.48 | 420.56 | 110.94 | 43.69 | 5648 |
| 20150903 | 343176 | 0.937 | 2147327424..2264539712 | 41.37 | 77.14 | 117.20 | 84.74 | 35.46 | 0.09 | 0.15 | 1207 |
| 20150923 | 342979 | 0.957 | 2147328704..2162410752 | 2.50 | 5.86 | 15.07 | 15.08 | 10.18 | 0.05 | 0.06 | 913 |
| 20151001 | 343653 | 0.924 | 2147327104..2194903744 | 12.33 | 25.02 | 47.56 | 40.85 | 22.19 | 0.07 | 0.14 | 1102 |
| 20151013 | 344053 | 0.965 | 2147325632..2169321216 | 2.04 | 7.45 | 21.98 | 19.84 | 12.19 | 0.05 | 0.04 | 766 |
| 20151107 | 343366 | 0.983 | 2147329024..2149257856 | 0.34 | 0.83 | 1.91 | 1.59 | 0.69 | 0.04 | 0.03 | 705 |
| 20170806 | 344175 | 0.884 | 2147368320..2196795008 | 11.65 | 25.37 | 49.41 | 47.00 | 35.25 | 0.78 | 0.17 | 2420 |
| 20170815 | 344175 | 0.767 | 2147364416..2209292480 | 11.79 | 25.91 | 61.91 | 68.12 | 59.80 | 1.75 | 0.27 | 2683 |
| 20170824 | 344175 | 0.796 | 2147365952..2200386624 | 7.70 | 19.23 | 53.00 | 57.85 | 47.72 | 1.12 | 0.21 | 2450 |
| 20170905 | 344175 | 0.840 | 2147365376..2164285568 | 2.50 | 4.78 | 16.90 | 21.80 | 27.90 | 0.81 | 0.14 | 1424 |
| 20170915 | 344175 | 0.794 | 2147361664..2236373056 | 21.31 | 42.37 | 89.00 | 92.54 | 72.99 | 1.82 | 0.30 | 3060 |
| 20190618 | 344176 | 0.911 | 2147385408..2167437440 | 1.69 | 6.39 | 20.04 | 16.17 | 8.87 | 0.03 | 0.04 | 679 |
| 20190625 | 344175 | 0.692 | 2147391616..2427163136 | 140.10 | 204.24 | 279.75 | 275.96 | 228.56 | 49.73 | 16.14 | 7383 |
| 20190705 | 344175 | 0.719 | 2147391104..2368828416 | 133.68 | 174.70 | 221.42 | 219.40 | 183.40 | 49.32 | 19.03 | 8839 |
| 20190715 | 344175 | 0.686 | 2147383936..2841867392 | 389.32 | 535.24 | 694.47 | 678.65 | 522.90 | 91.32 | 27.60 | 9463 |
| 20190724 | 344175 | 0.671 | 2147383296..2866144128 | 459.58 | 584.13 | 718.74 | 718.61 | 607.44 | 195.10 | 69.27 | 11236 |
| 20190805 | 344175 | 0.783 | 2147380672..2318427840 | 81.79 | 119.50 | 171.03 | 174.68 | 152.83 | 40.89 | 15.11 | 7845 |
| 20190815 | 344176 | 0.776 | 2147390976..2593378688 | 198.27 | 310.22 | 445.97 | 427.64 | 422.25 | 104.48 | 34.08 | 8660 |
| 20190825 | 344175 | 0.766 | 2147395712..2354455744 | 103.40 | 150.03 | 207.04 | 220.35 | 264.66 | 102.06 | 45.47 | 7772 |
| 20191005 | 344175 | 0.729 | 2147391296..2443433216 | 259.45 | 334.31 | 296.02 | 392.15 | 328.76 | 65.41 | 21.60 | 7171 |
| 20191015 | 344176 | 0.914 | 2147398272..2193238656 | 44.39 | 55.46 | 45.83 | 57.84 | 44.85 | 9.22 | 3.05 | 3113 |
| 20191025 | 344175 | 0.926 | 2147386112..2240773952 | 79.46 | 105.90 | 93.37 | 127.54 | 108.62 | 23.66 | 7.84 | 4120 |
| 20191105 | 344175 | 0.931 | 2147392448..2200681472 | 39.76 | 59.65 | 53.27 | 75.26 | 63.57 | 15.48 | 5.34 | 3172 |
| 20191112 | 344175 | 0.930 | 2147389312..2175035904 | 20.01 | 30.39 | 27.63 | 41.76 | 36.28 | 7.77 | 2.26 | 2633 |
| 20250807 | 344175 | 0.813 | 2147449984..2475113984 | 143.37 | 214.68 | 327.65 | 349.20 | 325.61 | 101.68 | 40.77 | 8152 |
| 20250815 | 343657 | 0.821 | 2147446656..2225463360 | 37.23 | 53.49 | 78.00 | 79.70 | 69.90 | 18.85 | 6.29 | 6361 |
| 20250825 | 344175 | 0.765 | 2147451264..2245807616 | 45.54 | 66.47 | 98.34 | 103.61 | 90.31 | 21.33 | 6.88 | 6233 |
| 20250905 | 344175 | 0.809 | 2147454912..2371819968 | 87.23 | 135.84 | 224.35 | 253.81 | 238.97 | 74.63 | 25.68 | 6242 |
| 20250915 | 344175 | 0.800 | 2147452864..2402975680 | 128.74 | 179.75 | 255.51 | 276.12 | 249.23 | 65.12 | 23.00 | 8081 |
| 20250925 | 344175 | 0.709 | 2147455744..2342846016 | 88.92 | 132.80 | 195.37 | 211.43 | 188.30 | 36.62 | 9.89 | 16958 |
| 20251005 | 344175 | 0.795 | 2147455424..2444019840 | 147.86 | 211.48 | 296.55 | 308.05 | 263.12 | 52.89 | 16.72 | 6839 |
| 20251018 | 344175 | 0.819 | 2147457024..2200760512 | 18.59 | 26.15 | 53.28 | 61.72 | 49.91 | 1.55 | 0.30 | 2289 |
| 20251025 | 344175 | 0.859 | 2147457984..2196895360 | 14.18 | 25.40 | 49.42 | 49.38 | 32.00 | 0.54 | 0.15 | 1797 |
| 20251107 | 344175 | 0.861 | 2147455232..2261049984 | 46.57 | 75.75 | 113.58 | 108.52 | 80.43 | 5.15 | 0.84 | 2629 |
| 20251115 | 344174 | 0.859 | 2147455680..2207235968 | 26.46 | 41.03 | 59.76 | 61.23 | 47.38 | 3.85 | 0.74 | 3327 |
| 20251125 | 344175 | 0.865 | 2147461632..2165429568 | 9.25 | 13.09 | 17.95 | 18.92 | 14.81 | 1.32 | 0.25 | 2036 |
| 20251205 | 344174 | 0.884 | 2147456768..2165546688 | 10.10 | 14.41 | 18.07 | 17.66 | 12.97 | 1.03 | 0.21 | 1773 |
| 20251215 | 344175 | 0.879 | 2147465984..2193929408 | 24.33 | 37.68 | 46.45 | 47.06 | 35.07 | 3.20 | 0.64 | 2440 |
| 20251224 | 344175 | 0.878 | 2147459968..2219948544 | 32.88 | 55.21 | 72.47 | 78.61 | 56.67 | 3.03 | 0.47 | 2867 |

Dataset-wide byte lanes (little-endian lane 0 = LSB, from `byte_lanes`):
lane 0 takes only 0x00/0x40/0x80/0xC0, 25 % each (2 bits of entropy; the low 6
bits are always zero). Lane 1 takes all 256 values (7.99 bits). Lane 2 takes all
256 values (3.72 bits, concentrated near 0x00/0xFF, i.e. around the dark offset).
Lane 3 (MSB) is 0x7F 70.6 %, 0x80 28.3 %, with 44 distinct values in total from
daylight excursions up to 0xAA (0.97 bits).

## Scripts

- `discover.sh`: selection documentation (listings, HEAD, 4 KB windows).
- `download.sh`: ETag check, resumable curl, full-day screen, SHA-256 into
  `download_plan.tsv`.
- `build.sh`: `scripts/spkir.py selftest`, then `build`. It writes
  `samples/<id>/spkir_ocr507_channel_counts_u32/<YYYYMMDD>.bin`, the index, and
  `filtered/<id>/ingest_stats.json`. The stats file holds per-day frame and
  reject counts, per-channel min/p10/median/p99/max, excursion, distinct
  values, mode share, longest run, the dark fraction (share of frames with
  490 nm within 100k of its p10), and dataset-wide per-byte-lane histograms
  and entropies.
- `verify.sh`: `scripts/verify_spkir.py`, an independent re-derivation. It
  pattern-scans the file for port-agent headers instead of walking frames
  sequentially, compares the result byte for byte with each sample, and checks
  the index, the manifest totals, the day screen and degeneracy.

## Known caveats

- Partially hollow width: counts are 2^31 ± a few ×10^6, so the top byte is
  0x7F or 0x80 (almost always constant per channel and unit), and the low 6
  bits are always zero. In dark periods only about 10 bits vary. Daylight
  excursions reach 10^7-10^8 counts (2^23-2^27). This is the native 4-byte
  sensor word, like 24-bit-in-int32 seismic data.
- Dark-dominated: even selected days are mostly dark, because the profiler
  spends most of the day below the lit layer and the night is dark. The
  per-day dark fraction is in `ingest_stats.json`.
- Seasonal coverage is limited to June-December by which 0251 deployments saw
  daylight.
