# Voyager 1 PWS spectrum-analyzer 4-s DN uint8 development

## Outcome

Accepted `nasa_pds_voyager1_pws_spectrum_analyzer_dn_u8` from the NASA PDS PPI Node data set
`VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0`.

The accepted `nasa_pds_voyager1_pws_wideband_waveform_u8` recipe covers a different part of the
same Plasma Wave Subsystem. That recipe keeps 4-bit AGC waveform codes from the wideband receiver
(VGPW_1001). This recipe keeps the 8-bit log-compressor output of the 16-channel spectrum analyzer:
a low-resolution dynamic spectrum of wave electric-field intensity, one 16-channel sweep every 4 s.
It is the first plasma-wave spectral-intensity family at 8 bits. The local corpus already has
plasma-wave PSD at 32 bits (`spdf_rbspa_emfisis_wfr_bfield_psd_f32`) and 8-bit log radio dynamic
spectra (`noaa_rstn_sagamore_hill_srs_spectra_u8`), so the novelty is labelled
`new_content_same_modality`.

## Source and rights

- Source: `https://pds-ppi.igpp.ucla.edu/data/VG1-J_S_SS-PWS-2-RDR-SAFULL-V1.0/DATA/FULL1/`
  (DATA_SET_RELEASE_DATE 2021-03-12; CHECKSUMS.TXT 2021-03-15)
- Pinned day files: 927 `T<yymmdd>.DAT` + `.LBL`. Each file is pinned by exact size
  (48 x FILE_RECORDS) and by the upstream MD5 from CHECKSUMS.TXT, which is itself pinned at
  2,405,005 bytes with MD5 `ca82e55db2a2911462e172e6284e5742`.
- Downloaded: 492,748,992 DAT bytes, 952,019 label bytes and 2,468,877 evidence bytes (CHECKSUMS,
  AAREADME, ERRATA, DS catalog, VGRPWSEL.FMT).
- License: NASA SMD Open Scientific Data Policy (`LicenseRef-NASA-SMD-Open-Data`).
- The volume AAREADME.TXT contains only a liability disclaimer and no use restriction.
- The Kluwer copyright notice covers only the `/DOCUMENT` Space Science Reviews articles, which
  are not fetched.
- The rights basis is the same as for the accepted Voyager PWS wideband and Cassini RPWS WBR
  recipes.

## Shape and conversion

Each natural record is one archived day file. The file is a fixed 48-byte-record PDS3 binary table
(VGRPWSEL.FMT):

- seven LSB u16 time/FDS fields
- TELEMETRY_MODE (u8, byte 15)
- SPACECRAFT (u8, byte 16)
- CHANNEL[16] (LSB int16, bytes 17-48)

Record rules:

- **Kept:** records whose TELEMETRY_MODE is one of the DS catalog's 4.0-s non-summed modes. These
  are 0x01 CR-2, 0x07 CR-1, 0x0A GS-3, and the seven "SAME AS GS-3" aliases 0x08, 0x0C, 0x0E,
  0x16, 0x17, 0x19 and 0x1A.
- **Dropped modes:**
  - CR-3..CR-6 (0x02-0x05; 9.6-96 s spectra)
  - CR-5A/UV-5A (0x18/0x1D; on-board 10-bit sums divided by 4 on the ground)
- **Dropped records:** records whose 16 channels are all zero (none occurred).
- **Negative values:** the archive marks interference-contaminated points by negating them.
  They are emitted as abs(value), which the catalog itself names as the recovery of the original
  DN. The flag is lost, but per-day flagged counts stay in the index.
- **Zeros inside a populated sweep:** these are documented zero-filled missing channels. They are
  kept verbatim so the `[records, 16]` layout holds.
- **Range check:** any |DN| > 255 in a kept record is fatal.

The 16 channel values of each kept record are written in record order as raw uint8, record-major
`[records, 16]`. A day is emitted only if it has at least 1,000 kept records, at least 16 distinct
values, and no value above 50 % of the sample.

## Accepted output

- Day files pinned and downloaded: 927. Days emitted: 659. Days skipped for fewer than 1,000 4-s
  records: 268.
- Source records walked: 10,265,604. Records dropped for being in other modes: 612,222. Records
  kept (spectra): 9,639,280.
- Kept modes:

  | Mode | Records |
  |---|---|
  | 0x0A | 5,863,378 |
  | 0x07 | 1,914,677 |
  | 0x01 | 1,843,411 |
  | 0x17 | 17,814 |

- Primary samples: 659. Primary values and bytes: 154,228,480.
- Sample size: minimum 16,128, median 268,032, maximum 345,152 values.
- By mission phase:

  | Phase | Days |
  |---|---|
  | Earth-Jupiter cruise | 278 |
  | Jupiter encounter | 97 |
  | Jupiter-Saturn cruise | 170 |
  | Saturn encounter | 114 |

- By year: 1977 has 62 days, 1978 has 211, 1979 has 158, 1980 has 228.
- Interference-flagged values emitted as abs: 300,497 (0.19 %, on 32 days).
- In-record zeros kept: 574,125 (0.37 %).
- All 256 DN values occur. Per-day top-value share ranges from 0.020 to 0.316.
- zlsim: OK. Nearest family is `mast_iue_swp_raw_image_u8` at distance 0.0754, loss 0.36.
  `noaa_rstn_sagamore_hill_srs_spectra_u8` is at 0.0994, loss 0.278.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself; it reported ok. It independently re-derives every sample with an
  array-slicing decoder, byte-compares each one, and re-checks MD5s, index fields, phase coverage
  and manifest totals.
- **Independent decode:** my own struct decoder in `/tmp` reproduced 6 random samples byte for
  byte, covering single-mode CR-1, CR-2 and GS-3 days and mixed CR-3/GS-3 and CR-1/GS-3 days.
- **Byte statistics:**
  - Per-channel baselines sit at DN 6-55 in quiet cruise.
  - Encounter medians reach 40-100.
  - Overall p50 = 22, p99 = 92, p99.9 = 131.
  - The honest native 8-bit DN is not widened.
- **Zero-heavy day:** VG1T790826 (25 % zeros) has zeros in channel pairs (k, k+8), matching the
  catalog's sampling order and zero-fill rule. It is a natural partial-scan day, not fill.
- **Time anomalies:** the two days with time-field anomalies (T780630, T780701) contain no 4-s
  records and contribute nothing.
- **Mode table and conversion rules:** the DS catalog mode table, the 10-bit CR-5A/UV-5A note, the
  negative-flag recovery sentence and the zero-fill sentence all appear in the pinned catalog.
- **Rights:** AAREADME has only a disclaimer. The NASA SMD policy page is live and states that SMD
  research information is made publicly available. There are no credentials in any script.
- **Novelty:** `novelty.py --url/--terms/--type/--vocabulary` found no same-path recipe. It found
  only a different Voyager PWS product (wideband waveform), and the measurement type exists only
  at 32 bits.
- **Download efficiency:** 95 % of the DAT bytes are in emitted days. Output is 31 % of the
  downloaded DAT bytes, against a structural maximum of 33 %.
