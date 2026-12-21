# R2R SeaSPY marine magnetometer total-field float64 development

## Outcome

Accepted `r2r_seaspy_marine_magnetometer_total_field_f64`. It holds the scalar total geomagnetic field F (nT) from Marine Magnetics SeaSPY/SeaSPY2 Overhauser magnetometers towed behind R/V Roger Revelle, R/V Sally Ride and R/V Falkor, taken from raw transceiver logs archived by the Rolling Deck to Repository (R2R) program.

The corpus already holds the geomagnetic field as vector components: USGS observatory X/Y/Z minute values (f32), GRACE-FO fluxgate B_NEC (f64) and Juno FGM (f64). This family adds a ship-towed scalar total intensity, read at 1 Hz from an Overhauser resonance sensor, with seafloor crustal anomalies on top of the main field. It is new content in a known modality (`new_content_same_modality`), not a new modality. It is distinct from the two accepted R2R recipes, which use other devices and other files (Sally Ride CTD winch tension i16, Sikuliaq BGM-3 gravimeter u16).

## Source and rights

- Source: R2R fileset API `https://service.rvdata.us/api/fileset/?device_type=magnetometer` (285 magnetometer filesets). Each pinned fileset URL `https://service.rvdata.us/data/cruise/<cruise>/fileset/<fileset>` answers 303 to a Globus HTTPS BagIt `tar.gz`.
- Pinned: 12 raw SeaSPY bags, 135,052,119 tar.gz bytes, 161 payload members (18 empty), 846,292,674 uncompressed log bytes. Exact Content-Length is enforced. R2R publishes no tarball checksum, so integrity rests on the BagIt tag-manifest md5s and the per-member md5s pinned in `files.tsv`.
- License: every pinned bag's `bag-info.txt` reads `R2R-License: Creative Commons - Public Domain Mark 1.0`. This is checked from a 64 KB range GET before each fetch, again on the full bag, and again at build and verify. The 44 readable SeaSPY bags marked CC BY-NC-SA 3.0 are excluded.
- Excluded public-domain bags, each with a stated reason:
  - FK190709, FK190726, FK200110 and FK200122: the Falkor logger truncates records. The judge probed FK190709 and found 37 complete readings out of 3,391.
  - FK161229: a BOB table export.
  - FK151005: a 1.1 GB CSV.
  - AR35-04 and AT37-05: WHOI CSV, format 100160, multi-GB.
  - FKt*: other formats.
  - Processed `r2rmag` products are not used.

## Shape and conversion

Each natural record is one daily raw transceiver log. Four R2R logger formats (100040, 100050, 100062, 100145) wrap the identical 64-byte SeaSPY reading `*YY.DDD/hh:mm:ss.s F:FFFFFF.FFF S:SSS D:+DDD.Dm  L0 MMMMms Q:QQ`. Only the logger prefix differs: unix time, ISO-8601, or CSV date/time with GPS appended.

A reading is kept iff the full template matches, Q is 99, and 15,000 ≤ F ≤ 75,000 nT. Kept F decimals become correctly rounded IEEE-754 float64 values, written little-endian in file order. There is no resampling, gap filling or de-duplication, and GPS positions are not emitted. Logs with fewer than 1,000 kept readings are dropped whole.

float32 cannot represent the 8-significant-digit 0.001 nT values (spacing 0.004 nT near 45,000 nT), so float64 is the narrowest exact float.

## Accepted output

- Source members scanned: 161. Dropped whole: 25 (18 empty, the rest startup logs or logs with fewer than 1,000 kept readings).
- Complete readings: 7,656,868. Dropped Q<99: 70,962. Dropped out of range: 24.
- Primary samples: 136
- Primary values: 7,585,229
- Primary bytes: 60,681,832
- Values per sample: min 2,856, median 62,330, max 86,480
- Value range: 30,273.079 to 52,355.028 nT
- Cadence: 1 s in 130 logs, 0.5 s in 4, 3 s in 1, 5 s in 1 (index metadata only)
- Values per cruise:

  | Cruise | Values |
  |---|---|
  | RR2003 | 2.23M |
  | SR1806 | 1.53M |
  | RR1709 | 1.52M |
  | SR2302 | 0.72M |
  | FK210206 | 0.52M |
  | SR2002 | 0.42M |
  | FK201228 | 0.21M |
  | RR1807 | 0.18M |
  | RR1718 | 0.15M |
  | RR1719 | 0.09M |
  | FK210922 | 15,285 |
  | SR1802 | 2,878 |

- Aggregate SHA-256 of the samples concatenated in index order: `2b1ac8c90484c38ef7a416f02f407e420ca3f7ff3caa9bc5fb65f3800a721033`
- Strict v2 (driver): STRONG. Nearest family is `tr_train:joint_angles_f64` at fdist 0.252 (d_bf 0.43, not a clone). best_bf 5.75 with top operation `zl.delta_int`, production gap -16.0%. No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings. `verify.sh`, run by the judge: PASS. It checked 161 members and confirmed 136 samples, 60,681,832 bytes and 7,585,229 values.
- **Independence:** build.sh reads only local bags. The verifier does not use the builder's regex or helper module and works in integer milli-nT. No credentials appear in any script.
- **Bytes:** all 136 samples decoded with `struct`:
  - Per-sample median step is 0.075-0.49 nT.
  - 71-99% of values in a sample are distinct; zero steps are 0.06-0.33%.
  - No 32-value window repeats across samples.
  - Only about 0.8% of values survive a float32 round trip.
- **Independent re-parse:** four members (RR2003, SR1806, FK201228, SR2302) were re-parsed with a Decimal line and field parser, and agree with the stored bytes. Where they differ, the recipe is right: it correctly keeps a complete reading that follows serial noise on the same line.
- **Raw text:** lines from all four logger formats were inspected and carry the identical template.
- **Rights:** `bag-info.txt` was read from all 12 local bags, and the R2R API record for fileset 131778 was cross-checked.
- **Novelty:** `--terms`, `--type/--instrument/--archive` and `--vocabulary` were run. `--url` crashes on an unrelated corpus URL (a tool bug), so manifests were grepped for `rvdata` instead.
- **Minor observations (not blocking):**
  - The Q:99 rule also drops plausible Q:89 readings, which make up 45-66% of RR1807 20180601/20180604. This is the documented missing-value policy.
  - Rare Q:99 transient spikes (for example 26 steps over 500 nT in FK201228 20210112) are kept as genuine raw output.
  - Six logs run at a non-1 s cadence (about 2.8% of values), with step statistics inside the 1 s spread.
  - The card's `new_modality` label overclaimed; it is relabelled `new_content_same_modality`.
