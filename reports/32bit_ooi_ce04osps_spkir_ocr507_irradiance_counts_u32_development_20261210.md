# OOI CE04OSPS SPKIR OCR-507 raw irradiance counts uint32 development

## Outcome

Accepted `ooi_ce04osps_spkir_ocr507_irradiance_counts_u32`. It holds the native 32-bit raw detector counts of the 7 spectral channels of the Satlantic (Sea-Bird) OCR-507 ICSW downwelling irradiance radiometer SPKIRA102. The radiometer rides the OOI Cabled Endurance Array Oregon Offshore shallow profiler (CE04OSPS-SF01B), which climbs from 200 m to about 5 m nine times a day.

This family differs from the accepted OOI recipes on the same archive:
- `ooi_ce04osps_optaa_acs_spectral_counts_u16`: same profiler, active-source absorption/attenuation spectrometer, 16-bit counts;
- `ooi_profiler_phsen_sami_ph_light_counts_u16`: 12-bit pH photodiode counts;
- `ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8`;
- `ooi_rca_axial_botpt_nano_bottom_pressure_f64`.

The new quantity is passive ambient downwelling multispectral irradiance, recorded as the instrument's native 32-bit offset-binary ADC word. Novelty kind: `new_quantity`. Measured breadth: OK (nearest family at 0.1125).

## Source and rights

- Source: OOI raw data archive, `https://rawdata.oceanobservatories.org/files/CE04OSPS/SF01B/SPKIRA102/`, one port-agent file per UTC day, anonymous HTTPS.
- Pinning: 39 files, 1,019,761,134 bytes. Each file is pinned by size and nginx ETag in `sources.tsv`. `download.sh` self-hashes every accepted file with SHA-256 into `download_plan.tsv`, and build and verify re-check those hashes.
- License: OOI Data Use Policy 1102-00010 v2-00, plus the attribution requirement of User Terms 1102-00020. Policy PDF sha256 `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`, 155,027 bytes.
  - Section 4.1: "The User is granted the right to use OOI data ... to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy."
  - Section 2 defines OOI data as data produced by instruments connected to the OOI system, which includes raw data.
  - It is a broad written grant, not an SPDX license. It is the same basis as the 4 accepted `ooi_*` recipes.

## Shape and conversion

- Frame validation: each port-agent frame must pass sync, length 76 or 77, the XOR checksum and type 1. The SATDI7 payload must then pass the `SATDI7` header, serial `0251`, an ASCII timer of matching width, a zero byte-sum checksum and the CRLF terminator.
- Emitted values: the 7 big-endian uint32 channel counts at payload offset P-38, byte-swapped to little-endian. There is no subtraction of the ~2^31 dark offset and no calibration. The low 6 bits are always zero; they are kept as delivered.
- Excluded: headers, serial, timer, sample delay, Vin/Va/temperature housekeeping, frame counter and checksum.
- Sample shape: one sample per complete UTC day file, channel-planar `[7, N]` with N about 344,175 frames at about 4 Hz. The channels are 412, 443, 490, 510, 555, 620 and 683 nm.

Homogeneity:
- One instrument unit. Serial 0251 is checked on every frame; four other OCR-507 units occupied the port over the years, with dark offsets up to about 1.5M counts apart.
- The 2023-10..2024-08 deployment of 0251 is excluded because it never rose above dark (80 pre-screened days are recorded).

Day selection:
- One candidate per ~10-day slot, chosen by a 4 KB-window remote pre-screen (`discover.sh`, `prescreen.tsv`: 127 tries, 39 passes).
- The authoritative full-day screen runs in `download.sh` and again in build and verify:
  - at least 340,000 frames, spanning the UTC day;
  - at most 0.5 % rejected frames;
  - no stuck or degenerate channel;
  - 490 nm max − p10 of at least 1,000,000 counts, and each 412–555 nm channel at least 100,000;
  - the red channels only need to be live.

Skipped frames: on four 2015 days the port agent occasionally packed about 32 SATDI7 frames into one oversized record (length 139–1,040). The recipe skips those records whole and counts them as `reject_pa_length` in `ingest_stats.json`:

| day | records skipped | frames skipped |
|---|---|---|
| 20150903 | 6 | 64 |
| 20150923 | 11 | 128 |
| 20151013 | 2 | 32 |
| 20151107 | 10 | 128 |

That is 352 frames in total, at most 0.04 % of a day, leaving gaps of a few seconds.

**README correction:** the README's sentence "Every day had 0 rejected frames" is inaccurate for these four days. Its "Daylight excursions reach 10^7-10^8 counts" understates the realized maximum of 7.19e8 counts on 20190724.

## Accepted output

- Days: 39, by year:

  | year | days | months |
  |---|---|---|
  | 2015 | 6 | Aug–Nov |
  | 2017 | 5 | Aug–Sep |
  | 2019 | 13 | Jun–Nov |
  | 2025 | 15 | Aug–Dec |

- Primary series: `spkir_ocr507_channel_counts_u32` (uint32 LE)
- Primary samples: 39
- Primary values: 93,923,312
- Primary bytes: 375,693,248
- Sample size: 2,400,853 to 2,409,232 values; median 2,409,225
- Value range: 2,146,947,456 to 2,866,144,128; low 6 bits zero on every value
- Dark fraction per day (490 nm within 100k counts of p10): 0.671 to 0.983
- 490 nm excursion per day: 1.91M (20151107) to 718.7M (20190724)
- Smallest per-channel distinct-value count on any day: 679 (20190618)
- Byte lanes (LE):

  | lane | values | entropy |
  |---|---|---|
  | lane0 | 0x00/0x40/0x80/0xC0 | 2.0 bits |
  | lane1 | all 256 | 7.99 bits |
  | lane2 | all 256 | 3.72 bits |
  | lane3 | 0x7F 70.6 %, 0x80 28.3 %, 44 distinct up to 0xAA | 0.97 bits |

Known caveats:
- The width is partly hollow. It is the native left-justified offset-binary word: the low 6 bits are zero and the MSB is mostly 0x7F or 0x80. Lane 2 and daylight excursions still use the upper bytes, and the word is not widened.
- The data is dark-dominated: the profiler spends most of the day below the lit layer, and nights are dark. The dark segments carry genuine electronic noise, about 8–9 bits per step.
- Seasonal coverage is June–December only.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash verify.sh` run by the judge: exit 0 in 86 s, `verify_ok samples=39 bytes=375693248 values=93923312`. This is an independent regex-scan re-derivation, byte for byte, against sha256-checked downloads. `build.sh` uses only local files, with no network code in the build or verify paths.
- Independent decode: a naive `SATDI70251` scanner written by the judge, without port-agent logic, reproduced 20150805, 20170815, 20190724 and 20251224 byte for byte. The extra frames it found on 2015 days were traced to the oversized multi-frame records listed above.
- Value inspection on 5 days (20150805, 20151107, 20170815, 20190724, 20251224):
  - per-channel dark offsets within about +/-0.5M of 2^31;
  - order-0 entropy of the deltas, in 64-count steps, about 8–9.3 bits;
  - hourly 490 nm maxima showing profiler daylight profiles between 14:00 and 01:00 UTC;
  - low 6 bits zero on every value;
  - all 39 sample sha256 values and 39 source sha256 values distinct.
- Rights: policy PDF re-downloaded; its sha256 matches the manifest. Text extracted from the PDF streams confirmed the section 4.1 grant and the section 2 definition of OOI data.
- Novelty: `novelty.py --url`, `--terms spkir ocr-507 ocr507 satlantic irradiance radiometer`, `--vocabulary` and `--type/--instrument/--archive` found no SPKIR, OCR-507 or in-water radiometer-count family locally, in the registry, in the ledger or downstream; only other OOI instruments share the archive. zlsim measured breadth OK, nearest 0.1125.
- Registry and ledger: no earlier SPKIR attempt. `download_plan.tsv` has 39 of 39 accepted, and every pre-screen pass is serial 0251.
