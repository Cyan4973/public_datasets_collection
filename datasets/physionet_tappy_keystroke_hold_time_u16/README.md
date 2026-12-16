# PhysioNet Tappy Keystroke Data: per-keystroke key hold times (uint16, 0.1 ms)

This recipe collects the **key hold time** (press-to-release duration) of
every valid keystroke in the PhysioNet project
[Tappy Keystroke Data v1.0.0](https://physionet.org/content/tappy/1.0.0/)
(Adams 2017, DOI 10.13026/C2K08D). The Tappy Windows app logged keystroke
timings while about 200 participants, with and without Parkinson's disease,
typed normally on their own computers for weeks or months. Each sample is one
per-user monthly log file (`Tappy Data/<UserKey>_<YYMM>.txt`), stored as
little-endian `uint16` counts of 0.1 ms.

## Source and license

- Project page: https://physionet.org/content/tappy/1.0.0/ (published
  2017-10-20). Its access section says: "Access Policy: Anyone can access
  the files, as long as they conform to the terms of the specified license.
  License: Open Data Commons Attribution License v1.0". Access is open and
  needs no credentials. The release has no LICENSE file, so `download.sh`
  saves the project page and fails unless it still contains the license
  name, the access-policy sentence and the DOI.
- Files: `SHA256SUMS.txt` (167 B, sha256 `87b669ca…`) and
  `Archived-Data.zip` (89,176,393 B, sha256 `d5fb5506…e580`).
  `https://physionet.org/files/tappy/1.0.0/` redirects (302) to the
  anonymous `physionet-open` S3 bucket. `Archived-users.zip` (birth year,
  gender, diagnosis, medication) is **not** downloaded.
- Citation: Adams, W. R. (2017). Tappy Keystroke Data (version 1.0.0).
  PhysioNet. https://doi.org/10.13026/C2K08D, and Adams WR (2017), PLOS ONE
  12(11): e0188226. Also cite the standard PhysioNet reference (Goldberger
  et al., Circulation 2000).

## Source layout

The ZIP holds a `Tappy Data/` directory entry and 622 members, 549,701,714
bytes uncompressed. Member sizes go from 0 B to 24.5 MB, with a median of
about 187 KB. Each line is tab-separated, CRLF-terminated and ends with a
trailing tab:

```
0EA27ICBLF<TAB>160801<TAB>07:33:26.756<TAB>R<TAB>0097.7<TAB>RR<TAB>0435.5<TAB>0365.2<TAB>
UserKey        Date         Timestamp           Hand    HoldTime     Dir      Latency      Flight
```

Per the project page, HoldTime is the "time between press and release for
current key, mmmm.m milliseconds". Range probes of 9 members found
LatencyTime and FlightTime always below 800 ms and never negative, and
Direction's second letter always equal to Hand.

The archive contains some **garbled rows**, where writes were interleaved or
truncated. For example:
`0EA27ICBLF\t160813\t01:36:0EA27ICBLF\t160809\t22:50:04.422\tS\tRS\tAS\t`.
It also has a few impossible holds such as `68130.9` or `184847.7`. In the
probed members these were about 1 line in 10,000.

## Conversion and missing-value policy

Only the HoldTime column is emitted. `'0078.1'` becomes `781` by digit
concatenation, so there is no float path. A line is **dropped** unless all of
the following hold:

- it has exactly the 8 documented fields (one optional trailing tab and one
  optional trailing CR are allowed);
- the UserKey equals the file name's key;
- the date is a valid calendar day inside the file name's YYMM;
- the time is a valid `HH:MM:SS.sss`;
- Hand is `L`, `R` or `S`, and Direction is two of `L`/`R`/`S` whose second
  letter equals Hand;
- HoldTime, LatencyTime and FlightTime each match `dddd.d`.

Holds of `0000.0` and holds above 6553.5 ms (which do not fit `uint16`) are
then dropped too. Empty lines are ignored. Members with fewer than **1,000**
valid holds produce no sample. They are not merged with anything. Members
with fewer than **16 distinct** hold values (coarse 64 Hz PC timers) also
produce no sample; this hit 2 members, `4GUYFBZMK9_1702` (2,189 holds, 8
distinct values) and `CPSM4LIXDS_1702` (15,939 holds, 13 distinct values).
Build and verify apply this rule the same way and list the skipped members in
`ingest_stats.json`. Drop
reasons are counted per sample in the index (`dropped_lines`,
`drop_reasons`) and globally in `filtered/<id>/ingest_stats.json`.

Not emitted:

- LatencyTime and FlightTime: different quantities that can exceed `uint16`
  at 0.1 ms resolution;
- Hand and Direction codes, Date and Timestamp: proxies or calendar fields;
- anything from `Archived-users.zip`.

`verify.sh` re-derives everything independently. It uses its own struct/zlib
ZIP reader (CRC- and size-checked) and a split-based field parser with no
regex and no shared parser code, applies the same policy, and requires every
sample to equal the re-derived holds value for value. It then re-checks the
index fields, the non-degeneracy rules and the manifest totals. The build
parser and the verify parser were cross-checked on the 9 probed real members
(64,327 holds, identical), on edge cases (boundaries 6553.5/6553.6 ms, leap
day, bad keys, months and times, direction mismatch, extra fields) and on
20,000 randomly mutated real lines.

## Timer lattice (disclosure)

Holds are differences of PC timer timestamps, so each participant's PC puts
its holds on a lattice. In the probes, the dominant values were 62.5, 70.3,
78.1, 85.9 and 93.8 ms (multiples of 7.8125 ms = 1/128 s). One member was
mostly on 15.625 ms (1/64 s, the Windows default tick). Most members also
contain intermediate values: nearly all holds sit on 1.953 ms (1/512 s) or
3.906 ms (1/256 s) multiples, and one member was on a roughly 1 ms grid.
In the full build, the files per lattice class (with holds in parentheses)
were:

| Lattice class | Files | Holds |
|---|---:|---:|
| 15.625 ms | 11 | 204,266 |
| 7.8125 ms | 2 | 34,071 |
| 3.906 ms | 113 | 1,417,550 |
| 1.953 ms | 161 | 2,772,887 |
| 0.977 ms | 25 | 1,424,843 |
| finer than 0.977 ms | 109 | 3,360,727 |

The screener's simple "3.906 vs 7.8125 ms" picture does not hold. Each
sample's index row has `timer_lattice`, the coarsest of 15.625, 7.8125,
3.906, 1.953 and 0.977 ms on which at least 99% of its holds lie, together
with the per-step fractions. `ingest_stats.json` gives the file and value
counts per lattice class. Unit, quantity, logger and generation process are
the same for all participants. Only the timer granularity differs, so all
files form one series.

## Output

- Series `keystroke_hold_time_0p1ms_u16`:
  `samples/physionet_tappy_keystroke_hold_time_u16/keystroke_hold_time_0p1ms_u16/<UserKey>_<YYMM>.bin`
- Index: `index/physionet_tappy_keystroke_hold_time_u16/samples.jsonl`
- Statistics: `filtered/physionet_tappy_keystroke_hold_time_u16/ingest_stats.json`

Realized scope, pinned in `manifest.toml` and `scripts/tappy_common.py`:

- **421 samples** from **165 users**, **9,214,344 holds**, **18,428,688 bytes**.
- Samples range from 1,007 to 414,784 holds each, with a median of 8,620.
- Of the 622 members, 199 have fewer than 1,000 valid holds and 2 fall below
  the distinct-value floor; neither group produces a sample.
- Per-sample median holds run from 58.6 to 220.7 ms (median of medians
  109.4 ms). Global range: 1.0 to 6296.9 ms, with 390 holds above 1 s.
  There are 2,120 distinct values overall, and the global value entropy is
  6.27 bits.
- Most frequent values (0.1 ms units): 781, 938, 1094, 625, 859, 1016, 1250,
  1172, 703, 820. These are 7.8125 ms lattice points rounded to 0.1 ms.
- Lines dropped in the emitted members: 14,045 zero holds, 1,426 malformed
  lines and 20 holds above 6553.5 ms. Together that is 0.17% of their lines.

## Redundancy check (Strict v2)

`tools/autocollect/strict_v2.py gate` (2026-12-16) returned verdict **OK**:

- no clone, fill warning or interleave warning;
- best depth-3 OpenZL bruteforce ratio 2.70 (top op
  `zl.tokenize_numeric_sorted`), with a production gap of -0.54%;
- mode share 0.344.

The nearest neighbor is `tr_train:air_no2`, at fdist 0.193 (threshold 0.15),
d_bf 0.028 and c_top3 0.181 (threshold 0.10). The next nearest is
`wine_small_frac`, at fdist 0.258. `physionet_rr_healthy_holter_intervals_u16`
is not among the 10 nearest neighbors (all at fdist 0.19 or more).

## Safety

This is de-identified health-related research material (ethics protocol
CSU H17013). Samples contain only hold durations. Typed text and key
identity were never recorded by the source. No demographic or diagnosis
data is downloaded or joined. The random user key and YYMM appear only as
provenance in file names, exactly as in the public archive.
