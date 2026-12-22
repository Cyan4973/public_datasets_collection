# NIST mds2-3299 TOFWERK TD-DBDI TOF-MS: zero-suppressed TofData spectra (float32)

Raw time-of-flight mass spectra from NIST's transportable TOFWERK HRTOF mass
spectrometer. The instrument uses in-line thermal desorption and
dielectric-barrier-discharge ionization (TD-DBDI-MS). Samples are wipes of
RDX, HMX, TNT, tetryl, PETN, NG, black powder and substitutes, and post-blast
debris, collected Jan 2024 at NIST Gaithersburg by Forbes, Robinson and Sisco.
DOI [10.18434/mds2-3299](https://doi.org/10.18434/mds2-3299).

Each sample is one TofDaq acquisition-buffer spectrum,
`/FullSpectra/TofData[write, buf, 0, :]`: 181,440 little-endian float32
values over 0.25 ns TOF bins (about m/z 6.9-800). Values are copied
bit-for-bit from the HDF5 chunk.

## Scope

| item | value |
|---|---|
| runs | all 22 raw `.h5` runs of the explosives publication (2024-01-11 to 2024-01-23) |
| spectra per run | 40, evenly spaced over the run's complete spectra that carry signal (>= 50 non-zero bins) |
| samples | 880 x 725,760 B = 638,668,800 B (159,667,200 float32 values, 2,620,071 of them non-zero) |
| pool | 218,470 complete spectra in the 22 runs; 8,667 below the 50-non-zero floor (5,268 exactly all-zero), 209,803 with signal |
| download | 2,745,186,525 B of zip-member payloads, range-fetched, plus about 66 KB of metadata |

A run holds 161 to 2,752 complete writes x 10 buffers (1,610 to 27,520
spectra). At 725,760 B per decoded spectrum, even the smallest
run is about 1.2 GB of float32. That is far too big to be one sample,
so each acquisition buffer is a natural record. 40 per run keeps the output
near 640 MB, under the 1 GB cap. Spectra from the same run are distinct
acquisitions of a thermal-desorption transient (background, sample desorption
peak, decay), so they are related but not duplicates.

Not used: PeakData (Tofware's derived peak sums), SumSpectrum (run
aggregate), BufTimes and TPS2/DTP/Concentration housekeeping, the mzML
conversions and text exports, and the sister drugs record mds2-3591. The
drugs record is a different publication whose members do not shrink at the
zip level, a likely different, non-sparse regime, so it is not mixed in.

## Why most values are exactly zero (zero suppression)

The digitizer is an SP Devices ADQ14 (14-bit, "Tuatara" mode, two interleaved
channels). Each file records in `/RawData/Tuatara/Ch1` and `/Ch2`
`ThresholdingEnabled = 1` and `Threshold = -99`. The embedded TofDaq
configuration holds the same settings as `Ch1ThresholdEnable=1` /
`Ch1ThresholdBin=-99`, plus `IonMode = negative`. In this mode TofDaq zeroes
every digitizer sample whose amplitude does not cross the threshold before it
co-adds the `NbrWaveforms` (1524) extractions of a buffer. A TOF bin where no
ion pulse crossed the threshold in any of those extractions is therefore an
exact 0.0. This is a real measurement ("no signal above threshold"), not
fill, padding or a missing-value code. I could not fetch a public Tofwerk
manual that describes this, so the evidence is the in-file settings and the
measured lattice below.

The lattice confirms the mechanism exactly. With `FullScale = 1.9 V` and
`PreampGain = 2.75`, one ADC step is
`LSB = 1900 mV / 2^14 / 2.75 = 0.0421697438 mV`. The LSB is identical in all
22 runs. In all 880 kept spectra, every non-zero value equals `float32(k * LSB)` with 0 ulp error. The smallest k is
25, which is the threshold of 99 counts in the digitizer's 16-bit-aligned
scale (99/4 rounded up). k reaches 245,061. The kept spectra have
108-10,726 non-zero bins, i.e. 94.09-99.94% exact zeros (2,620,071 non-zero
values in total), and 74 or more distinct non-zero values each. The non-zeros form short
peak runs (isotope and fragment peaks), with tens to thousands of distinct
values per spectrum.

The recipe keeps these values as stored. It does not rescale them to k, does
not resample to m/z, and does not threshold anything locally. Each index row
records `lsb_mv`, `k_min`, `k_max`, `nonzero_count`, `distinct_nonzero` and
`lattice_worst_ulp`.

## Pipeline

* `download.sh` makes a one-byte liveness GET, then pins `readme.txt` and
  the zip `.sha256` file by SHA-256 (the latter must contain the published
  zip SHA-256). It range-reads the zip's last 64 KiB and checks the EOCD
  (126 entries, CD offset 3,165,348,929) and every pinned central-directory
  entry against `scripts/members.tsv`. For each member it range-fetches the
  local header, then exactly the raw-deflate payload. Resume is manual
  (explicit byte ranges, 206 required, `--speed-limit 1024 --speed-time 120`,
  no `--max-time`). Each payload is inflated in memory to check its
  uncompressed size, CRC-32, Tofwerk userblock and HDF5 signature. Nothing
  inflated is written to disk, so peak disk use is about 2.75 GB plus one
  segment.
* `build.sh` runs `scripts/selftest.py` (synthetic tests of the userblock
  rebase, attribute parsing, lattice statistics and CRC checks), then
  `scripts/build_samples.py`. For each run it inflates the member in memory,
  validates the run and selects 40 spectra (`scripts/tofh5.py`). It writes
  `samples/<id>/tofdata_buffer_spectrum_mv_f32/<run>__wWWWWW_bBB.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/run_summary.json`.
* `verify.sh` (`scripts/verify_samples.py`) re-inflates every member and
  re-derives the selection. It checks that each file is byte-identical to its
  TofData chunk, then recomputes with `struct` the non-finite, negative and
  zero-fraction checks, >= 50 non-zero bins, >= 20 distinct non-zero values,
  the <= 1 ulp lattice condition, stored-float32 min/max, SHA-256 uniqueness,
  one LSB across runs, 40 samples per run, and the manifest totals.

### Run validation (`tofh5.open_run`)

* The 512-byte userblock must contain "Tofwerk AG". The superblock is v0 at
  offset 512 with base address 512 and eof equal to the absolute file length.
  `TofH5` strips the userblock and rebases these two fields in its private
  copy, then uses the unmodified repository reader
  `datasets/isis_sans2d_neutron_event_pixel_id_u32/scripts/isis_h5.py`
  (imported, not copied).
* Root attributes: `NbrSamples = 181440`, `NbrBufs = 10`, `NbrSegments = 1`.
  `NbrWrites` is the number of finished writes.
* TofData: dims `[W, 10, 1, 181440]` with `W >= NbrWrites`, LE float32,
  chunk `1x1x1x181440`, deflate only. MassAxis: float32 `[181440]`. The
  calibration differs slightly per run, but the TOF bin axis is identical.
* Ch1 and Ch2 must both have thresholding enabled with Threshold -99 and the
  same full scale and gain. The resulting LSB must be identical for all 22
  runs; otherwise the build stops rather than mixing regimes.
* Every chunk of writes `< NbrWrites` must be present. Chunks of the trailing
  partial write (e.g. 4 of 10 present in write 262 of the smallest run) and
  unallocated trailing chunks are ignored, never synthesized.

### Selection rule

First, every complete spectrum of the run is inflated and its non-zero
32-bit words are counted (`scan_run`). Spectra with fewer than 50 non-zero
bins are dropped. These are blank buffers between desorption events, most
of them exactly all-zero; the per-run counts are in `run_summary.json` and
below. Over the N remaining spectra sorted by (write, buf), the targets are
`floor(i*(N-1)/39)` for i = 0..39. From each target, the first not-yet-taken
spectrum with >= 20 distinct non-zero values is taken; passed-over spectra
are counted as `skipped_below_20_distinct`.

Spacing over the spectra that carry signal, rather than over all complete
spectra, matters. The first build walked forward from targets that fell
inside long blank stretches (for example 4,151 blank buffers, 2,469 of them
exactly all-zero, in `voltage_2`), so up to 10 picks piled up as adjacent buffers right after the
stretch. The current rule keeps the picks evenly spread.

A selected spectrum that breaks the regime (off the lattice, negative,
non-finite, or < 50% zeros, i.e. a dense non-suppressed baseline) fails the
build for that run instead of being skipped.

## Probe evidence (author phase)

* Zip tail range GET returned 206. Every local header agrees with the
  central directory (flag 0, deflate, no extra field).
* `20240122_131832__DBDI_isCID-2` (7.2 MB compressed): TofData
  `[263,10,1,181440]`, 2,624 of 2,630 chunks present, `NbrWrites = 262`.
  Non-zeros per spectrum 108/237/935 (min/median/max over the 40 selected),
  k 25-30,346.
* `20240111_123118__DBDI_Signatures_2` (22.1 MB): `[162,10,1,181440]`,
  1,613/1,620 chunks, `NbrWrites = 161`. Non-zeros per spectrum
  2,274/2,805/6,199, k 25-245,061.
* Both runs: `IonMode = negative`, `NbrWaveforms = 1524`, LSB
  0.0421697438 mV, worst lattice error 0 ulp.
* The 20 larger runs (up to 318.9 MB compressed) were not probed. The build
  validates each one with the rules above and stops on any deviation.

## Novelty

`novelty.py --terms tofwerk tofware mds2-3299 "time-of-flight mass"` finds no
URL match and no TOFWERK, Tofware or mds2-3299 recipe, registry row or
downstream family. The TOF-MS families it does find are a different
instrument and byte regime: Stardust CIDA u8 dust-impact traces, IMAP IDEX u16
waveforms, and MAVEN/MMS plasma TOF products. The other 32-bit MS material in
the corpus is Orbitrap profile intensity, timsTOF TOF indices and LECO GC-TOF
ANDI intensities. Those are dense or semi-dense. Here the spectra are
float32 on an exact ADC lattice, almost all zeros, with short peak runs.

## License

The NERDm record (version 1.0.0, accessLevel public) sets
`license = https://www.nist.gov/open/license`. That page says NIST-employee
works not covered by the Standard Reference Data Act fall under 17 U.S.C. 105
and are generally not subject to copyright in the US. The readme points to
the NIST copyright, fair-use and licensing statements and lists no
restrictions. The authors are NIST employees. Citation: Forbes, T.P.,
Robinson, E.L., Sisco, E. (2024), NIST, https://doi.org/10.18434/mds2-3299.

## Caveats

* Scope is one instrument, one campaign and 22 runs. Sample count comes from
  several spectra per run, which are related acquisitions within a
  thermal-desorption sequence.
* The signal is sparse. The kept non-zero values (0.06-5.9% of bins,
  2.62 M values, about 10.5 MB as float32) are the information content. A
  spectrum compresses about 45x (dense-peak runs) to about 390x (quiet runs)
  with deflate. This is a thin aggregate relative to the 2.75 GB download,
  stated plainly: the 638 MB output is mostly genuine zeros.
* Blank buffers (< 50 non-zero bins) are excluded from the selection pool,
  so the corpus does not represent the all-zero idle periods (8,667 of
  218,470 spectra, 4.0%).
  The zeros are part of the genuine zero-suppressed representation, so the
  Strict v2 fill warning (one value >= 80%) is expected and explained above.
* The download (2.75 GB) is much larger than the output (0.64 GB), because a
  deflated zip member can only be read from its start.
