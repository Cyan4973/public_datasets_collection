# JADE 1986 raw jet-chamber hits (pulse amplitude, drift time), uint16

Real e+e- collision data from the JADE detector at the DESY PETRA storage
ring. Source: CERN Open Data Portal record
[26999](https://opendata.cern.ch/record/26999), "Raw electron-positron
collision event data from the JADE detector (DESY-PETRA)". License: CC0-1.0
(`"license": {"attribution": "CC0-1.0"}` in the record API; `download.sh`
re-checks it on every run).

Every physics event on the raw tapes carries one JETC bank. That bank holds
the jet chamber's raw digitizations: 1536 sense wires in 96 cells, read out at
both wire ends (charge division). The recipe emits two primary series, aligned
hit for hit:

| series | content | observed range |
|---|---|---|
| `jetc_hit_pulse_amplitude_left_u16` | pulse amplitude at the left wire end, raw 12-bit ADC | 0 .. ~3,400, median ~280 |
| `jetc_hit_drift_time_u16` | raw drift time (1986 TDC format) | 0 .. ~20,600, median ~4,250 |

The right-end amplitude is the symmetric sibling of the left-end amplitude,
so it is not emitted. The wire code (8·wire + hit number) is a channel address
and is not emitted either.

## Deviation from the candidate card (deliberate)

The card and screener notes proposed the "first-format" JETC banks (NR 8,
hw0 0) of tapes JAD001-JAD007. Probing showed that **JAD001-JAD007 are
Monte-Carlo simulation tapes, not detector data**:

- Every HEAD bank on JAD001-JAD007 has run number 0 (hw[9]) and the same
  constant 25036 in hw[12]. Event numbers restart at 1 or jump in blocks
  (e.g. 18001, 36001). Timestamps are placeholders such as 01:01:01.
- The HEAD dates span 1982, 1983, 1986 and **27 May 1988**. JADE stopped
  taking data in 1986.
- Every event carries `VECT` banks (generator four-vectors). The real-data
  tapes probed (JAD008-JAD160) have none.
- The real-data tapes have genuine running periods and run numbers (HEAD
  hw[8] = 6..27, hw[9] = 1273..29768 for 1979-1986), and their JETC banks use
  other format codes: raw 101 in 1979-1985, with processed copies 201/301 on
  some tapes; raw 102 in 1986, with processed 302 on some tapes.

The recipe therefore collects **real 1986 raw data** instead. This period was
chosen over 1979-1985 (format 101) because format 101 stores drift time as an
8-bit value (0..254) in its 16-bit halfword, which would be a hollow 16-bit
series. Format 102 uses 14-15 bits for drift time and 12 bits for amplitude.
Both series are native 16-bit halfwords. The card's NR==8 / hw0==0 checks are
replaced by NR==0 / format code 102 / HEAD period 27, enforced on every bank.

## Selection (pinned in `selection.tsv`)

The selection is four contiguous two-file blocks from four raw-only 1986
tapes (period 27, JETC NR 0 / format 102 only, no processed banks), spread
over the run year:

| block | files | HEAD dates |
|---|---|---|
| JAD010_A | JAD010/file003, file004 | May 1986 |
| JAD013_A | JAD013/file005, file006 | June 1986 |
| JAD018_A | JAD018/file002, file003 | August 1986 |
| JAD023_A | JAD023/file003, file004 | October 1986 |

The total is 3,399,109,560 bytes. Each file's size and adler32 come from the
record's `metadata._file_indices`. None of the eight duplicates any other file
in the record. JAD027, for example, is a byte copy of JAD021, so it is avoided. JAD016
is absent from the record. Probes of the start, middle and end of all eight files showed
only format-102 JETC banks.

## Format (FPACK/BOS, big-endian 32-bit words)

- Physical record: 6930 words `[6930, NUSED, segments...]`. Every file is a
  whole number of records.
- Segment: an 11-word header `[0x04030201, 17, seq, 'RUNE','VENT', run, event,
  -, -, segcode, NDATA]`. segcode is 0 (complete), 1 (first), 2 (middle) or 3
  (last).
- Bank piece: a 10-word header `[10, name, '    ', NR, NCOL, NROW, NCODE,
  NPREV, NDATA, 'B16 '|'B32 ']`. A bank split across physical records repeats
  its header with NPREV = words already given. The bank is complete when it
  reaches NCOL·NROW words. Reassembly goes through this structure; nothing
  scans for ASCII tags.
- HEAD (NR 0, B16): hw[8] = running period (27 = 1986), hw[9] = run,
  hw[10] = event, hw[11] = record type. Type 1 is a physics trigger, 64 the
  begin-of-run record, 72/73 calibration records and 65/66 periodic records.
  In normal runs only type-1 records carry JETC. The exception in the build is
  run 29605 (77 records), whose JETC banks sit only in type-15 records, i.e. a
  special run. It is skipped (see below).
- JETC (NR 0, B16, format code 102):
  - hw[0] = 102, hw[1] = status word (0 in 99.1% of banks; 1 and 3 observed).
  - hw[2..99] = cumulative 1-based cell pointers. Cell k holds wires 16k..16k+15.
  - From hw[100], hits of four halfwords:
    `(8·wire+hit, amplitude_left, amplitude_right, drift_time)`.
  - The hit area ends exactly at the bank end: `100 + hw[99] - 1 == len`.
  - Every hit's wire is checked against its cell interval.

## Sample boundary

One sample per **complete data-taking run** (`run_<run>.bin` in each series
directory). An event (~110 hits) is far below the 1,000-value median floor. A
tape file is an archival chunk that cuts runs at arbitrary points. A run is
the experiment's own data-taking unit with fixed conditions, much as an
observation file is the unit for an X-ray event list.

A run counts as complete when its first logical record is its begin record
(event 0, HEAD type 64) and another run follows it inside the same contiguous
block. That rule drops the run cut at the start of each block and the run
still open at its end. Runs with fewer than 1,000 retained hits are also
skipped: these are calibration-only or aborted runs, e.g. runs that contain
only the 12 calibration records. Every run and its outcome is listed in
`filtered/<id>/build_stats.json`.

## Missing values, skipped data

- Format 102 has no sentinel or overflow codes: no amplitude ≥ 4096 and no
  drift time ≥ 32768 appear in probes. Zero values (about 3% of amplitudes
  and 1% of drift times) are genuine readout values and are kept. No value
  is filtered, clipped or remapped.
- JETC banks with a nonzero hw[1] are skipped whole and counted by value.
  The full build saw 6,311 banks with hw[1] = 1 and 82 with hw[1] = 3, out of
  700,917 (0.91%). About 56% of the hw[1] = 1 banks (3,521) have pointers that end in
  an extra interval after cell 96, holding repeated non-hit word pairs (e.g.
  `10085, 74, 10085, 74`), and some look like noise or test patterns. The
  hw[1] = 3 banks are structurally valid but are very large readouts (about
  4,700 hits, against a typical 190). Neither value is documented, so only
  clean hw[1] = 0 banks are kept. The build and verify fail if nonzero-hw1
  banks exceed 5%.
- Structurally malformed hw[1] = 0 banks are skipped and counted, and the
  build fails above 0.1%. None occurred in the full build.
- A run that has JETC banks in non-physics records (HEAD type != 1) is a
  special run and is skipped whole. Its outcome is logged as
  `skipped_special_run_nonphysics_jetc`. Only run 29605 (63 type-15 JETC
  records, no type-1 events) was affected.
- Fatal errors: a HEAD period other than 27, a HEAD run/event that disagrees
  with the FPACK key, a JETC bank number other than 0, a tag other than B16,
  or a format code other than 102.

## Scripts

- `download.sh` checks the record metadata, including license, title, and
  each pinned file's size, adler32 and file_id. It then fetches each file
  with resumable curl (`-C -`, `--speed-limit/--speed-time`, no `--max-time`)
  and verifies size and adler32. Finally it checks the FPACK layout and that
  the JETC banks in the first 20 records are NR 0 / format 102. MC (NR 8) and
  1979-85 (101) files are rejected.
- `build.sh` → `scripts/jade_fpack.py build`.
- `verify.sh` → `scripts/verify_jetc.py`, which uses a separate code path
  (integer word tuples, segment-level record assembly). It re-checks adler32,
  re-derives every run and byte-compares every sample. It also checks the
  index (counts, sizes, min/max, SHA-256), the build-stat counters, the
  manifest counts, the floors, alignment between the two series, value ranges
  (amplitude ≤ 4095, drift < 32768) and non-degeneracy (≥ 16 distinct values
  per sample).

Self-tests (run from `/tmp`): on a synthetic FPACK stream with split
segments, split banks, a file boundary inside the stream, hw1-flagged banks,
and all four run outcomes, both the build and verify paths matched the ground
truth byte-for-byte, and verify caught a one-byte sample tamper. On real range
probes from 23 tapes, the parser decoded every record without structural error.

## Realized scale (full build)

- 122,623 physical records and 724,072 logical records; 102,641 split-bank
  continuations were reassembled.
- 700,917 JETC banks, of which 694,461 were used.
- 220 runs seen:
  - 212 emitted;
  - 4 skipped as block-edge runs not terminated inside their block (the run
    cut at the start of each block never appears, because every block happens
    to start on a begin record);
  - 3 skipped with fewer than 1,000 hits;
  - 1 special run skipped.
- 129,273,488 hits per series were emitted, and 2,594,527 hits in skipped runs
  were dropped.
- Each series has 212 samples and 258,546,976 bytes, so primary output totals
  517,093,952 bytes. Run sizes range from 1,024 to 1,085,936 hits, with a
  median of about 698 k.
- Observed ranges: amplitude 0..3,574 (2.96% zeros); drift time 0..20,587
  (0.50% zeros).
