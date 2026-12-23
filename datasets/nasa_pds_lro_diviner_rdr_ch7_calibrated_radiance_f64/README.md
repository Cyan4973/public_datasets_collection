# LRO Diviner calibrated RDR: channel-7 radiance of lunar nadir soundings (float64)

Calibrated radiance (W m-2 sr-1) of Diviner channel 7 (thermal IR, 25-41 um,
21 detectors), from the Level-4 calibrated RDR collection
`LRO-L-DLRE-4-RDR-V1.0` (NASA PDS Geosciences Node,
`lro-l-dlre-4-rdr-v1/lrodlr_1001`). One sample is one complete 10-minute RDR
table (`YYYYMMDDHHMM_rdr.zip`). It holds the `radiance` value of every channel-7
record flagged as an on-Moon nadir sounding, in stored record order, as
little-endian IEEE 754 float64.

## Source and rights

- Collection root: <https://pds-geosciences.wustl.edu/lro/lro-l-dlre-4-rdr-v1/>.
  The bundle `readme.txt` says the RDR tables (about 300 MB per 10 minutes) are
  stored as ZIP files, and that the PDS3 `.lbl` and PDS4 `.xml` labels describe
  the uncompressed `.tab`.
- Volume `lrodlr_1001` (data_calibrated1) covers 2009-2016, and `lrodlr_1002`
  covers 2017 onward. Only `lrodlr_1001` is used, so volumes are never mixed.
  Every pinned label has `CALIBRATION_SOFTWARE_VER_ID 4.1`,
  `SOFTWARE_VERSION_ID 1.8` and `PRODUCT_VERSION_ID 1`. The download and build
  scripts check this.
- Table layout: `label/dlre_rdr.fmt` (33 columns, 342-byte CRLF records,
  1368-byte header). Activity-flag semantics: RDR SIS
  (`document/diviner_rdr_sis.pdf`, v1.21 2023-10-25) Appendix B.
- License: NASA SMD open-data policy ("information produced from SMD-funded
  scientific research activities be made publicly available"). LRO/Diviner is
  a NASA mission, archived by PDS and served anonymously. The labels and the
  format file state no use restriction. This is the same basis as the accepted
  `nasa_pds_lro_diviner_edr_detector_counts_u16` recipe.

## Selection (discover.sh, scripts/discover_helper.py)

There are 96 targets: days 03, 10, 17 and 24 of every month from 2015-01 to
2016-12. Target k wants the lunar day side when k is even and the night side
when k is odd. It scans that day's 144 ten-minute slots from slot
`(53k + 17) mod 144`, wrapping around, and takes the first product whose PDS3
label meets all of these:

- it has the expected data set and versions;
- it lists `ON MOON` and a `STANDARD NADIR` or `ROTATED NADIR` observation;
- its regime matches: day `LRO:DLRE_CSUNZEN_MAX < 90`, night
  `LRO:DLRE_CSUNZEN_MIN > 90`;
- its zip, lbl and xml appear in `lrodlr_1001_261216.md5`.

If no slot qualifies, a second pass uses a relaxed regime: day_relaxed
`CSUNZEN_MIN < 90`, night_relaxed `CSUNZEN_MAX > 90`. This happened once
(2015-05-03, orbit plane near the terminator, `day_relaxed`). Result: 47 day,
1 day_relaxed and 48 night products, 4,059,474,371 zip bytes and 85,048,488
table rows. `sources.tsv` pins the size and MD5 of each zip, the MD5 of each
label, and the label's geometry summary.

## Conversion

`build.sh` runs `scripts/diviner_rdr.py build`. Stdlib `zipfile` streams the
single `<PRODUCT>_RDR.TAB` member; nothing is extracted to disk. Columns `af`,
`c` and `radiance` are located by name in the table's own `#` column-name
line, and each record is split on `,`.

- Kept records: `c == 7`, `af >= 0`, `af // 100 == 1` (on Moon) and
  `(af // 10) % 10` in {1, 2} (standard or rotated nadir), with any
  instrument-mode digit.
- Dropped records are counted per sample in the index:
  - moving (negative af);
  - not on Moon (limb, off Moon, actuator homed/stowed);
  - on Moon but not nadir;
  - unknown af;
  - radiance fill -9999/-9998.

  In probes, the calibration and stowed views carry radiances near 15-16
  (blackbody/instrument) or about 0 (space). Keeping them would splice a
  second regime into the lunar stream.
- Kept radiance text must match `-?D+.DDDD`, lie within -1000..1000, and
  round-trip on the 1e-4 lattice (`int(digits)/10000 == float(text)`).
  Anything else is fatal.
- Tables keeping fewer than 1,000 values yield no sample (pinned `MIN_KEPT`
  rule, applied by build and verify alike). This skips exactly one pinned
  table: `201601100340` (night), with 441 kept out of 98,448 channel-7 records.
  Its on-Moon records are almost all af 190, observation type x9x
  ("not applicable/unknown", SIS Appendix B), not nadir. The next-smallest
  table keeps 5,040.
- Value = `float(text)` packed `<d`. The `tb` column is a monotone transform
  of radiance and is not emitted. Other channels and geometry columns are not
  emitted either.
- Index rows carry min/max (computed from the stored float64), distinct
  count, float32-exact count, regime, table rows, channel-7 rows, kept
  count and every drop counter.

`verify.sh` (`scripts/verify_samples.py`, which does not import the build
module) re-derives every sample a different way. It parses the zip local
header with struct, inflates with zlib (CRC-32 and size checked), and reads
fields by the fixed `DLRE_RDR.FMT` byte slices (af 172-175, c 200, radiance
241-250). It then checks:

- the bytes match the built samples;
- the index fields, drop counters and manifest totals are right;
- each sample has at least 100 distinct values and a most-common-value share
  of at most 20%;
- both day and night samples are present.

## Probe facts (author phase)

- `201501010000` (night, local time about 3 h): 885,843 rows and 98,427
  channel-7 rows. 90,027 are kept (af 110), with radiance 0.1092..1.5126 and
  4,201 distinct values. The rest are space views (af 350, about 0), blackbody
  views (af 480, about 15.5) and moving records. No fills; qca = 0 throughout.
- `201602101500` (night, near local midnight): 98,448 channel-7 rows. 68,733
  are af 406 (actuator homed/stowed, about 16, dropped) and 26,355 are kept
  (0.1482..4.2882).
- About 0.12-0.15% of kept values are float32-exact. Every radiance field had
  exactly 4 decimals.

## Realized output (build phase)

- 95 samples (47 day, 1 day_relaxed, 47 night) and 7,293,741 values,
  58,349,928 bytes. Kept per table: 5,040..90,027.
- Dropped over the 95 sampled tables: moving 335,580; not on Moon 1,161,006; on Moon
  but not nadir 561,057 (mostly af 190); af unknown 0; radiance fill 0.
- 0.162% of the stored values are float32-exact.
- Day samples: max up to 24.99, median distinct values about 56k. Night
  samples: median p50 about 0.4-1.2, median distinct about 4.8k. A few night
  passes sit just past the dusk terminator (local time about 18 h, CSUNZEN
  90.2-95 deg; e.g. 201610240400 with p99 10.6, max 13.69). There the
  post-sunset surface and sunlit topography are still warm. This is genuine
  lunar signal, not calibration views, which the af filter removes.

## Size

The download is about 4.06 GB of zips plus about 5 MB of labels, under the
5 GB driver cap. The primary output is 58.3 MB, below the ~100 MB downstream
target, because the cap only allows about 96 full zips.

## Files

- `discover.sh`, `scripts/discover_helper.py`: author-time product
  resolution, writes `sources.tsv`.
- `download.sh`: pinned, resumable fetch with size, MD5 and semantic checks.
- `build.sh`, `scripts/diviner_rdr.py`: decoder with a synthetic self-test.
- `verify.sh`, `scripts/verify_samples.py`: independent re-derivation with its
  own self-test.
