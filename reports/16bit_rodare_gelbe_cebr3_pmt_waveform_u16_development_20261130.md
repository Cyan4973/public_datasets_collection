# RODARE gELBE CeBr3 + PMT raw digitizer waveform uint16 development

## Outcome

Accepted `rodare_gelbe_cebr3_pmt_waveform_u16`. The samples are continuous raw digitizer waveforms of a 1-inch CeBr3 scintillator on a Hamamatsu R13408-100 PMT. They were recorded at 2.5 GS/s and 14-bit resolution (Struck SFMC01 + SIS1160, AD9689) under the 13 MHz pulsed bremsstrahlung beam of ELBE (gELBE beam time 23203137-ST, HZDR, October 2023).

The nearest local material is `zenodo_lecroy_oscilloscope_i16`: 21 short signed-int16 LeCroy captures of RF antennas and PMTs in hypervelocity impacts. This family is different on four counts:
- it comes from a new archive (RODARE) and a new detector line;
- the stream is continuous rather than triggered;
- it is phase-locked to the accelerator RF, so a prompt-gamma structure repeats every 192.3 samples;
- the scintillation pulse train is unsigned and spans count rates from sparse to pile-up.

Novelty is labelled `new_source`, because digitized detector voltage traces already exist locally. The measured zlsim verdict is OK; the nearest family is `usgs_grandbay_klein3900_sidescan_xtf_u16` at distance 0.0812.

## Source and rights

- **Source:** RODARE record 2807, DOI 10.14278/rodare.2807, version 1.0 (published 2024-04-16). The record holds 444 files totalling 7.22 TB: one gzip GNU tar per measurement plus `Data_table.xlsx`.
- **License:** CC BY 4.0. The record API declares `metadata.license.id = CC-BY-4.0` and `access_right = open`; I confirmed both live on 2026-11-30. The record-level license covers every file in the record.
- **Pins:**
  - `Data_table.xlsx` by SHA-256 `c2fe7229…6f90` and md5 `71e58afa…5ecb`.
  - The full size and md5 of each run tar.gz, checked against the live record on every download and build.
  - The SHA-256 of each prefix's leading 1 MiB, committed in `runs.tsv`.
- **Access:** anonymous HTTPS. The server sends `accept-ranges: none` and ignores Range, so each run is fetched as a bounded stream, `curl | head -c 6291456`. There are at most 3 bounded attempts per run, and the script never does a full-file fetch.

## Shape and conversion

- **Natural record:** one measurement run. Its `chA.bin` is a 16 GiB headerless stream of little-endian uint16 words, far over the 1 GB cap.
- **Sample:** the leading contiguous block of each run: 1600 RF frames × 2500 samples = 4,000,000 values, or 1.6 ms. Frames start after the 32-word DAQ preamble:
  - words 0–15 are the markers BEEF/DEAD ×4 and AFFE ×8;
  - words 16–27 are zero;
  - words 28–31 are a variable header.
- **Value:** `word & 0x3FFF`, the documented 14-bit ADC field (0..16383 over 1.7 Vpp), at its native 16-bit container width.
  - Bit 14, the negated paddle beam-monitor logic level, is dropped. Its per-run low fraction is kept only in `ingest_stats.json`.
  - Bit 15 is required to be clear in every emitted word.
- **Decode:** build.sh inflates the truncated gzip stream (zlib wbits 31) and walks the tar headers. It checks each header checksum and the ustar magic, the member names and order, and the `chA.bin` size of 17,179,869,184 in GNU base-256 encoding. verify.sh re-derives each sample independently with stdlib `tarfile` in `r|gz` mode.
- **Selection:** a fixed rule over `Data_table.xlsx`, re-derived and asserted equal to `runs.tsv` on every download and build:
  - PMT 3, divider base 6, shaping board CB 4, HV 900 V, RF 13 MHz;
  - Active=1, Completed=2, a 16 GiB `chA.bin`;
  - recorded on 2023-10-20 before 15:00;
  - PaddleCount ≥ 2000.

  From 15:15 on, the operator note says the acquisition order changed to "first run DAQ => init beam", so the leading blocks of later runs are beam-off.

  The selection is 15 runs with no calibration source (11:39–12:10) and 14 runs with Na-22 + Cs-137 sources in place (13:52–14:28). Within each sub-scan the gun gate voltage steps from 14.5/15.0 to 16.3, so beam current and count rate rise from run to run.
- **Native clipped readings:** ADC underflow (code 0) and saturation (code 16383) are preserved.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 29 |
| Values per sample | 4,000,000 (8,000,000 bytes) |
| Primary values | 116,000,000 |
| Primary bytes | 232,000,000 |
| Downloaded prefix bytes | 182,452,224 (29 × 6 MiB), plus record JSON and the 56,290-byte xlsx |
| Sample medians | codes 91–152, decreasing with beam current |
| p99 per sample | 239–3,589 |
| Max code | 11,475–16,383; 16,383 reached in 10 samples |
| Distinct codes per sample | 4,383–10,898 |
| Largest mode fraction | 0.0734 (code 0, run 12:10:31) |
| Code-0 share | 0.0000–0.0734 |
| Pulses > median + 300 per sample | 91–1,887 (about 57 kcps to 1.18 Mcps) |
| Order-0 entropy | 7.22–8.23 bits |
| Delta entropy | 5.64–5.87 bits |
| Aggregate sample SHA-256 (index order) | `54fbba0708ea7e11c9adda267cb393d0a21d24cd3d7c246fb19b5cb81d6bde11` |

The manifest and README give approximate figures: medians "about 85-150", underflow "~9%", and largest mode fraction "about 0.09". The measured values above (91–152, 7.34%, 0.0734) are the accurate ones.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself. VERIFY OK: 29 samples byte-identical to the independent tarfile re-derivation, with index sha256 and min/max consistent. build.sh and verify.sh perform no network I/O.
- **Value distributions:** inspected in all 29 samples with stdlib `array`.
  - No value exceeds 14 bits.
  - The medians track the xlsx Baseline column.
- **Preamble boundary:** words 28–31 form a header: a counter, a zero, and two words that are often ≥ 0x8000. Skipping 32 words is correct.
- **No embedded headers:**
  - Mean |Δ| at multiples of 1024, 4096, 8192, 65536 and 2500 matches the overall mean.
  - Bit 15 is clear in all 116M words.
  - In the low-rate runs, zero runs are smooth negative excursions that clip at 0 and recover, i.e. genuine underflow.
- **Beam-on status:** folding on the RF period shows a prompt-gamma peak with a decaying tail in all four quarters of all 29 samples. Its height rises monotonically with PaddleCount, from 8–15 codes at 2000 to 266–304 codes at 45000. This is direct evidence in the bytes that the metadata selection rule keeps only beam-on material.
- **Rights:** the license, access and DOI were confirmed live from the record API. The scripts contain no credentials, and no personal data is emitted.
- **Novelty:** `novelty.py` URL, term, type, instrument and archive checks match nothing beyond this staging recipe. The nearest vocabulary types are oscilloscope_trace, particle_detector_pulse_height and partial-discharge waveform.
- **Homogeneity:** I re-derived the xlsx rule. Of the 53 PMT3/B6/CB4/HV900 rows, it excludes the rescued file, runs with unknown or low paddle counts, dark-current runs, and the post-15:15 runs that start beam-off. Other HV and CB configurations are excluded.
- **Caveats recorded:**
  - Each sample covers 1.6 ms of a run of about 3.4 s.
  - The full-prefix SHA-256 pins are trust-on-first-use in `.data`. File identity is still pinned by the record md5 and size plus the committed 1 MiB SHA-256.
  - 29 samples is below the card's goal of 50–100, but it exhausts the homogeneous beam-on-at-start runs available without Range support.
