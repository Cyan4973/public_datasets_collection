# Voyager 1 PWS spectrum-analyzer data numbers, 4-s non-summed modes (uint8)

Raw 8-bit data numbers (DN) from the Voyager 1 Plasma Wave Subsystem (PWS)
16-channel spectrum analyzer: two logarithmic compressors whose output is
"roughly proportional to the log of the signal strength", 16 channels from
10 Hz to 56.2 kHz (four per decade), one spectrum every 4 s. Source: NASA PDS
PPI Node data set `VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0`
(<https://pds-ppi.igpp.ucla.edu/data/VG1-J_S_SS-PWS-2-RDR-SAFULL-V1.0/>).

One sample = one archived day file `T<yymmdd>.DAT`, restricted to the
records in the 4-s non-summed telemetry modes, emitted record-major as
`uint8[records, 16]` (channel 1..16 within each record).

## Scope

- Every day file of the Voyager 1 planetary mission phases, as named by each
  label's `MISSION_PHASE_NAME`: Earth-Jupiter cruise, Jupiter encounter,
  Jupiter-Saturn cruise and Saturn encounter (1977-09-05 .. 1980-12-13). The
  "VOYAGER 1 INTERSTELLAR MISSION" phase starts with T801214 and is excluded:
  after Saturn the spacecraft ran mostly the slow CR-4/5/6 modes and later the
  summed CR-5A mode, so 4-s non-summed spectra become rare (probe: 1981-01-01
  mode 0x04, 1982-01-01 mode 0x05, 1995-01-01 mode 0x18).
- Of the 1188 planetary-phase days, the 927 with `FILE_RECORDS >= 1000` are
  downloaded (a smaller file cannot hold the 1000-record minimum).
- Download: 492,748,992 DAT bytes + 952,019 label bytes + 2,468,877 evidence
  bytes = 496,169,888 bytes. Kept output is at most one third of the DAT bytes
  (16 of 48 bytes per record) and less after the mode filter; many cruise days
  run only slow modes and are skipped.

Realized output (build 2026-11-30): 659 samples, 154,228,480 bytes
(9,639,280 spectra; 16,128..345,152 values per day, median 268,032). By
phase: 278 Earth-Jupiter cruise, 97 Jupiter encounter, 170 Jupiter-Saturn
cruise, 114 Saturn encounter. 268 of the 927 downloaded days are skipped for
having fewer than 1000 4-s records (slow-mode cruise days). Kept modes seen:
0x0A 5.86 M, 0x07 1.91 M, 0x01 1.84 M, 0x17 17.8 k records. 300,497 values
(0.19 %) are interference-flagged (32 days) and emitted as abs; 574,125
in-record zeros kept; no all-zero records occurred. All 256 DN values occur
overall.

`discover.sh <scratch>` documents how `sources.tsv` was resolved
(CHECKSUMS.TXT file list -> fetch labels -> phase + size filter). It is not
part of the download/build path.

## Record and day rules (build.py; independently re-implemented in verify.py)

Record format (`VGRPWSEL.FMT`, 48 bytes): YEAR, HOUR, SECOND, MILLISEC,
FDS_MOD16, FDS_MOD60, FDS_LINE (LSB u16), TELEMETRY_MODE (u8, byte 15),
SPACECRAFT (u8, byte 16), CHANNEL[16] (LSB int16, bytes 17-48).

- Keep `TELEMETRY_MODE` in the DS catalog's 4-s non-summed modes: 0x01 CR-2,
  0x07 CR-1, 0x0A GS-3 and its seven "SAME AS GS-3" aliases 0x08 GS-10A,
  0x0C GS-7, 0x0E GS-6, 0x16 OC-2, 0x17 OC-1, 0x19 GS-10, 0x1A GS-8.
- Drop CR-3..CR-6 (0x02-0x05; 9.6-96 s spectra, a different time lattice)
  and CR-5A/UV-5A (0x18/0x1D; "4 measurements are summed on board in 10-bit
  accumulators ... On the ground, the sums are divided by 4").
- Drop records whose 16 channels are all zero (no measurement).
- Negative values are the archive's interference flag ("negative numbers
  with the same absolute value as the original data point ... recovered ...
  by converting the sign back to a positive one"): emitted as `abs(value)`,
  i.e. the original telemetered DN. The flag itself is not kept; per-day
  flagged counts are in the index.
- Zero inside a populated record (missing channel within a sweep) is kept
  verbatim as DN 0 so the `[records, 16]` layout holds.
- `|DN| > 255` in a kept record is fatal (the catalog documents 8-bit values
  for unsummed modes).
- A day is emitted only with >= 1000 kept records, >= 16 distinct values and
  no value above 50 % of the sample.

## Files

- `download.sh` — pinned fetch (size + upstream MD5 from CHECKSUMS.TXT),
  label checks, full record walk (`scripts/check_payload.py`); writes
  `downloads/<id>/download_plan.tsv` with per-day record and 4-s-mode counts.
  The check is fatal for SPACECRAFT, mode and channel-range violations, and
  when more than half of a day's records are time-tagged off the product day.
  Time fields outside the format's valid ranges are only counted (column
  `time_anomaly_records`), because the archive itself breaks them. For example,
  T780630 is MD5-verified, yet its CR-3 records carry MILLISEC values up to
  ~3400 against VALID_MAXIMUM 999. Time fields are never emitted.
- `build.sh` -> `scripts/build.py` — samples, `index/<id>/samples.jsonl`,
  `filtered/<id>/build_summary.json`.
- `verify.sh` -> `scripts/verify.py` — independent re-derivation and checks.
- `sources.tsv` — the 927 pinned day files.

## Rights

NASA mission data in the NASA PDS, public under the NASA SMD scientific
information policy. The volume AAREADME.TXT carries no use restriction (only a
liability disclaimer); the Kluwer copyright notice on the volume covers the
`/DOCUMENT` articles, which are not fetched. Cite: W.S. Kurth, L.J. Granroth,
and C.W. Piker, VOYAGER 1 J/S/SS PWS EDITED SPECTRUM ANALYZER FULL RES V1.0,
VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0, NASA Planetary Data System, 2021.

## Notes and risks

- Same spacecraft and instrument suite as the accepted
  `nasa_pds_voyager1_pws_wideband_waveform_u8`, but a different receiver,
  data set and quantity (log spectral intensity DN per channel vs 4-bit AGC
  waveform codes).
- Possible byte-level closeness to `noaa_rstn_sagamore_hill_srs_spectra_u8`
  (log dynamic spectra); the zlsim gate decides, the selection is not tuned
  for it.
- Self-tested on a synthetic day file (mixed modes incl. 10-bit CR-5A values,
  flagged and zero values, all-zero records: byte-exact against an
  independent expectation) and on real range-fetched probe files; verify
  detects a single corrupted byte.
