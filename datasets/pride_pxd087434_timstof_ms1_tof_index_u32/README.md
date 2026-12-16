# PRIDE PXD087434 timsTOF Pro MS1 frame TOF indices (uint32)

Absolute time-of-flight (TOF) digitizer indices of every detected ion peak in
MS1 trapped-ion-mobility (TIMS) frames from eight Bruker timsTOF Pro diaPASEF
raw runs. The runs come from PRIDE project
[PXD087434](https://www.ebi.ac.uk/pride/archive/projects/PXD087434):
brain mitochondria of P7 mice, 4 wild-type and 4 Hpdl-/- replicates. The
license is CC0.

## Source and license

- The PRIDE v3 record (`https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD087434`)
  says `"license" : "Creative Commons Public Domain (CC0)"` and lists the
  instrument as "Bruker Daltonics timsTOF series". `download.sh` checks both
  on every run.
- Files are served from `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/11/PXD087434/`.
  **Access is plain http only**: HTTPS to `ftp.pride.ebi.ac.uk` is refused by
  the proxy used here. Plain http serves 206 range responses.
- PRIDE publishes no checksums. `scripts/runs.tsv` pins, for every zip, its
  total size and the local-header offset, data offset, compressed and
  uncompressed sizes, and CRC32 of the two members `analysis.tdf` and
  `analysis.tdf_bin`. These values were read from each zip's central
  directory.

All eight runs share one instrument and one method. Their `GlobalMetadata`
values are pinned and checked:

| Key | Value |
| --- | --- |
| InstrumentName | ` timsTOF Pro` |
| AcquisitionSoftwareVersion | 2.0.18.0 |
| MethodName | fastDA_TimsControl_V2.m |
| TimsCompressionType | 2 |
| DigitizerNumSamples | 270360 |
| m/z range | 300-1500 |

The runs were acquired consecutively on 2026-03-30 (acquisitions 46433-46441).
Every frame has 687 scans and ScanMode 9 (diaPASEF). Each run has 752-753 MS1
frames, holding about 190 M peaks.

## Download (streaming, zips are never stored)

`analysis.tdf_bin` is DEFLATE-compressed inside each 1.1-1.3 GB zip, so it
cannot be read at random. For each run, `scripts/fetch_run.py` does the
following:

1. It fetches and checks both local file headers against the pinned values.
2. It streams the `analysis.tdf` member by exact byte range, inflates it with
   `zlib.decompressobj(-15)`, checks its size and CRC32, and keeps it (47.7 MB
   of SQLite).
3. It checks the `GlobalMetadata` pins and selects 32 MS1 frames
   (`MsMsType = 0`) spread evenly over the whole LC gradient. The frames are
   ordered by Id and the picks are `floor((2k+1)·n/64)`.
4. It streams the `analysis.tdf_bin` member (1.09-1.27 GB compressed), inflates
   it, and checks the size and CRC32 of the **entire** inflated member. It keeps
   only the verbatim frame blobs of the selected frames: bytes
   `[TimsId, TimsId + u32 size)`, with the blob header and zstd magic checked.
   It then writes `extract_ok.json` with the blob SHA-256 values.

All network I/O is done by curl (`--speed-limit 1024 --speed-time 120`, no
`--max-time`). If a transfer drops, the script resumes it by issuing a new
range request from the next unconsumed byte. It never uses `curl --retry`,
which would replay bytes into the pipe. It also checks that every response is
206 and that its Content-Range starts at the requested byte. A run that is
already complete is detected by checking its SHA-256 values and is skipped.

Data moved and kept:

- About 9.75 GB is transferred in total (about 25 min at the ~7 MB/s measured
  in this environment).
- About 0.57 GB is kept: 8 × 47.7 MB `analysis.tdf` plus about 180 MB of
  frame blobs.

## Build / decode

Blobs use TimsCompressionType 2:

```
blob    = <u32 size><u32 num_scans><zstd frame>
planes  = zstd.decompress(blob[8:size])           # Python 3.14 compression.zstd
words   = 4-plane byte unshuffle: out[k::4] = planes[k*N:(k+1)*N] -> N LE uint32
w[0] == num_scans
scan i < S-1 has w[i+1]/2 peaks; the last scan gets the remainder of (N-S)/2
pairs   = (tof_delta, intensity) from w[S:]
tof     = delta-1 for the first peak of a scan, prev+delta afterwards
```

Every frame must decode to exactly `Frames.NumPeaks` values. Every TOF must be
below 270360, and the TOFs must be strictly ascending within each scan. Any
mismatch makes the build fail.

The decoder (`scripts/tdf_tof.py`) is self-tested on synthetic blobs (the
byte-plane shuffle round trip, boundary TOFs, empty scans, and rejection of
corrupt blobs). Before writing the recipe, it was also checked against all
5,360 frames (MS1 and MS2) in the first 87 MB of the WT1 run: 26.9 M peaks,
all matching NumPeaks, in range and monotonic.

`verify.sh` re-decodes every frame with a second, single-pass decoder and
byte-compares the result with each sample. It also re-checks the range, the
per-scan ascent and non-degeneracy on the sample bytes, then the index
fields, the SHA-256 values, the sample-directory contents and the manifest
totals.

## Output

There is one series, `ms1_frame_tof_index_u32`, with one sample per MS1 frame:

- 256 samples (8 runs × 32 frames)
- 64,379,579 values, 257,518,316 bytes
- sample sizes from 23,848 to 508,834 peaks, median 309,771 (upper-middle sample 310,515)

Frames from early in the gradient are sparse, so values come from frames
spread evenly over each run rather than from a prefix. Index rows also record
the run, the frame id, the retention time, the number of non-empty scans, and
the min/max.

Each sample is a scan-major sawtooth of sorted integer lists: about 600-687
ascending runs per frame, covering the full 19-bit range 0..270359.

What is excluded:

- **Intensities**: small counts (max ~400-600), which would be hollow at uint32.
- **diaPASEF MS2 frames** (`MsMsType 9`, ~15 k peaks each): a different regime.
- **Scan numbers**: implicit in the layout.

## Novelty

There is no PRIDE, ProteomeXchange or ion-mobility source in `datasets/`, the
registry or the downstream corpus (`novelty.py`: no matches). The nearest
local family is `metabolights_mtbls12824_maxis_centroid_mz_f64`: Bruker maXis
centroid m/z as float64 from a different source. That is a different
representation and width: calibrated floats, not raw uint32 digitizer indices
in TIMS scan layout.
