# MOSAiC Riegl VZ-1000 TLS: per-point echo reflectance, int16 (0.01 dB)

**Source:** NSF Arctic Data Center, *High-Resolution Repeat Topography of
Drifting Ice Floes in the Arctic Ocean from Terrestrial Laser Scanning
Collected on the MOSAiC Expedition* (Clemens-Sewall, Polashenski et al., 2022),
doi:10.18739/A20863712.
**License:** CC0 1.0. EML `intellectualRights`: "This work is dedicated to the
public domain under the Creative Commons Universal 1.0 Public Domain
Dedication." `download.sh` re-fetches the EML and checks this text.

## Material

A Riegl VZ-1000 (1550 nm) terrestrial laser scanner on a tripod scanned the
snow-covered sea ice of a drifting MOSAiC floe from several positions per day
between 2019-10-18 and 2020-05-09. RiSCAN PRO exported every SingleScan as an
uncompressed LAS 1.4 file (`rdbconvert 1.4.1`, point format 1, 34-byte
records). Each record holds the 28-byte PDRF-1 core plus three RIEGL extra
bytes, all int16: Amplitude [dB], **Reflectance [dB]** and Deviation.

This recipe emits only **Reflectance**, the calibrated echo reflectance: echo
amplitude relative to a white diffuse target at the same range, in 0.01 dB as
stored. Over snow and ice at grazing incidence it is mostly negative (around
-15 dB). Near-field returns, reflector posts and infrastructure can be
positive.

Fields left out:
- Amplitude: Reflectance plus a range-dependent offset, so a sibling clone.
- LAS Intensity: a remap of Amplitude.
- Deviation, coordinates and GPS time.

## Scope and selection

- The archive's `mosaic_lidar_archive/` holds 48 RiSCAN projects: Snow1 20,
  ROV 24, RS 3, met 1. Together they contain 306 single-scan LAS files of
  262-794 MB each (181 GB in total).
- One scan per project: the lowest ScanPos number.
- Two projects (`mosaic_01_060220`, `mosaic_01b_061219`) are byte-identical
  under both `ROV/` and `Snow1/`. Matching filename timestamp, point count,
  size and header digest identify them. The Snow1 copy is kept, which leaves
  **46 unique scans**.
- The separate SALVO Elson Lagoon scans and the older stand-alone ROV/RS
  subsets (A2901ZH4K, A25717P9Q) are not used.
- `discover.sh` documents the resolution. `sources.tsv` pins, per scan:
  - the URL (percent-encoded; file names contain spaces)
  - total size, ETag and Last-Modified
  - header point count and creation date
  - sha256 of the header and VLR bytes 0-1059
  - the prefix sha256, filled from the first driver download (2026-12-16) and
    now enforced by download.sh, build.sh and verify.sh

### Bounded prefix (not a sector)

A full scan is about 600 MB of which only 6% is Reflectance, and all 46 full
scans would be about 27 GB. So each sample is the **first 1,500,000 delivered
records** of one scan, fetched with one HTTP range request of 51,001,060 bytes.
That is 6-11% of the scan's 13.4-23.2 M points.

The delivered order is **not acquisition order**. Probes of
`Snow1/mosaic_01_030520 ScanPos001` showed:
- 1,000-record chunks are spatially tight: a few cm to 2 m extent past the
  first chunk.
- GPS time inside each chunk jumps back and forth over several seconds, with
  ~0.033 s line steps.
- The first and last chunks are sparse and span hundreds of metres.

This is the RiSCAN/RDB spatial-index (octree-like) export order. A prefix is
therefore a few coarse overview nodes followed by complete fine blocks from the
first part of the spatial traversal. In the probed scan that is roughly the
south-west part of the scene, from the far field in to the near-scanner snow
surface. It is a deterministic, bounded subset of one natural record (one
single scan). It is not an azimuth sector, and the build does not reorder it.

## Output

- One series, `mosaic_tls_reflectance_i16`: 46 samples × 1,500,000 int16
  values = 69,000,000 values, 138,000,000 bytes.
- Samples are written to
  `samples/<id>/mosaic_tls_reflectance_i16/<YYMMDD_HHMMSS>_<site>_<project>_ScanPos<NNN>.reflectance_i16.bin`.
- Value i is the Reflectance of delivered record i (record bytes 30-31,
  copied unchanged).
- The index adds min/max, distinct count, no-data count, sha256 and source
  provenance.

## Validation

- `download.sh`:
  - every response is a 206 with the expected Content-Range start and the
    pinned total size and ETag, and carries the requested byte count
  - resume works by appending sub-ranges
  - each completed prefix is fully header-validated: LASF and 1.4, PDRF 1,
    34-byte records, offset 1060, software and system id, no EVLRs, the
    extra-bytes order Amplitude/Reflectance/Deviation as int16 with scale 0.01,
    Reflectance no_data -32768, pinned point count, date and header digest
- `build.sh` re-validates and extracts. A sample fails if any of these hold:
  - fewer than 200 distinct values
  - one value fills more than 20% of it
  - -32768 no-data sentinels exceed 5% (they are kept verbatim and counted)
  - it is constant
- `verify.sh` uses an independent parser and `struct.iter_unpack` over the
  whole record layout, compares every value, and checks digests, index fields
  and manifest totals. Value ranges are deliberately not asserted.

## Running

```
bash staging/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/download.sh   # ~2.35 GB
bash staging/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/build.sh
bash staging/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/verify.sh
```

`DATA_DIR` (default `.data`) is honoured. Logs go to `$DATA_DIR/logs/<id>/`.
