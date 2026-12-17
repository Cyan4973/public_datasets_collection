# NOAA POES/MetOp SEM-2 MEPED native 8-bit compressed count codes (u8)

Native 8-bit telemetry codes of the SEM-2 **Medium Energy Proton and Electron
Detector (MEPED)** solid-state telescopes on NOAA-15, -16, -17, -18, -19 and
MetOp-02 (1998-2014). They are read from the SWPC/NCEI Level-0b archive day
files at
<https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/access/l0b/v01r00/>.

## Material

- **Source format.** Each day file `poes_<sat>_<yyyymmdd>.bin` is a sequence of
  fixed 2544-byte big-endian archive records. A record spans 32 s and holds 16
  two-second readouts of each MEPED channel.
- **Codes.** Every channel value is the on-board quasi-logarithmic compressed
  count code (0-255). Codes 0-32 equal counts exactly. Higher codes map to
  progressively wider count bins (`cnvrt[]` in NCEI's `unpackSem2_v2.c`, up to
  1,998,848 counts). The codes are emitted **raw**: they are not expanded
  through `cnvrt[]`, because that would widen them to floats.
- **Series.** One series per channel per telescope. There is no interleaving of
  channels, telescopes or instruments.
  - 0-degree telescope: E1 (30-2500 keV electrons), E2 (100-2500 keV),
    E3 (300-2500 keV), P1 (30-80 keV protons), P2 (80-240 keV),
    P3 (240-800 keV) and P6 (>6900 keV).
  - 90-degree telescope: the same seven channels.
  - Energy bands are from SEM2v1.2 Tables 3.2.1 and 3.3.1. Each value is the
    count accumulated over 1.0 s within its 2-s readout.
  - P4 (800-2500 keV) and P5 (2500-6900 keV) are excluded. On probe days they
    are 84-99% code 0, which trips the >= 80% single-value fill warning.
- **Sample.** One sample is the time-ordered code stream of one channel for one
  satellite-day: about 2,600-2,700 records x 16 = about 43,000 values
  (43 KB).
- **Physics.** The streams show orbit-periodic passes (about 101 min per orbit)
  through the radiation belts, the auroral zones and the South Atlantic
  Anomaly, against a near-zero quiet background. The 0-degree telescope mostly
  sees precipitating (loss-cone) particles at high latitude; the 90-degree
  telescope mostly sees trapped ones.

## Record layout and channel order

The layout follows NCEI `unpackSem2_v2.c` and SEM2v1.2 Appendix A. Here g is the
8-s block (0..3), i is the readout within the block (0..3), jj = 4g + i, and k
is the channel (0..8).

| item | byte offset in the 2544-byte record |
|---|---|
| 0-deg code `mep0[jj][k]` | `{1032,1184,1336,1488}[g] + 9*i + k` |
| 90-deg code `mep90[jj][k]` | `{1068,1220,1372,1524}[g] + 9*i + k` |
| pad flag `mdf[jj][n]` | `{260,464,668,872}[g] + 40*i + n`; 0-deg uses n = k+1, 90-deg uses n = k+10 |
| major frame | `arc[8]*256 + arc[9]` (0..7) |
| status | `arc[10..19]`: [0] = MEPED on, [2] = MEPED in-flight calibration |
| minor frames | 2-byte values at `{252,456,660,864}[g] + 2*i`; must equal 20*jj |
| ihd | `{216,420,624,828}[g]`: sat id, year, day of year, msec (4-byte BE) |

Channel order k = 0..8 is P1 P2 P3 P4 P5 P6 E1 E2 E3 (SEM2v1.2 Table 4.3.1a/b).

## Selection (deterministic)

`discover.sh` (authoring-time only, using directory listings and HEAD requests)
produced `sources.tsv` as follows:

- **Satellites.** SEM-2 only: noaa15, noaa16, noaa17, noaa18, noaa19, metop02.
  The `noaa12`/`noaa14` directories (SEM-1, a different format) are ignored.
- **One day per satellite per calendar quarter.** Listed day files are ranked
  by distance from the 15th of the quarter's middle month (Feb, May, Aug, Nov),
  with ties going to the earlier date.
- **Acceptance.** The first file whose exact size is a multiple of 2544 and
  holds at least 2600 records is taken. Zero-byte files and short days are
  therefore skipped.

The result is 260 satellite-days:

| satellite | days | first .. last |
|---|---|---|
| metop02 | 33 | 2006-12 .. 2014-11 |
| noaa15 | 66 | 1998-08 .. 2014-11 |
| noaa16 | 54 | 2001-02 .. 2014-05 |
| noaa17 | 44 | 2002-08 .. 2013-04 |
| noaa18 | 39 | 2005-06 .. 2014-11 |
| noaa19 | 24 | 2009-02 .. 2014-11 |

The download is 1,784,565,120 bytes. NCEI publishes no checksums. The
SHA-256 of every file observed on the 2026-12-16 download is pinned in the
`sha256` column of `sources.tsv`, and download, build and verify all enforce
it. `download.sh` also checks that `sources.tsv` itself hashes to the pinned
value.

## Missing-value policy (identical in build and verify)

- **Whole records are dropped** if any of these hold:
  - major frame > 7;
  - the minor-frame sequence is not 0, 20, ..., 300;
  - any pad-flag byte is outside {0, 1};
  - MEPED is off (`status[0] != 1`);
  - MEPED in-flight calibration is in progress (`status[2] == 1`).
- **Single readouts are dropped** when their pad flag is 1. This is the case
  NCEI's unpacker turns into -999.
- **Nothing is filled.** There is no zero-fill or interpolation, and time gaps
  between records are not padded.
- **Kept codes.** Code 0 (no counts) and code 255 (top bin) are both kept.
- **Skipped samples.** A (series, day) sample with fewer than 1000 values or a
  single distinct value is skipped and listed in
  `filtered/<id>/ingest_stats.json`.

## Validation

- **`download.sh`**
  - Checks the NCEI ISO license record and the unpacker source.
  - Checks liveness with a 1-byte range GET.
  - Fetches each file with a resumable `curl -C -` (with
    `--speed-limit`/`--speed-time`, no `--max-time`).
  - Checks the exact size, then the structure of each file before renaming it:
    record framing, at least 2600 records, at least 90% structurally valid
    records, one satellite id, at least 95% of records dated as the file name,
    and MEPED usable in at least 50% of records.
  - Finally checks satellite ids across files (one id per satellite, distinct
    across satellites).
- **`build.sh` and `verify.sh`** first run `scripts/selftest.py`. It builds
  synthetic records and checks the builder's stride-slice extraction and the
  verifier's arithmetic offsets against a literal transcription of the C
  unpacker loops.
- **`verify.sh`** independently:
  - re-derives every sample and byte-compares it;
  - recomputes every index field and skip decision;
  - rejects short, constant, low-diversity (< 4 distinct values) and duplicate
    samples;
  - requires all 6 satellites;
  - checks the manifest totals and the 1 GB cap.

## Index fields

Standard fields, plus `satellite`, `date`, `source_file`, `telescope_deg`,
`channel`, `records_in_file`, `records_kept`, `values_dropped_mdf`, `min`, `max`,
`distinct`, `mode_value`, `mode_share` and `sha256`.

## License

NOAA NCEI ISO record "POES Space Environment Monitor, Energetic Particles"
(gov.noaa.ncei:952891654707466, doi:10.7289/V5JS9NC6) states "Use Constraints:
None" and "Access Constraints: No Constraints". It is a U.S. Government work.
MetOp-02 is a EUMETSAT spacecraft, but its SEM-2 is a NOAA instrument and these
files are produced and distributed by NOAA under the same record.

## Caveats

- The proton telescopes suffer radiation damage after 2-3 years, which lowers
  the P-channel responses of older satellites. The electron telescopes respond
  to 210-2700 keV protons. Both are physical effects, kept as is.
- Samples concatenate the usable readouts of a day. Missing archive records
  (outages) and dropped records make the 2-s cadence irregular across gaps.
- The 0-degree and 90-degree series of the same channel are distinct pitch-angle
  populations. If the Strict v2 gate flags any of them (or any E1/E2/E3 pair) as
  intra-recipe sibling clones, the clones are to be removed from `SERIES` in
  `scripts/sem2.py` and from the manifest.
