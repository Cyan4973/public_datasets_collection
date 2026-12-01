# OpenMPIData 3D phantom MPI receive-coil signals (int16)

Raw receive-coil time signals from a preclinical **magnetic particle imaging**
(MPI) scanner (Bruker/Philips FFP system, UKE Hamburg), published by the
OpenMPIData initiative of the TUHH Institute for Biomedical Imaging under
CC-BY-4.0.

- Source: <https://media.tuhh.de/ibi/openMPIData/data/measurements/>
  (`shapePhantom/3.mdf`, `resolutionPhantom/3.mdf`,
  `concentrationPhantom/3.mdf`, the 3D Lissajous sequence of each phantom)
- License: CC-BY-4.0. The official page
  <https://www.tuhh.de/ibi/open-science/open-mpi-data> states: "All data are
  stored in the MPI Data Format (MDF) [...] and are made available under a
  Creative Commons license CC-BY-4.0." `download.sh` re-checks this sentence.
- Citation: Knopp, T. et al., OpenMPIData: An initiative for freely accessible
  magnetic particle imaging data, Data in Brief 28 (2020) 104971.

## Material

Each MDF file is HDF5 (superblock v0) with `/measurement/data` stored
contiguous and unfiltered as signed 16-bit little-endian integers, dims
`[frames=2000, periods=1, channels=3, samples=53856]`. One frame is one
drive-field cycle (21.5424 ms at 2.5 MS/s, dividers 102/96/99, 12 mT per
axis). It holds the induced voltage in the x/y/z receive coils: drive-field
feedthrough plus the tracer's nonlinear harmonic response.
`/acquisition/receiver/dataConversionFactor` is `(1, 0)` for all three
channels and the unit is `a.u.`. The values are raw ADC codes and cannot be
converted to volts from the file.

`/measurement/isBackgroundFrame` marks frames 0-999 as phantom (foreground)
and 1000-1999 as empty-bore background in all three files. This recipe keeps
the **leading 300 frames of each file** (all foreground). Background frames
are never downloaded.

## Samples

- One sample = one MDF frame = `3 x 53,856` int16 values (323,136 bytes),
  channel-major as stored (C order `[channel][time_sample]`), copied byte for
  byte. Frames are never concatenated or split.
- 3 files x 300 frames = **900 samples, 290,822,400 bytes**.
- Series `openmpi_3d_phantom_rx_signal_i16`. Index rows carry `phantom`,
  `frame_index`, `source_byte_offset`, `min`/`max`, per-channel ranges and
  `sha256`.

## Statistics probed during authoring

Probed on frames 0, 1, 2, 500 (and background frame 1500, for comparison
only):

| file | value range | order-0 H (bits/value) | delta H | H(frame f+1 - frame f) | identical values between adjacent frames |
|---|---|---|---|---|---|
| shape | about -4000..4570 | 12.10 | 9.52 | 10.1 | 0.1-0.2 % |
| resolution (frame 0 vs 1, checked on the built output) | -2329..2138 | 11.15 | 8.20 | 10.0 | 0.15 % |
| concentration | about -2200..2160 | 11.07 | 8.11 | 10.2 | 0.1-0.2 % |
| (shape, background frame 1500) | -2203..2000 | 11.10 | 8.15 | n/a | n/a |

Adjacent frames repeat the same periodic drive-field response, but they are
**not** bit-identical apart from the LSB. The frame-to-frame difference has
about 10 bits of entropy per value (receiver noise of several hundred codes),
more than the within-frame delta entropy. The resolution- and
concentration-phantom signals are weak: their amplitude ranges are close to
the empty-bore background, so their frames are dominated by feedthrough and
noise. Realized kept-frame ranges (all 300 frames): shape [-4248, 4960],
resolution [-2722, 2664], concentration [-2630, 2527].

## Pipeline

- `download.sh`: checks the license page, then for each file checks HEAD
  (200, `Content-Length 646306777`, pinned `Last-Modified`,
  `Accept-Ranges: bytes`). It fetches the 6,383-byte HDF5 metadata tail written
  after the data block (bytes 646300394-EOF, SHA-256 pinned), then the 28,394-byte
  metadata prefix (SHA-256 pinned). From these it re-derives the
  `/measurement/data` address, shape, dtype and layout with
  `scripts/mdf_h5.py` and checks them, and only then requests the payload up
  to the end of frame 299. Resume is manual: `curl -C -` cannot be combined
  with `-r`, because `-C` overrides the range. Each chunk must come back as an
  exact `206` with the requested `Content-Range` before it is appended. The
  full head-range SHA-256 (bytes 0-96969193, metadata prefix + frames 0-299)
  is pinned in `scripts/openmpi_meta.py` from the 2026-11-30 download and
  checked by `download.sh`, `build.py` and `verify.py`. Realized download:
  290,963,977 bytes (3 x 96,969,194 head + 3 x 6,383 tail + license page).
- `build.sh`: synthetic-input self-test of the HDF5 reader, then
  `scripts/build.py`. It rechecks the hashes and all MDF metadata, then writes
  the frames, `samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh`: `scripts/verify.py` re-derives the data address a second way
  (a scan for the dataspace and contiguous-layout messages in the metadata
  prefix, exactly one match each) and requires it to agree with the
  object-header parse. It then byte-compares every sample with its source
  frame, re-hashes, and rechecks min/max. It rejects constant channels, frames
  with fewer than 1,000 distinct values or one value covering more than 5 %,
  duplicate frames, stray files, and a mismatch with the manifest
  `sample_count`/`total_size_bytes`.

## Scope and caveats

- Only the three 3D measurement files. The 1D/2D sequences (`1.mdf`,
  `2.mdf`), `rotationPhantom`, `backgroundDrift` and the calibration
  (system-matrix) files are excluded: they use different sequences, or
  frequency-domain storage.
- 900 of the 3,000 available foreground frames are kept to stay near 300 MB.
  Frames 300-999 are more realizations of the same periodic regime.
- The 1-D smooth-waveform shape could resemble audio-like families at 16
  bits. Only the post-build similarity gate can show whether the exact
  53,856-sample periodicity sets it apart.
