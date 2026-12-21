# R2R Marine Magnetics SeaSPY towed magnetometer: raw total field (float64)

Per-reading scalar total geomagnetic field **F** (nT) from Marine Magnetics
SeaSPY / SeaSPY2 Overhauser towfish behind US research vessels (R/V Roger
Revelle, R/V Sally Ride, R/V Falkor). The values come from the raw
transceiver ASCII logs archived by the Rolling Deck to Repository (R2R)
program. There is one little-endian float64 sample per daily raw log.

## Source and license

- R2R fileset API: `https://service.rvdata.us/api/fileset/?device_type=magnetometer`
  (285 filesets, 77 raw SeaSPY/SeaSPY2 with a size).
- Each fileset is a BagIt `tar.gz` reached from
  `https://service.rvdata.us/data/cruise/<cruise>/fileset/<fileset>`, which
  answers 303 to the R2R Globus HTTPS endpoint.
- License is set **per bag** in `bag-info.txt`. All 12 pinned bags say
  `R2R-License: Creative Commons - Public Domain Mark 1.0`. The 44 readable
  SeaSPY bags that say `Attribution-NonCommercial-ShareAlike 3.0 (CC BY-NC-SA 3.0 US)`
  are excluded. `download.sh` re-checks the license from a 64 KB range GET
  before each fetch, then again on the full bag.

## Pinned selection (`sources.tsv`, `files.tsv`)

| cruise | fileset | vessel | R2R format | model | tar.gz bytes | logs |
|---|---|---|---|---|---|---|
| RR2003 | 144103 | Revelle | 100040 | MarineMagnetics SeaSPY | 65,002,889 | 39 |
| SR1802 | 131770 | Sally Ride | 100050 | Marine Magnetics SeaSPY | 71,488 | 4 |
| SR1806 | 131778 | Sally Ride | 100050 | Marine Magnetics SeaSPY | 17,028,092 | 42 |
| SR2002 | 140066 | Sally Ride | 100050 | Marine Magnetics SeaSPY | 4,830,146 | 8 |
| SR2302 | 154291 | Sally Ride | 100050 | MarineMagnetics SeaSPY | 7,666,755 | 12 |
| RR1709 | 124393 | Revelle | 100062 | Marine Magnetics SeaSPY | 16,371,917 | 20 |
| RR1718 | 128302 | Revelle | 100062 | Marine Magnetics SeaSPY | 1,549,148 | 6 |
| RR1719 | 127032 | Revelle | 100062 | Marine Magnetics SeaSPY | 1,062,741 | 4 |
| RR1807 | 132539 | Revelle | 100062 | Marine Magnetics SeaSPY | 2,957,178 | 5 |
| FK201228 | 143478 | Falkor | 100145 | Marine Magnetics SeaSPY2 | 4,936,109 | 8 |
| FK210206 | 143454 | Falkor | 100145 | Marine Magnetics SeaSPY2 | 13,210,130 | 12 |
| FK210922 | 145895 | Falkor | 100145 | Marine Magnetics SeaSPY2 | 365,526 | 1 |

Totals: 135,052,119 tar.gz bytes, 161 payload members (18 of them empty),
846,292,674 uncompressed log bytes. `discover.sh` regenerates both tables
(metadata requests only).

Public-domain bags excluded on purpose:
- FK190709, FK190726, FK200110, FK200122: the 2019–2020 Falkor logger cuts
  more than 98% of readings to `F:0dd X:...`, and most of the remaining ones
  lack the Q field. FK200122 also repeats the FK200110 payload.
- FK161229: a BOB software table export, not transceiver lines.
- FK151005: a 1.1 GB CSV.
- AR35-04 and AT37-05: WHOI CSV in format 100160, several GB.
- FKt*: formats 100588 and 100589 (`.mms`, `.csv`).
- The processed product (format 100146) and R2R's processed `r2rmag`
  products are not used. This recipe takes raw readings only.

## What is emitted

All four pinned formats carry the same SeaSPY transceiver reading; only the
logger prefix differs (unix time, ISO-8601 time, or CSV date,time with GPS
appended):

```
1518655651.705 *18.046/00:47:30.2 F:045355.949 S:145 D:+000.0m  L0 1278ms Q:99
2020-11-05T03:46:55.517955Z *20.310/03:46:54.0 F:041938.927 S:185 D:+008.2m  L0 0965ms Q:99
10/08/2021,12:54:42.696,*21.281/12:54:41.5 F:042125.685 S:168 D:+000.0m  L0 0466ms Q:99  X:662990.8 Y:2694943.2 Z:12N x:-109.393159 y:24.359240
```

- `build.sh` streams each bag with `tarfile 'r|gz'` and extracts nothing to
  disk. It checks every member's size and md5 against `files.tsv`, then finds
  every complete reading matching the 64-byte template
  `*YY.DDD/hh:mm:ss.s F:FFFFFF.FFF S:SSS D:±DDD.Dm  L0 MMMMms Q:QQ`.
- A reading is **kept** iff `Q:99` (maximum signal quality) and
  15,000.000 ≤ F ≤ 75,000.000 nT. That drops lock failures `F:000000.000`,
  wild values during lock acquisition, truncated `F:060 X:...` records,
  readings corrupted by serial noise, self-test text, and Q < 99. In probe
  logs, Q:99 readings sit 0.05 nT from their neighbours' midpoint, against
  thousands of nT for Q ≤ 79.
- F is parsed as a decimal and stored as the correctly rounded IEEE-754
  float64, little-endian, in file order. Values are never resampled, gap-filled
  or de-duplicated.
- One sample per daily log: `samples/<id>/seaspy_total_field_nt_f64/<cruise>_<log>.f64`.
  A log is dropped whole if it keeps fewer than 1,000 readings or a constant
  field. Every decision is listed in `filtered/<id>/file_decisions.tsv`.
- Index rows add `cruise_id`, `fileset_id`, `r2r_format_id`, `device_model`,
  `source_member`, `source_md5`, `cadence_s_median` (1 s in 130 of 136
  kept logs; 0.5 s in 3 SR2302 logs and 1 FK201228 log, 3 s in 1 SR1802 log,
  5 s in 1 FK210206 log), `measurement_ms_mode`, `min`/`max` taken from the stored
  doubles, and `sha256`. These are metadata only.
- Only single-sensor `F:` readings occur, with no gradiometer `F[`/`R[`
  (the counts are recorded), so there are no sibling series.

## Width

The transceiver prints F with 6.3 fixed-point digits: 8 significant digits
at 0.001 nT resolution. float32 cannot represent these values (its spacing
near 45,000 nT is 0.004 nT), so float64 is the narrowest float that keeps
the source exactly. Integer picotesla in int32 would be a local
re-encoding. This is the same choice as other accepted fixed-decimal f64
families.

## Realized output

136 samples, 7,585,229 values, 60,681,832 bytes (min 2,856, median 62,330,
max 86,480 values per sample). Values span 30,273.079 to 52,355.028 nT. Of
161 members, 25 were dropped whole (18 empty, the others startup logs or logs
with fewer than 1,000 kept readings). Overall 70,962 complete readings had
Q < 99 and 24 were out of range, and all were dropped. Values per cruise:
RR2003 2.23M, SR1806 1.53M, RR1709 1.52M, SR2302 0.72M, FK210206 0.52M,
SR2002 0.42M, FK201228 0.21M, RR1807 0.18M, RR1718 0.15M, RR1719 0.09M,
FK210922 0.02M, SR1802 0.003M.

## Verification

`verify.sh` uses its own parser, which has no regex. It checks every ` F:`
occurrence against the byte template and parses F as integer milli-nT. It then
re-applies the same keep policy and requires the following:
- sample files are byte-identical to `mnt / 1000` as doubles, and every value
  lies on the 0.001 nT lattice;
- index geometry, sha256 and min/max all match;
- the set of kept logs matches;
- manifest `sample_count`/`total_size_bytes` match the output;
- the floors hold;
- there are no constant, near-constant (< 50 distinct values or < 0.1 nT
  span) or duplicate samples.

## Scripts

- `discover.sh`, `scripts/discover.py`: how the selection was resolved.
- `download.sh`, `scripts/mag_download_check.py`: range-GET license gate,
  resumable curl into `.part`, exact Content-Length, then a full streaming
  check of every bag (tag manifests, per-member md5, readings present).
- `build.sh`, `scripts/mag_build.py`
- `verify.sh`, `scripts/mag_verify.py`
- `scripts/r2r_bag.py`: shared bag/tag helpers, eligibility rules and the
  reading regex. The verifier does not use it.
