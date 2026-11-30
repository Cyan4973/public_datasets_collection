# NIST AMMT Overhang Part X16: coaxial melt-pool camera frames (uint8)

Raw 8-bit frames from the coaxial melt-pool monitoring (MPM) camera of the
NIST Additive Manufacturing Metrology Testbed (AMMT), recorded during the
250-layer laser powder-bed-fusion build "Overhang Part X16" (16 overhang
parts, nickel superalloy 625, 3 July 2019). The camera (Mikrotron EOSens 3CL)
looks through the laser scan optics, so the field of view (120x120 pixels,
8 um pixels, 0.96 mm) follows the laser spot. Each frame shows the
incandescent melt pool, spatter and the cooling track at one laser-trigger
instant (20 us integration, up to 10 kHz).

- Source: NIST Public Data Repository record mds2-2309, version 1.1.1,
  <https://data.nist.gov/od/id/mds2-2309> (DOI 10.18434/mds2-2309).
- License: NIST open license, <https://www.nist.gov/open/license>. The RMM
  record declares this license and `accessLevel = public`, and `download.sh`
  re-checks both. Works of NIST employees are not subject to US copyright
  (17 U.S.C. 105), and the license grants foreign rights to print, publish,
  prepare derivative works and distribute. This record is not Standard
  Reference Data.
- Technical reference: Lane B, Yeung H (2020), J. Res. NIST 125:125027
  (the X4 sibling experiment; the X16 user notes describe only the
  differences).

## Scope and selection

The upstream data holds one ImageJ TIFF stack per layer
(`MPMcamera_L0001.tif` .. `MPMcamera_L0250.tif`, 57k-102k frames each,
276 GB uncompressed). The stacks sit inside ten 3-6 GB zips, as Deflate64
(method 9) members. The recipe never downloads a whole zip. It fetches:

1. the last 128 KiB of each zip (EOCD, zip64 records, central directory),
   which must match the pinned `sources.tsv` (local-header offset,
   sizes and CRC-32 of all 250 members, plus zip size and sha256 from the
   record);
2. per member, the bytes from the local header onward: 2.25 MiB first, then
   0.5 MiB more at a time until the first 1,000 frames decode
   (about 2.4 MB per layer, about 0.6 GB in total).

Selection rule, applied identically in `build.py` and `verify.py`:

- all 250 layers;
- candidate frames at TIFF stack indices `k = 12, 37, 62, ..., 987`
  (`k % 25 == 12`, `k < 1000`). That is 40 per layer, 2.5 ms apart at
  10 kHz. The laser moves about one field of view between kept frames, so
  consecutive samples are correlated but not near-duplicates;
- a candidate is dropped when its maximum pixel value is below 20. These are
  laser-off frames between scan vectors (max of about 11-13, dark field).

The prefix window covers the first 0.1 s of laser time in each layer.
Across the build it varies with layer (alternating scan patterns: odd and
even layers have visibly different compression ratios), part geometry and
overhang height. One sample is one camera frame (14,400 uint8 values,
row-major, top row first): the natural record of the video. The frames are
not tiled or concatenated.

Realized output (build of 2026-11-29): 9,748 frames from all 250 layers
(10,000 candidates minus 252 laser-off drops; 0-2 drops per layer),
140,371,200 bytes. The download was 591,798,315 bytes (zip tails, member
prefixes, record and user notes).

## Value distribution (read this before judging "fill")

In the realized output, 84.1% of pixels are exactly 0 (per-frame deciles
0.80-0.88), 6.8% are 1-9, 8.6% are 10-254 and 0.45% are 255 (per-frame
deciles 0.28%-0.63%; 9,746 of 9,748 frames reach 255). This comes from the source and is not padding. The user notes (section
5.1) document in-line compression in the acquisition FPGA: an 8-pixel group
whose pixels are all below 10 is stored as zero. The remaining pixels show the
saturated melt-pool core, its smooth radiance fall-off, the hot tail, and
residual 8-pixel groups of low-level background. `build_stats.json` records
the global zero and saturation fractions and the full 256-bin histogram.
Each index row records the frame's `zero_fraction` and `saturated_fraction`.

## Decoding

- `scripts/deflate64.py`: pure-stdlib inflate with the Deflate64 changes
  (64 KiB window; length code 285 = base 3 + 16 extra bits; distance codes
  30/31 with base 32769/49153 and 14 extra bits). On a truncated stream it
  returns only output from fully contained symbols.
- `scripts/selftest.py` runs at the start of every build and verify. It
  checks byte-exact zlib round trips (stored, fixed and dynamic blocks) in
  RFC 1951 mode and the prefix property of truncated streams. It also
  decodes a synthetic Deflate64 stream from a small encoder that uses length
  code 285 and distance codes 30/31, and cross-checks that stream with
  `/usr/bin/unzip -p` (Info-ZIP built with `USE_DEFLATE64`).
- `scripts/member.py` checks the local header (name, method 9, CRC and sizes
  against the central directory), decodes, and parses the big-endian TIFF
  IFD. It requires 120x120, 8 bits, 1 sample, no compression and an ImageJ
  `images=N` description. A partial member has no CRC check, so it ties the
  header to the pinned central directory with the exact identity
  `uncompressed_size == strip0 + N*14400 + (N-1)*126`: ImageJ writes one
  126-byte IFD per further image after the pixel data. The identity held on
  every probed layer (1, 11, 17, 76, 144).
- `scripts/verify.py` re-decodes every layer and re-applies the rule. It
  requires the exact sample set and bytes. When unzip with Deflate64
  support is present, it also inflates every prefix with unzip, re-reads
  the strip offset with separate code, and compares all 40 candidate frames
  of every layer.

During authoring, `deflate64.py` and `unzip -p` agreed byte for byte on two
4 MB real prefixes (31 MB of output each; about 18k length-285 and 190k
distance-30/31 symbols each).

## Homogeneity

One build, one camera, a fixed 120x120 window, 8-bit depth and fixed
integration, and only the X16 coaxial MPM TIFF stacks. The recipe excludes
the MPM AVI copies (Lagarith), the layer-camera TIFF/PNG images (a different
camera and modality), the DAQ and XYPT files, and the X4 dataset
(mds2-2233).

## Breadth notes (descriptive)

- measurement_type: `am_meltpool_monitoring_image`
- instrument_line: NIST AMMT coaxial melt-pool camera (Mikrotron EOSens 3CL)
- archive_collection: NIST Public Data Repository, mds2-2309
- novelty: no additive-manufacturing or process-monitoring camera family in
  the local or downstream corpus. The closest 8-bit image families
  (electron counting frames, SPED, fluorescence microscopy) record
  different physical processes. The zlsim breadth gate has not measured it
  yet, so the dark-field-plus-blob statistics could still sit near the
  electron-counting frames.

## Files

- `discover.sh`: re-derives `sources.tsv` from the RMM record and zip tails
  (`--write` to replace).
- `download.sh`: record, notes, zip tails, and member prefixes with sidecars.
- `build.sh` / `scripts/build.py`: write samples, `samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh` / `scripts/verify.py`: run the independent re-derivation and
  checks.
