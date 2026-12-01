# rodare_gelbe_cebr3_pmt_waveform_u16

Raw digitizer waveforms of a 1-inch CeBr3 scintillator on a Hamamatsu
R13408-100 PMT, recorded at 2.5 GS/s with 14-bit resolution (Struck
SFMC01 + SIS1160, AD9689) under the 13 MHz pulsed bremsstrahlung beam of
ELBE (gELBE beam time, HZDR, October 2023). Source: RODARE record 2807,
DOI [10.14278/rodare.2807](https://doi.org/10.14278/rodare.2807),
CC-BY-4.0 (record API `metadata.license.id`, re-checked by `download.sh`).

## What is collected

- **One sample per measurement run**, 29 runs, each the leading block of the
  run's `chA.bin`: **1600 RF frames x 2500 samples = 4,000,000 uint16
  values (8,000,000 bytes, 1.6 ms)**. Total 232,000,000 bytes.
- The natural record (one run's `chA.bin`) is 16 GiB, and the server ignores
  HTTP Range, so only a fixed 6 MiB prefix of each tar.gz is streamed. This
  is the bounded-prefix pattern of `bam_read_mapq_u8`. The 1.6 ms block is a
  contiguous, unmodified stretch of the source stream, not a tile.
- Value = `word & 0x3FFF`: the 14-bit ADC code (0..16383 over 1.7 Vpp),
  little-endian uint16. Bit 14 of each source word is the negated logic level
  of the plastic "paddle" beam monitor (record description). It is a 1-bit
  flag and is not emitted. Bit 15 is never set after the preamble; the build
  checks this for every word.

## Source layout (verified on every prefix)

Each `<run>+0200.tar.gz` is a gzip GNU tar containing, in order: `./<run>/`,
`chA.root`, `gui.png`, `log.root`, optionally `hv<HV>.txt` and `zdt.log`,
then `chA.bin`. Its size field is GNU base-256: 17,179,869,184. The
metadata takes about 320 KB, so a 6 MiB prefix inflates to roughly 11 MB,
of which at least 9 MB is `chA.bin`.
`chA.bin` starts with a 32-word DAQ preamble: words 0-15 are
`BEEF DEAD` x4 and `AFFE` x8, words 16-27 are zero, and words 28-31 vary.
The waveform starts at word 32, and samples are counted in 2500-sample
frames from there.

## Selection (one detector configuration, beam on)

`Data_table.xlsx` (pinned SHA-256) holds the per-run settings. The rule,
re-derived and asserted equal to `runs.tsv` on every download and build:

- PMT 3, divider base 6, shaping board CB 4, HV 900 V, RF 13 MHz,
  `Active=1`, `Completed=2`, 16 GiB `chA.bin`;
- recorded on 2023-10-20 **before 15:00**;
- `PaddleCount >= 2000` (beam current clearly on).

Why the 15:00 cut: the operator comment on the 15:15 run says the
acquisition order changed to "first run DAQ => init beam". A survey of 1 MiB
prefixes of all 77 PMT3/Base6/CB4 runs (`discover.sh`) confirmed this. The
leading blocks of runs before the change are beam-on from the first sample.
For PaddleCount 2000 to 45000 they show 53 to 1243 kcps of pulses more than
300 codes above the baseline, and the rate rises steadily with beam current.
Every later run starts beam-off: 2-27 kcps of source and background pulses
on a bare noise baseline. Most of the dataset's ~390 runs start with this
beam-off stretch, which is why a naive selection would be dominated by
baseline-only samples.

The 29 runs form two sub-scans of the same configuration: 15 runs with no
calibration source (11:39-12:10) and 14 runs with Na-22 + Cs-137 sources in
place (13:52-14:28). Within each sub-scan the gun gate voltage steps from
14.5/15.0 to 16.3, so beam current and count rate rise from run to run.
Count rate is the variable of the scan, so samples range from a sparse pulse
train to dense pile-up.
Sample medians range from about 85 to 150 codes, and the share of ADC underflow
(code 0) rises to about 9% in the highest-rate runs. These are native clipped
readings and are preserved.

Excluded: dark-current and no-beam runs, runs with unknown paddle counts
(09:20, 09:24), and other HV/CB/PMT configurations. The configurations have
different gain and baseline offsets, so mixing them would combine different
regimes. Also excluded: the ~50 `Active=0` stubs (1.4-1.7 KB tar.gz) and the
"RESCUED FILE" 08:41 run, which is an uncompressed tar named `.tar.gz`.

## Signal character

The baseline carries correlated noise (sigma about 37 codes, with ringing
over ~10 samples). The CeBr3 pulses are fast, reach several thousand codes,
and sometimes clip at 16383. The digitizer is phase-locked to the RF
(2500 samples = 13 periods of 192.3 samples). Folding a sample on the RF
period shows the beam: a prompt-gamma peak with a decaying tail in every
76.9 ns period. The peak is about 10 codes above the floor in the
lowest-rate run (11:39:48) and about 280 codes in the highest-rate run
(12:10:31); these figures come from two test-built samples. Even in the
densest run, no sample comes close to being single-valued: the largest mode
fraction is about 0.09.

## Scripts

- `download.sh`: fetches the record JSON (checks license, DOI, and the
  size + md5 of every pinned run file) and `Data_table.xlsx` (SHA-256), then
  re-derives the selection. For each run it then streams
  `curl -sL URL | head -c 6291456`. There are at most 3 bounded attempts per
  run, and the script never uses `-o` on a run URL or `-C -`. It requires the
  exact length and the pinned SHA-256 of the leading 1 MiB, inflates and
  validates the tar members and preamble, and applies the degeneracy rules.
  The full-prefix SHA-256 is recorded on first fetch in
  `downloads/<id>/prefix_sha256.tsv`, and a later fetch fails if it differs.
  Expected download: 182,452,224 bytes of prefixes, plus about 200 KB of
  metadata.
- `build.sh`: works from local files only. It uses a hand-written zlib
  (wbits 31) + tar header walk and writes one sample per run, `samples.jsonl`,
  and `filtered/<id>/ingest_stats.json`, which holds per-run stats including
  the paddle-low fraction and the preamble tail words.
- `verify.sh`: an independent decode path (stdlib `tarfile` in `r|gz`
  streaming mode). It byte-compares every sample, checks index fields,
  manifest counts and min/max, and repeats the degeneracy rules: mode
  fraction <= 0.90, >= 100 distinct codes, range >= 300, >= 40 pulses above
  median + 300, and no duplicate samples.
- `discover.sh`: documentation and reproducibility aid for the survey above.
  It is not part of the acquisition path.

## Caveats

- Each sample covers only the first 1.6 ms of a 3.4 s run. Later beam
  conditions within a run (for example baseline shifts noted by the
  operators) are not represented.
- The 40-pulse degeneracy floor guards against empty or baseline-only
  output, but it is not a beam detector. The lowest-rate selected run
  (11:39:48, about 53 kcps, roughly 90 pulses per sample) has only about
  twice the pulse rate of a beam-off run with sources. The beam-on status of
  the selection comes from the metadata rule above.
- Nearest local families: `zenodo_lecroy_oscilloscope_i16` (LeCroy
  oscilloscope traces of RF antennas and photomultipliers in hypervelocity
  impacts; signed int16, a different process) and
  `nasa_heasarc_batse_cont_counts_i16` (binned scintillator count spectra,
  not waveforms).
