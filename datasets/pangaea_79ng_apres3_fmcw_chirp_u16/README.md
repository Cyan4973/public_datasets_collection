# pangaea_79ng_apres3_fmcw_chirp_u16

Raw deramped FMCW ice-radar bursts from the autonomous phase-sensitive
radio-echo sounder (ApRES) at site ApRES3 on the floating tongue of 79°N
Glacier, NE Greenland (PANGAEA 972062, Zeising et al. 2024, CC-BY-4.0).
The samples are native little-endian **uint16** ADC codes.

## Material

The ApRES transmits a 1 s linear chirp from 200 to 400 MHz and mixes the
received echo with the transmitted signal. The resulting beat signal is
sampled at 40 kHz by a 16-bit ADC, so every reflector depth (firn, internal
layers, ice base) becomes a beat frequency. One burst holds 20 consecutive
chirps of 40,000 samples. The codes are unsigned offset-binary
(volts = code/2^16·2.5 − 1.25, as in the xapres and BAS `fmcw_load` readers).
That scaling is documentation only: the codes are emitted unchanged.

One sample = one burst = 20 × 40,000 = 800,000 values (1,600,000 bytes),
chirp-major.

## Scope and homogeneity

- Source: the `79NG_ApRES3_2018_2020.zip` folder only (6 h interval,
  20 chirps). The other folders use other intervals and chirp counts, or are
  another period.
- Inside that folder the RF attenuator changes: 920 bursts from 2018-07-28 to
  2019-03-15 03:37 use `Attenuator1=16`, and the 1,890 bursts from
  2019-03-15 09:37 to 2020-06-27 use `Attenuator1=27`. Header-only range
  probes located the switch (last 16 dB burst `DATA2019-03-15-0337`, first
  27 dB burst `DATA2019-03-15-0937`). Only the 27 dB regime is collected.
- Selection: the 27 dB bursts sorted by filename timestamp, every 10th
  starting at the first. That gives 189 bursts, one every ~2.5 days, from
  2019-03-15 to 2020-06-25 (`members.tsv`).
- `build.sh` keeps a burst only when its header matches the pinned
  configuration exactly: SW 102.7, 20 sub-bursts, `Average=0`, 40,000 samples,
  one attenuator at 27 dB, AFGain −14 dB, the Tx/Rx antennas, the frequency
  sweep (200–400 MHz, 5 kHz steps, 25 µs) and the DDS registers. Deviating,
  truncated or degenerate bursts are skipped and counted in
  `filtered/<id>/build_stats.json`.
- Signal amplitude varies over time (codes about 20k–46k in March 2019, about
  30k–35k in June 2020) with the same settings. This is natural variation of
  the echo strength, not a configuration change.

## Acquisition

PANGAEA serves the 3.95 GB zip from tape. Until the file is staged, requests
return HTTP 503 with `Retry-After` (about 10 minutes when cold).
`download.sh`:

1. checks the CC-BY-4.0 license line in the PANGAEA textfile metadata;
2. sends a 1-byte range request, waiting on 503 and honouring `Retry-After`
   within `TAPE_WAIT_BUDGET` seconds (default 4 h), and checks size and ETag;
3. fetches the 345,861-byte tail (central directory + EOCD) and checks its
   pinned SHA-256, then re-derives the selection, which must equal
   `members.tsv`;
4. range-fetches each member's local header, DEFLATE data and data descriptor
   (~1.36 MB each, 257,196,991 bytes in total). Each response must be 206
   with the exact Content-Range and ETag. Each member must inflate to its
   central-directory size and CRC-32 and start with `*** Burst Header ***`.

Re-runs keep validated members.

## Burst parsing

PANGAEA says a raw data file may contain up to 4 measurements. Each burst is:

```
\r\n*** Burst Header ***\r\n key=value lines \r\n*** End Header ***\r\n
<NSubBursts * nAttenuators * N_ADC_SAMPLES * 2 bytes of uint16 LE>
\r\n   (then end of file, or the next burst's header)
```

The body length comes from each header, never from the file size. All
probed files hold exactly one burst. A file is 1,601,026–1,601,034 bytes:
about 1,028 header bytes, the 1,600,000-byte body and the trailing CRLF.

## Scripts

- `scripts/apres_zip.py`: ZIP central directory and selection, range and
  header checks, member inflate + CRC, synthetic self-test.
- `scripts/apres_build.py`: burst splitter, configuration pin, degeneracy
  checks, sample/index writer, synthetic self-test.
- `scripts/apres_verify.py`: independent re-derivation (own local-header
  parser, one-shot inflate, regex burst splitter), byte equality, index and
  manifest checks.

## Expected output

189 samples × 1,600,000 bytes = 302,400,000 bytes (151,200,000 values) if no
burst is skipped. The manifest totals are set to the realized output after
the build.

## Novelty

There is no ground-based ice FMCW radar in the corpus. The nearest families
are the TI 60 GHz mm-wave FMCW IF ADC captures
(`zenodo_m3d_iwr6843_radar_adc_i16`: signed int16 I/Q, 64-sample chirps,
indoor human motion), impulse GPR radargrams, and SHARAD orbital
radar-sounder echoes. ApRES chirps are 1 s long and real-valued, sampled at
40 kHz as offset-binary uint16, with a smooth beat signal dominated by a few
strong reflectors.
