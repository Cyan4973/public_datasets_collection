# earthscope_4p_mt_telluric_efield_lqn_counts_i32

Native int32 telluric (geoelectric) field counts from the NSF EarthScope USArray
Magnetotelluric Transportable Array (FDSN network **4P**, DOI
[10.7914/SN/4P_2006](https://doi.org/10.7914/SN/4P_2006), CC BY 4.0 per the
DataCite rightsList). NIMS long-period MT stations recorded the voltage across
buried Pb-PbCl2 electrode dipoles at 1 sample/s. This recipe takes the
north-south dipole channel `LQN`, and only epochs listed with the standard
**100 m** dipole (`SensorDescription` = `100.0 meters`, `Scale` = `40960.0`
counts per mV/km, i.e. 409.6 counts per mV of dipole voltage). The segments
are split by digitizer gain regime into two lattice-homogeneous primary series
(see "Two gain regimes" below):

| series | lattice / range | samples | values | bytes | stations | years |
|---|---|---|---|---|---|---|
| `mt_nims_efield_north_lqn_100m_step1_counts_i32` | 1-count step, ±2^23 | 48 | 42,571,797 | 170,287,188 | 24 | 2006-2013 |
| `mt_nims_efield_north_lqn_100m_step10_counts_i32` | 10-count step, ±10·2^23 | 86 | 51,248,972 | 204,995,888 | 31 | 2008, 2010-2018 |

## Scope

- 52 station deployments (52 different sites), four per calendar year
  2006-2018, from Oregon/Washington in 2006-2007 through the Great Basin,
  northern Rockies, upper Midwest, Kansas/Missouri, Ohio valley, the Southeast,
  Virginia/New York/Vermont, to the Dakotas/Nebraska/Wyoming/Montana in
  2017-2018. They are pinned in `selection.tsv`, with 94,088,782 nominal seconds.
- Selection rule (`scripts/mt_mseed.py select`, run by `discover.sh`): among
  LQN epochs with empty location, `100.0 meters`, `40960.0` mV/km and `1.0`
  sps that last 14-42 days (606 eligible after exclusions), the rule works per
  year. It sorts by longitude, cuts into 4 equal-count longitude bins, and
  takes the epoch closest to 21 days in each bin. A station is never reused.
- `discover.sh` probed four 1-hour windows in every selected epoch. Three epochs
  listed by fdsnws-station answered 404 in a probe window (MNG36 2012, KSR35
  2013, SCV55 2015). They are recorded in `excluded_epochs.tsv` and replaced by
  the next candidate of their bin. The replacements probed clean.
- Excluded: LQE (east-west dipole, the symmetric twin of LQN in the same regime;
  one representative component is kept), every other dipole length (70-102 m,
  which changes the count-to-field scale), the 52 epochs listed at
  40959.98, and the magnetic channels LF* (already collected in
  `earthscope_4p_mt_magnetic_field_counts_i32`).
- Realized (2026-12-16): 303 windows, 240,951,296 bytes of miniSEED, no
  204/404 windows. That decodes to 93,821,801 values. Removing 250 boundary
  overlap values and 11 fragments under 1000 values (782 values) leaves
  **134 samples, 93,820,769 int32 values, 375,283,076 bytes** in total:
  48 step1 samples (170,287,188 bytes) and 86 step10 samples (204,995,888
  bytes). No segment hit
  the dead-electrode/flatline rule; the highest dominant-value fraction is 0.3 %.
  Segments hold 1,036 to 1,886,343 values (median about 777k). There were 93
  gaps, and two leap-second continuations (MNB36 2012, ALW48 2015).

## Natural record and samples

One record is one LQN station deployment epoch as listed by fdsnws-station.
The build splits an epoch at data gaps (next record starts more than 0.5 s
after the predicted time) and writes one sample per contiguous segment. It never
concatenates across gaps or epochs. A -1 s step at a UTC leap second is
continuous 1 sps sampling (ALW48 crosses 2015-06-30).

## Download

`download.sh` fetches the LQN station listing, then checks that every pinned
epoch is still listed with the same end time and the standard dipole/scale
(`check-station`). It then requests each epoch from fdsnws-dataselect in
**4-day windows** aligned at the epoch start (303 windows). The behaviour per
reply:

- HTTP 200: the window must contain only 4096-byte Steim2 records of
  `4P.<sta>..LQN` that pass the X0/Xn check (`inspect-chunk`). Otherwise it is
  rejected.
- HTTP 204/404: the window is an archive gap and is recorded as
  `chunkNN.nodata`.
- Anything else: the script stops. Completed windows are kept, so a re-run
  resumes.

curl uses `--retry 10 --retry-all-errors` and a stall guard
(`--speed-limit 1024 --speed-time 300`) instead of `--max-time`. Each epoch
is then validated as a whole (`inspect`): completeness of its windows, full
decode, duplicate removal, at least 50 % time coverage, and the pinned
value count and sha256 of the concatenated window payloads once pinned. Per-epoch
JSON goes to `logs/<id>/inspect.latest.jsonl`. A re-fetched window was
byte-identical.

Neighbouring windows both return the record (or boundary sample) that spans
their shared edge. The build sorts records by start time, drops records fully
covered by earlier data, and trims overlapped leading samples (first-seen wins;
differing overlaps are counted). A dry run on two real 3-4 h windows split into
1-hour requests gave output byte-identical to a single-request decode.

## Content notes (not cleaned)

**Two gain regimes, two series.** Every value in 86 of the 134 segments
(51.2M values, 2008 and 2010-2018) is a multiple of 10; the other 48 segments
(42.6M values, 2006-2013) have value gcd 1. Each segment is entirely one or the
other. The two lattices also have different saturation ranges, which shows they
are two digitizer gain/range regimes rather than one:

- step1 segments never exceed ±2^23: realized max |v| = **8,388,606**, at the
  24-bit full scale.
- step10 segments reach ±10·2^23: realized max |v| = **83,885,970**, and
  2,915,379 of their 51,248,972 values (5.7 %) lie beyond 2^23.

fdsnws-station lists the same 40960.0 counts per mV/km for every pinned epoch,
so the step10 data are the low-gain NIMS E-channel archived at the nominal
scale. Amplitudes within one station are comparable (WIH38: median |first
difference| 4,555 counts on its step1 segment, 4,600 on its step10 segment).
Because the lattice and range differ, the build routes each kept segment by the
gcd of its values. gcd 1 goes to
`mt_nims_efield_north_lqn_100m_step1_counts_i32` and must have max |v| <=
8,388,608. gcd 10 goes to `mt_nims_efield_north_lqn_100m_step10_counts_i32` and
must have max |v| <= 83,886,080. Any other gcd, or a range violation, fails the
build. Values are stored exactly as archived; step10 values are **not**
divided by 10. Every index row records `value_gcd` and `max_abs_value`. Three
epochs switch regime at a gap and so contribute to both series: MTE15 2008,
WIH38 2012 and MID41 2012. That is why 24 + 31 stations exceeds the 52 sites.
The accepted magnetic sibling (`earthscope_4p_mt_magnetic_field_counts_i32`) has
no ×10 segments.

From the 1-hour probes of all 52 epochs: values span from near zero to
tens of millions of counts. Electrode self-potential offsets differ per site,
e.g. MTF22 sits near 7.307e7 and REL24 swings between 1.5e7 and 3.3e7. Hour-scale
jumps reach 2e6 counts. Distinct values per hour range from 737 (MTF22) to 3,601, and the
encoding costs 3.4-5.7 Steim2 bytes per value. Spikes, electrode resets and offset
drifts are real instrument output and are kept unclipped. Dead-electrode or
flatline segments (one value >= 80 % of the segment, or fewer than 16 distinct
values) are dropped and counted in `filtered/<id>/ingest_stats.json`. Short
fragments (< 1000 values) are dropped too.

## Pipeline

- `discover.sh` (author time only): station listing, then iterative
  `select` plus coverage probes until the selection is stable. Writes to /tmp.
- `download.sh`: as above.
- `build.sh`: local files only. Steim2 decode, sort/dedupe, gap split, gcd
  routing with the range check, and int32 LE output under
  `samples/<id>/mt_nims_efield_north_lqn_100m_step1_counts_i32/` or
  `.../mt_nims_efield_north_lqn_100m_step10_counts_i32/`. It also writes
  `index/<id>/samples.jsonl` with per-sample station, epoch, segment start,
  coordinates, dipole/scale, source sha256, `value_gcd`, `max_abs_value`,
  min/max (from the stored int32), distinct count and dominant-value fraction.
- `verify.sh`: requires every selection row to be pinned. It re-decodes every
  epoch and re-applies the drop rules independently. It recomputes each
  segment's gcd (over distinct values) and max |v| from the re-decoded source,
  and again from the stored int32 words. It then checks the series assignment,
  path, `value_gcd` and range, and that no copy sits under the other series.
  Finally it compares bytes and index fields, checks that the directory matches
  the index exactly, requires at least 20 distinct stations per series, and
  checks the per-series manifest totals.
- `scripts/mt_mseed.py pin` prints `selection.tsv` with `expected_values` /
  `mseed_sha256` filled from the downloaded windows (run once, after the first
  download).

## Decoder

`scripts/mt_mseed.py` reuses the Steim2 decoder and record parser of the
accepted `earthscope_4p_mt_magnetic_field_counts_i32` recipe (all seven
difference packings, reverse-integration check on every record). It adds:
4096-byte record enforcement, sorting, duplicate/overlap removal, 4-day
request windows, and the flatline drop rule. The `selftest` subcommand
round-trips synthetic records using every packing, 30-bit jumps, a negative X0
and a gap. It checks the leap-second, jitter and overlap rules, shuffled and
duplicated records, the joining of windowed payloads with a repeated boundary
record and a no-data window, the degenerate rule, and rejection of
corruption, foreign channels and wrong record lengths.

## Strict v2 result (local `zlsim.py gate`, 2026-12-16, after the split)

Verdict **OK**: no redundant series, no sibling clones, no fill or interleave
warnings.

| series | best_bf | top op | nearest neighbour | fdist | d_bf | c_top3 |
|---|---|---|---|---|---|---|
| step1 | 2.293 | zl.delta_int | local earthscope_ta_hyperion_infrasound_bdf_i32 | 0.175 | 0.015 | 0.066 |
| step10 | 2.836 | zl.range_pack | seismic_waveform_i32 (local and tr_train) | 0.354 | 0.010 | 0.086 |

step1 sits close to the TA infrasound family in compression terms (d_bf 0.015).
Only its feature distance, which is above the 0.15 clone threshold, separates
them. The next neighbours of step1 are tr_ood infrasound (0.184), Goldberg piano
PCM24 (0.190) and the AWI hydrophone PCM24 (0.266). The step10 series is far
from everything in feature space.
