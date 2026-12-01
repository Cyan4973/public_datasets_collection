# OpenMPIData 3D phantom MPI receive-coil signal int16 development

## Outcome

Accepted `tuhh_openmpidata_3d_phantom_rx_signal_i16`: raw receive-coil time signals from a preclinical magnetic particle imaging (MPI) scanner, published by the OpenMPIData initiative (TUHH Institute for Biomedical Imaging / UKE Hamburg).

MPI is a tomographic modality of its own. A periodic Lissajous drive field excites superparamagnetic tracer, and the receive coils record the drive-field feedthrough plus the tracer's nonlinear harmonic response. No MPI material exists in the local corpus, the registry or the downstream corpus at any width. The nearest scanner raw-signal families (`mri_kspace`, `ultrasound_rf_channel_data`, `meg`) come from different physics.

## Source and rights

- Source: `https://media.tuhh.de/ibi/openMPIData/data/measurements/{shapePhantom,resolutionPhantom,concentrationPhantom}/3.mdf`. These are the 3D Lissajous sequence files, the same objects that `OpenMPIData.jl` `src/download.jl` fetches.
- Upstream identity: 646,306,777 bytes each, with pinned Last-Modified dates (2019-10-09 21:02:46 / 21:03:41 / 21:04:25 GMT).
- Fetched objects:
  - per file, two byte ranges: head `[0, 96,969,194)` and metadata tail `[646,300,394, EOF)`
  - SHA-256 pins on the head range, the 28,394-byte metadata prefix and the 6,383-byte tail:
    - shape head: `17eda1c34c685051db7bb84bff28a534988fc370251bff09434545237c600cae`
    - resolution head: `5c51adfa89f07d201b9e3b5a2992c40bdee21f748d9fe259259312a8a3929b64`
    - concentration head: `01228474bb9309a355a9a33b58b404b8940d756e29322b1e1188b98e8248c8e8`
  - total download: 290,963,977 bytes.
- License: CC-BY-4.0.
  - The official TUHH OpenMPIData page says: "All data are stored in the MPI Data Format (MDF) ... and are made available under a Creative Commons license CC-BY-4.0." `download.sh` re-checks this sentence.
  - The OpenMPIData.jl documentation independently says: "All MPI data is licensed under the CC BY 4.0 license."
- Citation: Knopp et al., Data in Brief 28 (2020) 104971.
- Safety: phantom measurements only. The operator login string in the files is not emitted.

## Shape and conversion

Each MDF file is HDF5 with superblock v0. `/measurement/data` is a class-0 signed 16-bit little-endian dataset with dims `(2000, 1, 3, 53856)`, stored contiguous and unfiltered at byte 28394 with size 646,272,000.

A pure-stdlib reader (`scripts/mdf_h5.py`) parses each file's own object headers:
- v1 headers with continuation messages;
- dense link storage through a fractal heap and a v2 B-tree;
- a synthetic self-test before every download, build and verify run.

`verify.py` re-derives the data address with an independent message-pattern scan and requires the two results to agree.

Per-file metadata checks:
- scanner Bruker/Philips "Preclinical MPI System", topology FFP;
- base frequency 2.5 MHz, dividers 102/96/99 (frame = lcm = 53,856 samples, 21.54 ms);
- 3 receive channels, `dataConversionFactor` (1, 0), unit `a.u.`;
- all correction and Fourier flags are 0;
- `isBackgroundFrame` is 1 for frames 1000-1999, so frames 0-299 are all foreground.

One sample is one MDF frame: bytes `[28394 + f*323136, +323136)`, copied unchanged as int16 LE in C order `[channel=3][time_sample=53856]`. Frames are never concatenated or split. Volts cannot be recovered (identity conversion, unit a.u.), and the manifest says so.

Excluded inputs:
- the 1D/2D sequences (`1.mdf`, `2.mdf`), rotationPhantom (a later, separate study), backgroundDrift, and the calibration/system-matrix files;
- frames 300-999 (more foreground) and 1000-1999 (empty-bore background), which are never downloaded.

## Accepted output

- Files: 3 (shape, resolution, concentration phantom; 3D sequence)
- Primary samples: 900 (300 per file)
- Values per sample: 161,568 (3 x 53,856)
- Primary values: 145,411,200
- Primary bytes: 290,822,400
- Kept-frame ranges:
  - shape: [-4248, 4960]
  - resolution: [-2722, 2664]
  - concentration: [-2630, 2527]
- Aggregate SHA-256 of the samples in index order: `91972711f09b96d3bca5f73d5e514cb8ec8926382c45a3bc19fe7ad899655db0`
- zlsim breadth: OK. The nearest family is `physionet_tpehg_ehg_i16`, at feature distance 0.0423 and compression loss 0.178, so it is not compression-equivalent.

## Judge checks

- **Mechanics.** `gate.py` passes with no warnings: 145,411,200 values, median 161,568 values, width 16.
- **Reproducibility.** `verify.sh` re-run by the judge passes (pattern-scan address = header-parse address = 28394 in all three files).
  - `build.sh` reads only `.data/downloads`; build and verify contain no network code.
  - The download log shows the current `download.sh` ran end to end with the license check passing. The head SHA-256 values pinned afterward in `openmpi_meta.py` equal the logged hashes, and build and verify enforce them.
- **Bytes.** Inspected with `struct` on frames 0, 1, 150 and 299 of each phantom, per channel:
  - means are near 0, odd-value fraction is 0.50 (full LSB use, no widening), 1.7k-6.8k distinct codes per channel, H0 10.2-12.4 bits, delta entropy 7.3-9.7 bits;
  - three random frames per file are byte-equal to the source range;
  - alignment is right: smooth waveforms (mean |delta| 30-160) at the parsed offset against about 22,000 under a 1-byte shift, zero padding just before the address, and channel 0 continues smoothly across the frame 10 to 11 boundary;
  - frames are not near-duplicates: the residual against the 20-frame mean waveform is 150-220 codes RMS, and the frame-difference entropy is about 10 bits;
  - phantoms are distinct (same-channel correlation 0.30-0.92), and there is no fill.
- **Rights.** The judge opened the downloaded TUHH page and the OpenMPIData.jl docs and `download.jl`: CC-BY-4.0 applies to all OpenMPIData MPI data, and those exact files are named. No credentials appear in any script.
- **Novelty.**
  - `novelty.py --url` (both hosts) and `--terms` ('magnetic particle', OpenMPIData, 'MPI Data Format', Lissajous, Perimag) match only this candidate itself.
  - `--type/--instrument/--archive` return 0/0/0, and the vocabulary has no MPI type.
- **Homogeneity.** One scanner, one sequence, one ADC unit and conversion. Amplitude differences between phantoms reflect tracer content, not gain.
- **Volume.** 900 natural frames (290.8 MB) from a 3,000-frame foreground population, with a near 1:1 download-to-kept ratio.
- **Caveat.** Diversity is limited to three phantom configurations. Two of them are weak signals dominated by feedthrough and noise, which is still genuine MPI raw material.
