# OSTM/Jason-2 GDR-D 20 Hz Ku-band altimeter range (int32)

Native int32 20 Hz Ku-band corrected altimeter range from the OSTM/Jason-2
Poseidon-3 radar altimeter. The range is the satellite-to-surface distance,
stored as 0.1 mm counts above a 1,300 km offset. The source is the Final GDR
version "d" (`GDR - Standard dataset`) pass files archived by NOAA NCEI. One
sample is one complete half-orbit pass (about 56 min): the whole
`range_20hz_ku` variable (`time x meas_ind` = n x 20, n about 3,300 one-second
frames), written unchanged in source C order.

## Source and selection

- Archive: <https://www.ncei.noaa.gov/data/oceans/jason2/gdr_d/gdr/>. It has
  one directory per cycle and one netCDF-3 file per pass
  (`JA2_GPN_2PdP<cycle>_<pass>_<start>_<end>.nc`, about 6.4 MB each).
- Product version: the `gdr_d/gdr/` tree holds only GDR-D files (`2PdP`).
  Probes on 2026-12-20 found 0 other files in cycles 001, 020, 100, 180, 260,
  300 and 303, and `discover.sh` checks every listing for cycles 001-303. The
  sibling tree `jason2/gdr/gdr/` is **not** used, because it mixes GDR-D and
  GDR-F (`2PfP`, a different processing baseline). For example, it holds
  only `2PfP` files for cycle 020, and 29 `2PdP` plus 225 `2PfP` files for
  cycle 260.
- Orbit phase: only cycles 001-303, the original reference-mission repeat
  orbit (~1,336 km, 2008-07 .. 2016-10). The interleaved-orbit cycles
  (305-327) and the long-repeat/geodetic cycles (5xx/6xx, at a lower
  altitude, so a different range regime) are excluded.
- Selection (`discover.sh`, recorded in `sources.tsv`): the complete cycles,
  meaning exactly one file for each pass 001-254. On 2026-12-20, 292 of
  the 303 cycles were complete. The recipe takes the first, middle and last
  of them (indices `round(k*(N-1)/2)`), which are **cycles 002, 153 and 303**
  (July 2008, August 2012, September 2016), with all 254 passes each. That is
  762 files. Each 10-day repeat cycle covers the globe between ±66°
  latitude, with ascending and descending passes over ocean, sea ice, land
  and inland water.
- Pinned per file: size, ETag and Last-Modified (from HEAD). NCEI publishes
  no checksums. The `sha256_header` / `sha256_range` columns of
  `sources.tsv` were filled in from `downloads/<id>/observed.tsv` after the
  first download (2026-12-20). `download.sh`, `build.sh` and `verify.sh`
  enforce them.

## Download (range requests only)

Whole files would total about 4.8 GB. The recipe fetches two byte ranges
per file instead:

1. The header prefix, bytes 0-131071. If the header turns out to be longer,
   it is refetched as 0-1048575, then 0-4194303. The probed header
   (cycle 100, pass 050) is 79,824 bytes. The response must be HTTP 206 and
   its `Content-Range` total must equal the pinned size. Only the parsed
   header bytes are kept (`hdr/<stem>.hdr`).
2. Exactly `[begin, begin+vsize)` of `range_20hz_ku`, where begin and vsize
   come from that file's own header. They are never hard-coded, because the
   `time` dimension varies by pass. The response must be HTTP 206 with
   exactly vsize bytes (`ku20/<stem>.range_20hz_ku.be`).

The transfer is about 762 x (128 KiB + ~262 KB), roughly 296 MB. Transient
NCEI errors (502s were seen while probing) are retried: curl
`--retry 10 --retry-all-errors`, plus 6 outer tries per file with growing
back-off.

## Decode

`scripts/nc3hdr.py` is a small pure-stdlib netCDF-3 header parser. It
handles the classic `CDF\x01` format and the 64-bit-offset `CDF\x02` format,
and rejects CDF-5 and HDF5. It detects truncated prefixes, so the caller can
fetch a longer one. Each header must carry:

- the pinned global attributes: `OSTM/Jason-2`, `Poseidon-3`,
  `GDR - Standard dataset`, `CNES`/`SALP`, `CF-1.1`, and `cycle_number` /
  `pass_number` equal to the file name;
- `range_20hz_ku` as a non-record `int` variable with dimensions (time,
  meas_ind = 20), `_FillValue` 2147483647, `add_offset` 1300000.0,
  `scale_factor` 0.0001, `units` m, and `vsize = time*20*4`, with no
  overlap with other variables.

`scripts/jason2_range.py selftest` writes synthetic CDF-1 and CDF-2 files
and checks parsing, begin/vsize, padding, truncation at every cut,
rejection of bad magic or versions, file name/cycle/pass checks, the block
decode, and the drop and degeneracy rules. It runs before every download,
build and verify.

## Values and missing data

- The stored int32 is emitted unchanged (big-endian to little-endian).
  Range in metres = 1,300,000 + v x 1e-4. The probed pass held valid values
  395,135,399 .. 559,021,513 (1,339.5 .. 1,355.9 km), median |delta| 5,788
  counts and 45,571 distinct values out of 65,440. The upper bytes change
  within every pass.
- `_FillValue` 2147483647 marks invalid measurements (land, continental ice,
  tracker loss) and is kept in place as the native sentinel. It typically
  comes in long runs, about 30% on the probed pass. `fill_count` and
  `fill_fraction` are recorded per sample, and fill is excluded from the
  value statistics.
- Drop rule, shared by build and verify: a pass is dropped when more than 80%
  of its values are fill, or when it has fewer than 1,000 non-fill values.
  Dropped passes are listed in `filtered/<id>/ingest_stats.json`.
- Kept passes must have at least 500 distinct valid values and a nonzero
  spread, and every non-fill value must lie inside 1,250-1,450 km.
  Duplicate samples are fatal.
- `references` (the L1/L2 library and processing pilot versions, all within
  GDR-D) is recorded per file in `observed.tsv`, and the counts are
  summarized in `ingest_stats.json`. Each selected cycle has one uniform
  value: cycle 002 `L1 V3.1 / L2 V4.2p1 / Pilot V3-4-1p2`, cycle 153
  `L1 V3.1 / L2 V4.2p1p4p6 / Pilot V3-4-1p2p3p4p5`, cycle 303
  `L1 V4.5p1 / L2 V5.3p9p10 / Pilot V4-5p1`. All three are labelled
  `GDR - Standard dataset`, version d (`2PdP`), and `range_20hz_ku` has the
  same layout and attributes in each. The cycle 303 software is a later
  ground-segment release, though, so small processing differences between
  the 2008/2012 and 2016 passes cannot be ruled out.

## Output

- `samples/<id>/jason2_gdr_d_range_20hz_ku_i32/c<cycle>_p<pass>.i32`: raw
  little-endian int32 files of n x 20 values.
- `index/<id>/samples.jsonl`: one row per sample with shape, cycle, pass,
  source file, source begin/vsize/sha256, sample sha256 and fill/valid
  statistics.
- Realized (build of 2026-12-20): 762 samples. The drop rule removed no
  pass. 49,019,680 values, 196,078,720 bytes; 2,941-3,313 one-second frames
  (58,820-66,260 values) per pass, median 64,900. Overall fill fraction
  0.316. Valid values 350,926,247 .. 561,489,821 (1,335.09 .. 1,356.15 km).
  The download stored 257,319,281 bytes; whole files would total
  4,761,962,488 bytes.

## License

The files' `institution` is CNES (processing center SALP; reference
document *OSTM/Jason-2 Products Handbook*, SALP-MU-M-OP-15815-CN).
OSTM/Jason-2 was a NASA/NOAA/CNES/EUMETSAT mission. The products are
CNES-processed, so no U.S. public-domain claim is made. NOAA NCEI
distributes them with public access. The ISO record
`gov.noaa.nodc:OSTM-Jason2-xGDR` (NCEI Accession 0043269) gives
`accessLevel: public`, and its only use constraint is a citation request:
"Cite as: NOAA/NESDIS Office of Satellite and Product Operations;
NOAA/NESDIS Office of Satellite Data Processing and Distribution (2008).
OSTM/Jason-2 Level-2 Geophysical Data Records (GDR), 2008 to 2019. ...". It
adds "Distribution liability" and "Use liability" disclaimers and states no
use or redistribution restriction. This is the same rights basis as the
accepted `ncei_jason3_sgdr_ku_power_waveform_i32`. Keep the NCEI citation
and the CNES attribution.

## Relation to existing recipes

The nearest local family is `ncei_jason3_sgdr_ku_power_waveform_i32`. It
comes from a different satellite (Jason-3) and a different product (S-GDR),
and holds a different quantity: 104-gate echo power waveforms, which are
small counts below 2^21. This recipe holds the retracked range itself, a
smooth orbit-driven fixed-point series spanning about 1.6e8 counts per pass,
with cm-level 20 Hz noise.

## Scripts

- `discover.sh`: regenerates `sources.tsv` with metadata requests only.
- `download.sh`: header and block range GETs with validation.
- `build.sh`: decodes the local files and writes the samples, the index and
  the ingest statistics.
- `verify.sh`: re-derives every sample on an independent byteswap path,
  compares the bytes, and re-checks the drop rule, the statistics, the index
  and the manifest totals.
