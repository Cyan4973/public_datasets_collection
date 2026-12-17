# Voyager 2 PRA high-rate 60-ms frames, Neptune encounter: 921.6 kHz and 307.2 kHz flux (uint16 millibels)

Calibrated radio flux density from the Voyager 2 Planetary Radio Astronomy
(PRA) receiver in its high-rate mode. In this mode the PRA data ride the
imaging telemetry: the receiver measures two frequencies at once, one pair
every 138.89 us through a 100-us RC filter. Each 60-ms line holds 400 pairs,
lines are 4.44 ms apart, and a 48-s frame holds 400 lines of one frequency
pair followed by 400 lines of a second pair. Source: NASA PDS PPI Node data
set `VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0`
(<https://pds-ppi.igpp.ucla.edu/data/VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0/>).

One natural record = one archived frame file `C<fds>.DAT` (1,280,028 bytes):
a 28-byte header, then `F1_F2_TIME_SERIES` (400 x 400 big-endian uint16 pairs,
921.6 kHz / 614.4 kHz, first 24 s), then `F3_F4_TIME_SERIES` (614.4 kHz /
307.2 kHz, second 24 s). Each frame yields two samples:

| series | source | frequency | layout |
|---|---|---|---|
| `pra_f1_921khz_mb_u16` | F1 = item 1 of each F1/F2 pair | 921.6 kHz, 200 kHz BW | uint16 LE `[400 lines, 400 samples]` |
| `pra_f4_307khz_mb_u16` | F4 = item 2 of each F3/F4 pair | 307.2 kHz, 200 kHz BW | uint16 LE `[400 lines, 400 samples]` |

## Scope and selection

- All 153 frames listed under `/DATA/` in the Neptune volume's `INDEX.TAB`
  (1989-05-25 .. 1989-09-27). All carry `MISSION_PHASE_NAME = "NEPTUNE
  ENCOUNTER"`. All headers and labels give 921600/614400/614400/307200 Hz and
  200 kHz, and each header time equals the label `START_TIME` (all 153
  checked during discovery).
- **Uranus volume excluded** (`VG2-U-PRA-2-RDR-HIGHRATE-60MS-V1.0`, 188 frames,
  1985-10 .. 1988-07, including the 8 frames from 1988-06/07, which are also
  labelled "URANUS ENCOUNTER"). Its labels state: "In the Uranus dataset,
  real-time commands were issued which set frequencies to values other than
  those in the MITS header. The actual frequency and bandwidth values have
  not been folded into this dataset." The headers still read
  921.6/614.4/614.4/307.2 kHz, but the true channel frequencies and bandwidths
  are unknown. Probed 1985/86 Uranus frames also show a different F3/F4
  calibration lattice (steps of about 30-35 mB, against 12-13 mB at Neptune).
  Including them would mix regimes under the same series names, so the whole
  Uranus volume is left out. The 1988 frames are not added back as a special
  case, because the same caveat covers them. Keeping the series homogeneous
  was preferred over sample count.
- **F2/F3 (614.4 kHz) not emitted.** The two 614.4 kHz copies (low member of
  pair 1, high member of pair 2) are a sibling group with each other. F2
  shares F1's half-frame and a similar lattice style; F3 shares F4's half-frame
  and 12-13 mB lattice. Two clean regimes (highest and lowest frequency,
  different halves, different lattices) are kept instead of four
  near-siblings.
- Emission rule (build and verify): a channel sample is skipped when zero
  >= 50 % of its 160,000 values, any one value >= 80 %, or fewer than 16
  distinct values occur. Skips are listed in `build_summary.json`.
- Expected output if nothing is skipped: 2 x 153 samples x 320,000 bytes =
  97,920,000 bytes (48,960,000 per series). The download is 200,575,381 bytes:
  195,844,284 DAT + 4,614,480 LBL + 116,617 evidence.

## Width honesty

PDS archives this high-rate mode **only** as this calibrated 16-bit product
(`HIGHRATE_FREQUENCY_SAMPLE`, 16-bit `UNSIGNED_INTEGER`, unit `MILLIBELL`,
`VALID_MINIMUM 1300`, `VALID_MAXIMUM 9000`). No raw-DN version is archived
("The data presented are calibrated but not otherwise manipulated"). The
values appear to come from 8-bit telemetry through per-channel calibration
tables: a probe frame (C1100926) has 45 / 44 / 49 / 38 distinct values in
F1..F4. The lattice is not uniform. Adjacent F1 levels step 14, 15, ... 21 mB
as the level rises (3663, 3677, 3691, ... 4237, 4258, 4279), while F4 steps
12-13 mB (2934, 2947, 2960, ...). The lattices also differ by channel and do
not map onto any power-of-two scaling. Values span about 1300..8000, which
needs 13 bits. The recipe does not invert the calibration or remap to DN; it
de-interleaves and byte-swaps only. A judge may still view this as a
low-cardinality symbol stream stored in 16 bits. That is the archived native
representation, and the realized level counts and step histograms are
recorded in `filtered/<id>/build_summary.json` for review.

Realized over the full build (153 frames per series):

- F1 (921.6 kHz): **254** distinct nonzero levels in the whole series, range
  1682..7581 mB. Distinct levels per frame: min 36, median 44, max 223. 205
  levels occur in >= 10 frames, and only 0.002 % of values sit on levels seen
  in < 10 frames. Adjacent-level steps run 6..185 mB; the most common are
  12-17 mB, with a secondary group at 36-37 mB in the sparse low and high
  parts of the table.
- F4 (307.2 kHz): **255** distinct nonzero levels, range 1606..7969 mB. Per
  frame: min 33, median 39, max 216. Steps run 7..301 mB, most commonly
  13-16 mB, with a secondary group at 38-39 mB.

So the union of levels per channel is about 255. That strongly suggests one
fixed 8-bit telemetry DN -> millibel table per channel, stable over the whole
encounter: one lattice per series, which keeps each series homogeneous. The
information content is therefore about 8 bits per value carried in a 16-bit
field. The recipe does not reconstruct the DN: the table is not published
in the archive, and inferring it from observed levels would be an invention
rather than a collection. This is the main width risk for the judge.

## Missing values and quality

- `0` = "unavailable data" (data-set catalog). Zeros are kept verbatim so the
  `[400, 400]` line layout holds. Typically the first few lines of the F1/F2
  half are all zero (probe frame: 7 lines = 2,800 values = 1.75 %). F3/F4 had
  no zeros in the probed Neptune frames. Per-sample zero counts are in the
  index, and per-frame per-channel counts are in `download_plan.tsv`.
- The archive keeps telemetry bit errors ("Bit error rates are as likely to
  result in a falsely low reading as a falsely high one") and the 2.4 kHz
  spacecraft power-supply interference. Both are left in, unfiltered. Nonzero
  values outside 1300..9000 are counted; more than 1 % of them in a frame
  fails `download.sh` as a likely misparse.

- Realized zeros: F1 zero fraction is 2.16 % over the series (per frame:
  median 1.75 %, max 38 %, 5 frames above 10 %). F4 is 0.38 % (per frame:
  median 0, max 22 %, 2 frames above 10 %). No channel sample hit the 50 %
  zero / 80 % mode / 16-level skip rule, so all 306 samples are emitted.
  There are no nonzero values outside 1300..9000.
- The 2.4 kHz interference is periodic at exactly 3 samples (7.2 kHz
  sampling). Measured per line: mean |x[i]-x[i-L]| / mean |x[i]-x[i-1]| is
  about 1.0 at every lag except L=3 and L=6 (about 0.5), and the power in the
  2.4 kHz DFT bin is about 200x the neighbouring bins. That is why Strict v2
  reports an advisory "interleave" warning at lag 3. It is a physical
  signal, not leftover interleaving: the pair de-interleave is correct, and
  the lag-2 ratio is 1.01.

## Build results (2026-12-16)

- build: 2 series x 153 samples, 97,920,000 bytes, 0 dropped.
- verify: ok (independent re-derivation, byte-exact).
- `tools/autocollect/gate.py`: PASS.
- `zlsim.py gate` (strict_v2): verdict OK, no redundant series, no sibling
  clones, no fill warnings. F1: own ratio 3.72, nearest fdist 0.364
  (physionet keystroke hold times). F4: own ratio 3.72, nearest fdist 0.361
  (SFF flowgrams). Both are far from the 0.15 redundancy threshold. The
  only advisory is the lag-3 "interleave" warning (ratios 0.35 / 0.43),
  explained above.

## Files

- `discover.sh <scratch>` + `scripts/discover_select.py`: how `sources.tsv`
  was resolved (INDEX.TAB `/DATA/` rows -> labels + 28-byte header range GETs
  -> checks). They are not part of the download/build path.
- `download.sh`: pinned fetch (size + upstream MD5 from CHECKSUMS.TXT, and
  each frame cross-checked against INDEX.TAB), label checks and a full DAT
  walk (`scripts/check_payload.py`). Resumable curl (`-C -`, stall-based
  `--speed-limit/--speed-time`).
- `build.sh` -> `scripts/build.py`: samples, `index/<id>/samples.jsonl`,
  `filtered/<id>/build_summary.json`.
- `verify.sh` -> `scripts/verify.py`: independent re-derivation (struct
  unpack instead of array byteswap), byte comparison, MD5 re-check, index and
  manifest consistency, degeneracy checks.
- `sources.tsv`: the 153 pinned frames.

Self-test (author phase): the real probe frame C1100926 (MD5 matches
CHECKSUMS.TXT) plus two synthetic frames, one with an all-zero F1. Build
output was byte-exact against an independent per-item decoder and against
the generator's expected channels. The all-zero F1 was skipped by the rule.
verify flags a single flipped byte.

## Rights

NASA mission data in the NASA PDS, public under the NASA SMD scientific
information policy. The volume AAREADME.TXT carries no use restriction, only
a liability disclaimer. The Kluwer copyright notice on the volume covers the
`/DOCUMENT` articles, which are not fetched. Cite: Evans, D.R.,
VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0, VG2 NEP PRA EDITED RDR HIGH RATE 60MS
V1.0, NASA Planetary Data System, 1991.

## Novelty

No PRA product appears in `datasets/`, `staging/`, `attempts/dataset_status.tsv`,
`pipeline/candidates.tsv`, or downstream `transformer/source_data/le-u16`
(grep for `PRA-2-RDR`, `HIGHRATE-60MS` and "planetary radio astronomy").
The nearest accepted families are the Voyager 1 PWS recipes (same node, but a
different spacecraft and instrument, 8-bit DN) and the 8-bit radio dynamic
spectra (Parkes UWL, RSTN SRS). This is the first 16-bit fixed-frequency,
high-cadence calibrated planetary-radio flux family. The zlsim / Strict v2
gate found no redundant neighbour (see Build results).
