# ncei_digisonde_au930_16c_channel_amplitude_u8

Native 8-bit echo-amplitude codes from the 16-channel raw ionograms (`.16C`)
of the Digisonde DPS-4D HF ionosonde at Austin, Texas (URSI AU930), archived
by NOAA NCEI. One sample is one complete sounding: 190 frequencies x 16
channels x 128 range bins = 389,120 uint8 values.

## Source

- Archive: `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/AU930/2023/individual/<DOY>/raw/`
  (`https://www.ngdc.noaa.gov/ionosonde/data/...` 301-redirects here; all curl calls use `-L`).
- 2023 has 327 day directories (DOY 001-051 and 090-365). Each `raw/` holds 288 five-minute soundings,
  every one exactly 778,240 bytes (one fixed sounding program).
- Format: T. Bullett, I. Galkin, D. Kitrosser, *Digisonde 256 data decoding: 16 channel ionograms*
  (NCEI `documentation/Digisonde/D256 16C Specification.pdf`, with the public-domain FORTRAN decoder `dgs16c`).

## Rights

NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.ionosonde:G10145` ("Ionosonde Stations") lists `16C` among the
ionosonde file types it distributes and states "Use Constraints: None" and "Access Constraints: None".
`download.sh` re-fetches the record and checks those phrases on every run. The rights basis is the same as
for the accepted `ncei_idd_ionosonde_hourly_critical_frequency_u8`. The station operator is not named in the
listing, so rights rest on the NCEI record alone.

## File layout (confirmed on real files)

- 190 blocks of 4096 bytes, one per sounding frequency. The preface frequency field reads
  `(10 + b) x 100 kHz`, so block b sounds at 1.0 + 0.1·b MHz (1.0-19.9 MHz).
- Each block holds 16 channel records of 256 bytes: `[128 amplitude bytes][128 phase bytes]`.
  The 16 channels are Doppler line x receive polarization (O/X) combinations.
- Embedded metadata, as written by the instrument and described in the spec (routines `IRTYPE`, `PREF_16C`):
  - the low nibble of block byte 0 is the record type (12 here);
  - the ionogram preface is encoded serially into the least significant bit of the amplitude bytes at block
    bytes 5-128 and 257-360 (1-based), i.e. channels 1 and 2. It is read as 4-bit nibbles, LSB first.
    Characters 1-11 give `YYDDDHHMMSS`, the time of each block (from `HH:00:05` to about `HH:01:50`), and
    characters 19-22 give the frequency in 100 kHz units.
  - These bytes are kept verbatim: 228 of the 2,048 amplitude bytes per block have one metadata bit in their LSB.
- Amplitude codes come from a logarithmic magnitude table. They never fall below 8. The noise floor is a comb of
  preferred levels (8, 25, 32, 40, 42, 48, 49, 50, 53, 56, ...). Echoes usually reach 160-230 (one sounding
  reaches 255). The screener expected a
  ceiling near 130; real files reach 202-219, with 0.6-1.8% of values above 130.
- Phase bytes are near-uniform over 0-255 (about 3.7% below 8). They are dropped.

## Selection (`discover.sh`, metadata only)

- Days: the 5th and the 20th of each month, each replaced by the first listed DOY on or after it in the same
  month, with duplicates dropped. That gives 23 days; March has only DOY 090 because of the archive gap at
  DOY 052-089.
- Hours: every even UT hour, taking the first listed file of the hour (`HH:00:05`). Each choice must pass a
  4 KB range probe of frequency blocks 0 and 120: exact size, record type, preface time and frequency, and a
  non-flat amplitude block.
- Result: 263 files. DOY 051 ends before 20 UT and DOY 090 starts at 22:55, so those two days have 10 and 1
  files.
- This covers night (noise-floor-dominated) and day (E/F-layer echo-rich) ionograms across all seasons.
- `sources.tsv` pins URL, size, listing Last-Modified and the two probed block times. The `sha256` column is
  pinned from the first driver download (2026-12-01). `download.sh` rejects any file that does not match it,
  records `downloads/<id>/sha256.tsv`, and build and verify enforce both.

## Scripts

- `download.sh`: fetches the ISO rights record, then the 263 files with resumable curl (`-C -`, stall-based
  limits, no `--max-time` on payloads). Each file is validated by `scripts/dgs16c.py validate`:
  - size exactly 778,240 bytes;
  - in every block: record type 12, preface date equal to the file's own date, preface time inside the
    file start + 15 min and never decreasing, and preface frequency equal to (10 + b) x 100 kHz;
  - amplitude codes below 8 at most 0.01%, and phase codes below 8 at least 1%. Together these reject any
    128-byte misalignment.
- `build.sh`: runs the parser self-test on synthetic files, then re-validates every download and writes the
  amplitude half of every channel record as `samples/<id>/au930_16c_channel_amplitude_u8/AU930_2023DDDHHMMSS.u8`,
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json` (per-file statistics).
  - Degenerate soundings (mode share > 0.5 or fewer than 32 distinct codes) are fatal.
  - Mode share above 0.25 is flagged in the statistics file.
- `verify.sh`: `scripts/verify_samples.py` does not import the build parser. It re-derives every sample from
  the downloads, decodes the preface independently, and compares byte for byte. It also checks index fields,
  manifest totals, SHA-256 records, sample uniqueness, the code floor and degeneracy.

## Expected scope

- 263 samples x 389,120 values = 102,338,560 primary bytes.
- Download: 204,677,120 bytes, plus a 42 KB rights record.

## Novelty and caveats

- Nearest local families:
  - `spdf_isis2_topside_ionogram_amplitude_u8`: a satellite topside sounder from 1974, with one analog
    video-amplitude channel.
  - `noaa_rstn_sagamore_hill_srs_spectra_u8`: a solar radio spectrograph.
  - `ncei_idd_ionosonde_hourly_critical_frequency_u8`: hand-scaled characteristics, not echoes.
- This recipe is instead the raw complex-DFT channel output of a modern ground-based digital ionosonde. It is the
  same broad ionogram modality as ISIS-2, so the honest rank is new quantity, bordering on new content in a known
  modality. Byte-level similarity is settled by `zlsim.py` after the build.
- Low-frequency blocks and night soundings are mostly noise-floor codes. They are real data and are kept.
- Realized build (2026-12-01): 263 samples, 102,338,560 bytes. Per-sample distinct codes 97-219, maximum code
  130-255, amplitude mode share 0.025-0.394. 90 soundings are flagged (mode share > 0.25), none is degenerate.
- Two noise-floor regimes appear by day, not by hour. On most days from DOY 051 and 110-217, 263-278 and
  324-339, the noise floor sits at the bottom code 8 (mode share about 0.27-0.39). On DOY 005-036, 090-095,
  232, 293-309 and 354, it is raised to codes 56/61/74 (mode share about 0.03-0.05). DOY 248 mixes both. The decoded preface is the
  same program in both regimes (identical characters except one nibble near the end that takes values
  1/2/3 within a single day and does not track the regime). So the shift comes from the receiver or noise
  environment (for example automatic gain or seasonal HF noise), not from a program change, and both regimes
  are kept. Treat this as variation within one family, not a mix of two programs.
- The only codes of 240-255 (1,098 values) are in frequency block 0 (1.0 MHz) of the single DOY 090 sounding
  (22:55:05). This is strong low-frequency interference or saturation, and it is kept verbatim.
- The amplitude units are instrument log codes. dB conversion needs preface-dependent scale factors and is not
  applied.
