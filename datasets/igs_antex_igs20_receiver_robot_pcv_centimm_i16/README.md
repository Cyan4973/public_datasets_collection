# IGS20 ANTEX receiver-antenna phase-centre variations (absolute ROBOT), int16 centi-mm

`igs20.atx` is the official IGS antenna phase-centre model. It is an ANTEX 1.4
text file published weekly by the IGS Central Bureau under
<https://files.igs.org/pub/station/general/>. A receiver-antenna entry gives,
for each calibrated GNSS frequency, the phase-centre offset (NORTH / EAST / UP)
and the phase-centre variation (PCV): the carrier-phase correction in mm as a
function of azimuth and zenith distance. This recipe collects the
azimuth-dependent PCV grids of every absolute robot calibration
(`METH ROBOT`) in the file.

## Scope

- Pinned file: `igs20_2447.atx.gz` (GPS week 2447), 7,795,721 bytes, SHA-256
  `029c63c947218a6239c5006369dfea1d0407f4a6965ee5d3bb2d928a9f0b7e15`.
  `download.sh` falls back to `pcv_archive/igs20_2447.atx.gz` once the week is
  superseded. The un-numbered `igs20.atx` moves every week, so it is not used.
- The file has 936 antenna entries: 424 satellite, 512 receiver. Receiver
  entries by method: 374 ROBOT, 80 FIELD, 37 COPIED, 14 CONVERTED, 7 CHAMBER.
- Selection (one regime): receiver entries (TYPE / SERIAL NO columns 21-60
  blank), `METH` = `ROBOT`, `DAZI` = 5.0 and `ZEN1/ZEN2/DZEN` = 0/90/5. All 374
  ROBOT receiver entries meet the grid condition.
- Calibrating agencies (`METH / BY / # / DATE` columns 21-40, recorded per
  sample as `calibration_agency`) of the 333 kept entries: Geo++ GmbH 315,
  Geoscience Australia 8, IfE (Univ. Hannover) 7, SenStadt Berlin 2, NGS 1.
  All are `METH ROBOT` absolute robot calibrations on the same DAZI 5 / ZEN
  0-90-5 grid in the same unit, so they form one regime.
- Duplicate calibration blocks: ANTEX re-publishes one calibration set under
  several system codes for the same carrier frequency. The entry COMMENT lines
  say so, e.g. `PCV #a 001 #c 004 #s 004 | G01 E01 J01 S01 C01`. Within each
  entry, a frequency block whose 1,387 values repeat an earlier block of the
  same entry is dropped; the first occurrence in file order is kept. Among the
  kept entries 1,586 blocks are dropped and 1,925 distinct blocks are kept.
- Exact duplicate entries (checked after block de-duplication): 41 of the 374
  entries have a de-duplicated value block byte-identical to an earlier entry.
  These are rebranded antennas that publish one calibration, e.g. `PRNI20AR`,
  `TPMTPS76`, `EFIF6` and `GMTSG20AR` all equal `CHCI76`, and `LEIFLX100`
  equals `GMXZENITH06`. They are dropped (first in file order kept) and listed
  in `filtered/<id>/duplicate_entries.tsv`.
- Realized output: **333 samples, 1,925 blocks, 2,669,975 values, 5,339,950
  bytes**. Median 5,548 values (4 distinct blocks). Range 1 to 10 distinct
  blocks, i.e. 1,387 to 13,870 values per sample. Value range -2085..3055
  centi-mm.

## Output

- One series, `receiver_robot_pcv_centimm_i16` (primary, `native_numeric`,
  int16 LE).
- One sample per antenna entry, `samples/<id>/receiver_robot_pcv_centimm_i16/e<ordinal>_<type>_<radome>.i16`,
  shape `[n_distinct_blocks, 73, 19]`: distinct calibration blocks in file
  order, then azimuth 0..360 by 5 (the 360 row repeats 0, as published), then
  zenith 0..90 by 5.
- The index rows carry antenna type, radome, the full file-order list of
  frequency codes (`frequencies`), the codes sharing each kept block
  (`frequency_groups`, e.g. `[["G01","E01","J01","S01","C01"],["G02","J02"],...]`),
  calibration date, stored-int16 min/max and sha256.

## Conversion and policies

- ANTEX pattern rows are `F8.1` azimuth followed by 19 `F8.2` values in mm.
  Every field is parsed from its decimal text: an optional sign (some producers
  print `+0.00`), digits, `.`, then exactly two decimals. The integer
  `sign*(I*100+FF)` is therefore an exact, lossless re-expression of the
  printed value. No float is involved.
- Excluded inside an entry: the `NORTH / EAST / UP` offset line, the `NOAZI`
  (azimuth-averaged) row, and any `START OF FREQ RMS` block. The selected
  entries have none.
- Repeated blocks within an entry are dropped as described under Scope; the
  first occurrence keeps its file position. Entry de-duplication runs on the
  de-duplicated payload.
- Missing values: ANTEX has no sentinel in pattern rows. Any malformed field,
  a row count other than 73, a value count other than 19, a missing NOAZI or
  NEU line, or a frequency-count mismatch is fatal. So is any deviation from the
  pinned counts (936 entries / 512 receiver / 374 selected / 41 duplicate entries /
  333 kept / 1,925 blocks / 1,586 dropped blocks / 2,669,975 values).

## Scripts

- `download.sh`: fetches the IGS terms PDF (SHA-256 pinned) and `antex14.txt`
  (content-checked). It then fetches the pinned ANTEX file with resumable,
  stall-bounded curl, first checking liveness of the primary URL and then the
  `pcv_archive/` URL. It checks size, SHA-256, `gzip -t` and the
  `ANTEX VERSION / SYST 1.4 M` and `PCV TYPE / REFANT A` header lines. Finally
  it runs `scripts/antex.py check-downloads`, a full strict parse that asserts
  the pinned counts.
- `build.sh`: runs the parser self-test on synthetic ANTEX text. The test
  covers ROBOT/FIELD/COPIED, DAZI 0, ZEN2 80, a satellite entry, an RMS block,
  repeated blocks within an entry, a duplicate entry, an entry that is a
  duplicate only after block de-duplication, `+` signs, and malformed inputs
  that must fail. It then
  runs the fixed-column build.
- `verify.sh`: `scripts/verify_antex.py` re-derives the selection, the
  block and entry duplicate policies (and the `frequency_groups`) and every value with an independent regex/token parser
  using `decimal.Decimal`. It compares the samples byte-exactly and checks the
  index fields, min/max, sha256 and manifest totals. It rejects samples with
  fewer than 50 distinct values or a range under 100, any constant block, any
  repeated block within a sample, and byte-identical samples.

## License

IGS Data and Product Disclaimer and Terms of Use (2020-08-05): IGS products
and station data "have been made openly available for use without
restriction", with attribution required. The same terms were accepted for
`igs_final_satellite_clock_bias_f64`, `bkg_igs_galileo_broadcast_ephemeris_f64`
and `jpl_gim_ionex_final_vtec_maps_i16`. Cite the IGS (igs20.atx, IGS Antenna
Working Group) and the calibrating agencies recorded per entry in
`METH / BY / # / DATE`: Geo++ GmbH, Geoscience Australia, IfE (Leibniz
Universitaet Hannover), Senatsverwaltung fuer Stadtentwicklung Berlin
(SenStadt) and NGS.

## Caveats

- These are smooth, low-amplitude 2D grids. Each row of 19 starts at the
  zenith-0 value, and adjacent azimuth rows are close.
- Distinct blocks of one entry (e.g. L1 vs L2, or GPS L1 vs GLONASS G1) are
  separate calibrations but are often similar in shape.
- Many antenna models appear under several radomes. Those with different
  values are kept, and some are very close to each other.
- Scope is one weekly snapshot of a slowly growing model file. Older weeks
  repeat almost all of the same entries, so a single week is the coherent
  population.
