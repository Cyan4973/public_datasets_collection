# PRIDE PXD073787 timsTOF SCP MS1 frame peak intensities (uint16)

This recipe collects the raw detector intensity of every ion peak in MS1
trapped-ion-mobility (TIMS) frames. The frames come from all sixteen Bruker
timsTOF SCP DDA-PASEF raw runs of PRIDE project
[PXD073787](https://www.ebi.ac.uk/pride/archive/projects/PXD073787):
tryptic digests (20 ng on an MClassChip) of venom from Nigerian *Bitis arietans*
and *Naja nigricollis*, in four groups A1/A2/B1/B2 with four replicates each.
The license is CC0.

## Source and license

- The PRIDE v3 record (`https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD073787`)
  says `"license": "Creative Commons Public Domain (CC0)"` and gives the
  instrument as `MS:1003231 timsTOF SCP`. `download.sh` re-checks the license,
  the accession and the instrument on every run. It also checks that the
  PRIDE RAW file list equals `scripts/runs.tsv`, with the pinned sizes.
- Files are served from
  `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/06/PXD073787/`.
  **Use plain http.** The proxy used here refuses HTTPS to `ftp.pride.ebi.ac.uk`,
  and plain http serves 206 range responses.
- PRIDE publishes no checksums. `scripts/runs.tsv` pins the following, read from
  each zip's central directory with `scripts/discover_runs.py`:
  - the total size of every zip;
  - the member paths `<run>.d/analysis.tdf` and `<run>.d/analysis.tdf_bin`;
  - each member's local-header offset, data offset, compressed and
    uncompressed sizes, and CRC32.

  A second discovery pass on 2026-12-16 reproduced the file byte for byte.

## Instrument and method (pins checked per run)

| GlobalMetadata key | Value |
| --- | --- |
| InstrumentName | `timsTOF SCP` (serial 1893773.00064) |
| AcquisitionSoftwareVersion | 5.0.9 |
| MethodName | `DDA01_PASEFDDA6F_75-125-150-FilterON_231018.NoPaSer.m` |
| TimsCompressionType | 2 |
| DigitizerType / DigitizerNumSamples | NI5155 / 396769 |
| m/z range | 100-1700 |
| 1/K0 range | 0.75-1.25 (1377 scans per frame) |

What the A2-2 run looks like (probed in full from its analysis.tdf):

- 6,808 MS1 frames (`MsMsType 0`) and 14,825 PASEF MS2 frames (`MsMsType 8`)
  over 3,480 s.
- The number of peaks per MS1 frame runs from 2 to 113,987, with a median of
  4,462.
- The largest MS1 `MaxIntensity` is 17,825.

## The intensity scale k and the uint16 proof

`Frames.SummedIntensities` and `Frames.MaxIntensity` are not raw sums. They
are the raw word values multiplied by a per-run constant `k`. On A2-2, 554
decoded MS1 frames gave `k = 0.666738` (spread of about 7e-6), and
`MaxIntensity / max(raw)` matched it to within rounding. The card had assumed
`k = 0.6024`, which was measured on a different SCP (PXD080828). The recipe
therefore derives `k` for each run and never pins it. For each run:

1. `k = Σ SummedIntensities / Σ raw` over the 256 selected frames. It must lie
   in (0.5, 0.8) and must explain every selected frame's `SummedIntensities`
   (within 1 + 1e-4 relative) and `MaxIntensity` (within 1 + 1e-3).
2. For **every** MS1 frame of the run, not only the selected ones,
   `(MaxIntensity + 1 + 1e-3·MaxIntensity) / k` must be below 65536. If one
   frame fails, the download fails and so does the build. Nothing is clipped
   and no frame is skipped.

For A2-2 the bound is 26,763. The raw words therefore use at most 15 bits,
and uint16 is a lossless narrowing of the stored uint32 words.

## Download (streaming; zips are never stored)

For each run, `scripts/fetch_run.py` does the following:

1. It checks both local file headers against the pinned values.
2. It streams `analysis.tdf` (23-25 MB deflated) by exact byte range, inflates
   it, checks its size and CRC32, and keeps it (95-100 MB of SQLite).
3. It checks the GlobalMetadata pins, then selects 256 MS1 frames evenly
   spaced in **retention time** (see below).
4. It streams `analysis.tdf_bin` (214-278 MB deflated), inflates it, and
   checks the size and CRC32 of the whole inflated member. It keeps only the
   verbatim blobs `[TimsId, TimsId + u32 size)` of the selected frames. Frame
   groups are zero-padded (41 gaps in the first 20 MB of A2-2), so blobs are
   found through `Frames.TimsId` and the file is never walked sequentially.
   The padding between a kept blob and the next TimsId must be all zeros.
5. It decodes the kept blobs and runs the scale and overflow checks above.
   Only then does it write `extract_ok.json`, which records the SHA-256 of
   each blob, `k` and the bound.

All network I/O is done by curl: plain http, `--speed-limit 1024
--speed-time 120`, and no `--max-time` on the large streams. If a transfer
drops, the script sends a new range request starting at the next unconsumed
byte. Every response must be a 206 whose Content-Range starts at the
requested byte. A run that is already complete is recognised from its SHA-256
values and skipped.

Data moved and kept:

- 4,330,440,208 bytes are transferred, the sum of the two members over the 16
  zips. The zips total 4,476,854,895 bytes.
- About 1.8 GB is kept: 16 × ~97 MB of `analysis.tdf` plus 16 × ~15 MB of
  blobs.

## Frame selection

- Candidates are MS1 frames with `NumPeaks > 0`, ordered by Id.
- For k = 0..255, the recipe picks the frame nearest in time to
  `t0 + (k+0.5)(t1−t0)/256`. Ties go to the earlier frame, and all picks must
  be distinct.
- Frames are spaced by time rather than by index because, during the LC void
  and the wash (about 0-200 s and 2,800-3,400 s), the instrument runs
  MS1-only cycles 4-5 times faster than during peptide elution. Spacing by
  index would put about 40% of the samples on near-empty wash frames.
- On A2-2 the time-uniform selection gives a median of 12,730 peaks per frame
  (index-uniform gives 4,408), with 34 of 256 frames under 1,000 peaks.

## Decode

```
blob    = <u32 size><u32 num_scans=1377><zstd frame>
planes  = zstd.decompress(blob[8:size])         # Python 3.14 compression.zstd
words   = 4-plane byte unshuffle -> N LE uint32; w[0] == 1377
scan i < S-1 has w[i+1]/2 peaks; last scan gets the remainder
pairs   = (tof_delta, intensity) from w[S:]
sample  = intensity words in native order, as LE uint16
```

The TOF deltas are decoded only as alignment checks: each must be positive
and each running sum must stay below `DigitizerNumSamples`. The peak count
must equal `Frames.NumPeaks`.

`scripts/tdf_intensity.py` is self-tested on synthetic blobs. The tests cover
the plane shuffle, the boundary values 1/255/256/65535, empty scans,
rejection of overflow, zero intensities, broken alignment and bad headers,
and the `k` and overflow guard.

The recipe was also run end to end on the real A2-2 data, using its full
`analysis.tdf` and the first 20 MB of `tdf_bin`:

- 1,263 frames decoded to exactly `NumPeaks`.
- A 24-frame mock build passed verify, and a single flipped sample byte was
  caught.

`verify.sh` re-decodes with an independent byte-plane decoder. That decoder
reads the four byte planes of the intensity words directly, requires the two
high planes to be zero, and interleaves the two low planes into the uint16
sample. Verify byte-compares the result with each sample. It then re-derives
`k` and the overflow bound and re-checks `NumPeaks`, the absence of zero
intensities, the index fields, the SHA-256 values, the directory listing,
series non-degeneracy (at least 1,000 distinct values, no value with more
than 50% of the total) and the manifest totals.

## Output

There is one series, `ms1_frame_peak_intensity_u16`, with one sample per MS1
frame: 16 runs × 256 = 4,096 samples.

Realized build (2026-12-17):

- 72,523,869 values, 145,047,738 bytes.
- Peaks per sample: median 11,938, maximum 144,440.
- Small samples: 438 frames have fewer than 1,000 peaks and 35 have fewer
  than 100 (minimum 1). These are LC void and wash frames. They are kept
  because they are real MS1 records of the time-uniform selection.
- Value range 9-27,120, with 5,378 distinct values; 4.5% of values are
  above 255.
- In every run, k = 0.666738, and the worst raw bound over all MS1 frames is
  31,298.

Values are heavy-tailed integer counts with a floor near 9. In the first
20 MB of A2-2 (6.2 M peaks) the percentiles were:

| Percentile | 1st | 10th | 50th | 90th | 99th | max |
| --- | --- | --- | --- | --- | --- | --- |
| Intensity | 10 | 35 | 70 | 123 | 422 | 13,851 |

Elution-phase frames reach about 27 k. Most values fit in 8 bits, but the
tail needs 15 bits, so uint16 is the narrowest lossless width.

The index also records, per sample, the run, the frame id, the retention
time, the scaled `MaxIntensity` and `SummedIntensities`, the run's `k`, the
min/max and the SHA-256.

## Novelty and risks

- The only timsTOF recipe is `pride_pxd087434_timstof_ms1_tof_index_u32`. It
  uses a different project and instrument (timsTOF Pro), and a different
  quantity (TOF digitizer index at 32 bits; it excludes intensities because
  they would be hollow at u32). This recipe takes the complementary
  quantity, at the width where it is honest.
- The nearest 16-bit `mass_spectrum_ion_abundance` family is
  `metabolights_mtbls13943_agilent_gcms_abundance_codes_u16`. Those values are
  packed mantissa/exponent codes from quadrupole GC-MS, not raw TOF counts.
- Strict v2 risk: these are near-i.i.d., heavy-tailed small counts with a
  mostly zero high byte. They could land near other u16 count families, such
  as GC-MS abundance codes, LRO crater pulse-height events, Cassini ELS counts
  or NCNR TOF histograms. This is checked by the gate after the build.
- The per-run GlobalMetadata pins were taken from A2-2. If another run
  differs (for example in MethodName), the download fails at that run before
  its tdf_bin is streamed, and the recipe needs a repair.
