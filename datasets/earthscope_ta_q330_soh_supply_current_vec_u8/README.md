# EarthScope USArray TA: Q330 state-of-health main supply current (VEC), 2013 station-years, uint8

Native integer counts of the **datalogger main supply current draw** of
unattended USArray Transportable Array (network `TA`) seismic stations. The
Quanterra Q330 state-of-health channel `VEC` records it with an empty location
code, at 0.1 samples/s and Scale 1000 counts per ampere, so one count is
1 mA. One sample is one station's complete calendar year 2013 (up to 3,153,600
values), decoded from the miniSEED served by the NSF EarthScope (formerly IRIS
DMC) FDSN web services.

Most stations draw 50-100 mA. A few reference/backbone sites with extra loads
draw 126-236 mA. The stream has a two-state load-switching process: clean
±16-18 mA steps from a power-cycled load such as the GPS receiver or comms,
about 3-4% of transitions. It also has slower load changes, daily ranges of
22-48 mA, and dithering between adjacent levels. Loggers report on one of two
count lattices, so the output has **two lattice-pure primary series**:

| Series | Lattice | Samples | Bytes |
| --- | --- | --- | --- |
| `ta_q330_soh_supply_current_vec_ma_step1_u8` | 1 mA steps (odd counts on every covered day) | 47 | 146,893,375 |
| `ta_q330_soh_supply_current_vec_ma_step2_u8` | 2 mA steps (even counts only, stored undivided) | 37 | 115,449,611 |

## Source and license

- Station metadata: `fdsnws/station/1/query?net=TA&cha=VEC&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404`
  (659 epochs at 651 stations, all at Scale 1000.0, ScaleUnits A, 0.1 sps,
  empty location; 102,391 bytes on 2026-12-24).
- Data: `fdsnws/dataselect/1/query?net=TA&sta=<sta>&loc=--&cha=VEC&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00&nodata=404`,
  one request per station-year.
- License: CC BY 4.0. The EarthScope data-license page
  (<https://www.unavco.org/data/policies_forms/data-policy/data-license.html>,
  44,906 bytes, re-fetched 2026-12-24) states: "Effective immediately, all
  data originating from EarthScope operated facilities will be licensed under
  the Creative Commons Attribution 4.0 International License (CC BY 4.0)".
  `download.sh` strips the page's tags and fails unless that exact sentence is
  present. The TA was built and operated by IRIS for the NSF EarthScope/SAGE
  facility. The license basis is the same as for the accepted
  `earthscope_ta_q330_soh_supply_voltage_vep_u8`,
  `earthscope_ta_q330_sts2_mass_position_vm1_i8` and
  `earthscope_ta_q330_soh_vco_control_u16` recipes.
- Citation: IRIS Transportable Array (2003). USArray Transportable Array.
  International Federation of Digital Seismograph Networks.
  doi:[10.7914/SN/TA](https://doi.org/10.7914/SN/TA).

## Selection (`discover.sh`, `selection.tsv`)

1. **Candidates.** 222 TA stations have exactly one 2013 VEC epoch. That
   epoch is a standard `Quanterra 330 ...` epoch with an empty location code,
   Scale exactly `1000.0`, ScaleUnits `A` and SampleRate `0.1`, and it spans
   all of 2013. The stations are taken from the VEC listing itself, not from
   VEP's `selection.tsv`.
2. **Availability screen.** The fdsnws-availability service now answers "This
   service has been retired". So `discover.sh` POSTs two one-day windows
   (2013-04-15, 2013-10-15) for every candidate (4,173,824 bytes) and drops
   the 8 candidates that returned no data: `109C N23A S22A S51A S52A T25A
   T52A Y12C`. A full-year dataselect GET for 109C also returns 404.
3. **Pinning.** 100 stations are pinned, evenly spaced (index
   `floor(i*214/100)`) over the remaining 214 in station-code order,
   `060A .. Z53A`. Even spacing reaches further west than a code prefix
   would. About 77 pins are east of 95° W, 7 in the Plains and Rockies, and
   16 in the West and Alaska/Yukon. 97 pins use "Quanterra 330 Linear Phase
   Composite" and 3 use "330HR". 48 of the 100 are also VEP pins (same
   network, different channel).
4. **Re-check at download time.** `check-station` re-checks every pinned row
   against the live listing: epoch, scale, unit, rate, coordinates and sensor
   description. A station whose logger reports another scale makes the run
   fail.

Probe calibration (`probe_stats_2026-12-24.txt`, 214 stations × up to two
days):

- All values were within 50-236.
- Daily max-min was 22-48 mA on every station except POKR (6-10 mA, stuck;
  not pinned).
- ABTX, M65A, POKR and WHTX had one value covering ≥ 60% of the two days.
  Only M65A is pinned, and the year-level dominance rule may reject it.
- Two full-year probes, TA.121A and TA.154A, were each 3,809,280 bytes (930
  records of 4096 bytes, Steim2). 154A decoded to 3,153,600 values in one
  segment: 50-85 mA, 36 distinct values, dominant value 27.6%, and
  365 of 365 days active.

`download.sh` handles responses that carry no usable data as follows (same as
VEP):

- HTTP 204/404 responses, and HTTP 200 bodies that do not decode as
  `TA.<sta>.--.VEC` miniSEED, become empty marker files. The station is
  listed in `downloads/<id>/missing_stations.tsv` and skipped.
- The run fails if more than 10 payloads in it are invalid.
- Any other HTTP error is fatal, so a re-run resumes at station granularity.

curl uses stall detection (`--speed-limit 1024 --speed-time 120`, retries) and
no `--max-time`. It does not use `-C -`: fdsnws-dataselect builds each response
on the fly and ignores Range. A `-r 0-0` probe got HTTP 200 with a full body,
not 206. A partial body therefore cannot be resumed, so it is discarded and
fetched again. Each body is only about 3.8 MB.

Only VEC is collected. VEP (supply voltage), VEA, VKI, VCO, LCQ and VM* are not
mixed in.

## Decode and policy (`scripts/ta_vec_mseed.py`, pure standard library)

The decoder is the accepted VEP recipe's decoder with channel `VEC`, scale
`1000.0`/`A` and retuned quality thresholds.

- miniSEED 2.4: a 48-byte big-endian fixed header and blockette 1000. The
  encoding must be 10 (Steim1) or 11 (Steim2) and the word order big-endian.
  The SEED rate pair must be within 1e-4 of 0.1 sps: -32759/3276 for 512-byte
  records, -10/±1 for 4096-byte records. The stream must be
  `TA.<sta>.--.VEC`. An unapplied time correction is added.
- Steim frames: X0 forward constant, all Steim1/Steim2 difference packings,
  and an Xn reverse-constant check on every record.
- Assembly:
  - Records are sorted by start time.
  - A record that starts within 5 s of the predicted next time continues the
    current segment.
  - A later start is a gap. A new segment begins and nothing is
    interpolated.
  - An earlier start is an overlap. The already-covered samples are dropped,
    and any that differ from the kept values are counted.
  - Segments are trimmed to `[2013-01-01, 2014-01-01)` and concatenated in
    time order.
- A station-year is kept only if:
  - it holds at least 90% of 3,153,600 values;
  - every value is in 0..255. A station-year with any negative value or any
    value above 255 is logged and excluded, never clipped, and writing such a
    value raises an error;
  - it has at least 8 distinct values;
  - no single value covers 60% or more of the year;
  - at least 50% of its covered days have a max-min of at least **8 mA**.
    VEP used 2 counts. The VEC threshold is retuned to the observed
    22-48 mA daily ranges, so dithering alone (1-2 mA) does not count as an
    active day.

  Rejections and their reasons go to `filtered/<id>/ingest_stats.json`.
- **Lattice routing**, applied after the rules above, on the decoded in-year
  values:
  - every value even: series `ta_q330_soh_supply_current_vec_ma_step2_u8`
    (`count_lattice_ma` = 2);
  - any value odd: series `ta_q330_soh_supply_current_vec_ma_step1_u8`
    (`count_lattice_ma` = 1);
  - purity rule: a step1 station-year must contain at least one odd value on
    every covered UTC day (>= 4,320 values). Otherwise the whole station-year
    is rejected as `mixed lattice` and never routed. There were 0 such
    station-years in the 2026-12-24 build;
  - native counts are stored unchanged. Step2 values are **not** divided by 2;
  - each series must keep at least 20 station-years (build and verify).
- Output: `samples/<id>/<series_id>/TA_<sta>_VEC_2013.bin` (uint8, one byte per
  value) and `index/<id>/samples.jsonl`. The index has the standard fields plus
  `count_lattice_ma`, `odd_value_fraction`, `even_only_covered_days`, station
  metadata, `unit` = `mA`, gap and overlap statistics, value statistics, and
  the source and sample sha256.
- `verify.sh` re-decodes every pinned source and requires byte equality with
  each sample. It re-checks completeness, range and degeneracy on the stored
  bytes, compares every index field, and rejects samples that are indexed but
  not derivable as well as identical-byte duplicates. It recomputes the
  lattice and the per-day odd-value check from the stored bytes, using only
  the segment layout, and fails on:
  - a sample in the wrong series directory;
  - a wrong `count_lattice_ma`;
  - an odd value in a step2 sample;
  - an even-only covered UTC day in a step1 sample.

  It compares the files on disk across both series directories with the
  index, enforces the per-series minimum and checks the per-series manifest
  totals. A manual negative test, moving TA_SUSD (step2) into the step1
  directory with a matching index row, failed verify as intended.
- `selftest`, run by every script, covers Steim round trips for every
  packing, and synthetic 512- and 4096-byte records with both encodings and
  all three rate pairs. It exercises trimming, gap splits, reordering, overlap
  de-duplication, corruption and foreign-stream detection (a VEP record is
  rejected), and the quality rules. It also covers lattice routing (all-even
  goes to step2, odd-containing goes to step1) and the `mixed lattice`
  rejection (a step1 year with one even-only covered day). A half-covered
  even-only day is not counted, and the stored-bytes checker agrees with the
  decoder on every case.

## Size and realized scope (build of 2026-12-24)

- Download: 100 station files, none missing or invalid. The miniSEED totals
  360,513,536 bytes (`mseed_bytes` in `download.latest.log`), and the whole
  downloads directory 360,675,771 bytes, including the listing, the license
  page, the sha256 list and markers.
- Rejected: 16 of the 100 station-years, all as incomplete: 060A, E51A,
  L47A, TOLK, U49A, U51A, V49A, V51A, V53A, W49A, W51A, W53A, X52A, Y22D,
  Y52A and Y54A. Most of them hold a single contiguous segment of about 0.667
  of the year. No station-year was rejected for range, degeneracy or mixed
  lattice.
- Output: **84 samples, 262,342,986 bytes** (uint8) in two series.

### `ta_q330_soh_supply_current_vec_ma_step1_u8` (1 mA lattice)

- **47 samples, 146,893,375 bytes.** Stations: 121A 155A 255A D49A D52A D54A
  E44A E48A E53A F45A F49A F52A G45A G47A H45A H47A H56A I46A I49A I55A J45A
  J47A J49A J55A K46A K48A K51A K55A L49A M47A M49A M51A N48A O20A O51A O53A
  O55A P48A P50A P52A P55A Q48A Q52A S50A T50A Z50A Z53A.
- Values 39-106 mA. 35-50 distinct values per sample, a maximum dominant
  share of 0.317 and an odd-value share of 0.44-0.56 per sample.
- 23 samples are 100% complete and the lowest completeness is 0.920. There
  are 116 segments in total.
- All units are "Quanterra 330 Linear Phase Composite". 45 stations are east
  of 95° W and 2 lie between 95° W and 110° W (121A, O20A).

### `ta_q330_soh_supply_current_vec_ma_step2_u8` (2 mA lattice)

- **37 samples, 115,449,611 bytes.** Stations: 153A 214A 253A 257A 435B A04D
  B05D C06D D04E D47A EPYK G03D G55A H52A I03D I05D I52A J04D K04D KSCO L44A
  M02C M65A N02D N50A N53A N55A O02D Q50A R49A R51A R58B SUSD TCOL TUL1 W39A
  X43A.
- Values 40-236 mA. The reference sites with extra loads draw 126-236 mA.
  17-33 distinct values per sample, and the largest dominant share is 0.570
  (M65A).
- 19 samples are 100% complete and the lowest completeness is 0.916. There
  are 89 segments in total.
- 34 units are "Quanterra 330 Linear Phase Composite" and 3 are "330HR".
  18 stations are east of 95° W and 4 between 95° W and 110° W (435B, KSCO,
  SUSD, TUL1). 15 are west of 110° W: 13 in the contiguous West, plus EPYK
  (Yukon) and TCOL (Alaska).

Every kept sample in both series has an active-day fraction of 1.0, and no
overlap values mismatch.

## Known questions

- **Sibling risk.** This is the fourth Q330 SOH channel from the TA, next to
  VEP (u8), VM1 (i8) and VCO (u16). VEC is a different physical sensor: load
  current, not bus voltage. On the same 20 stations and probe days:

  | Statistic | VEC | VEP |
  | --- | --- | --- |
  | Top delta symbols | 0, ±1/±2, **±16-18** | 0, ±1, ±2, ±3 |
  | H(delta) | 1.6-2.5 bits | 1.2-1.8 bits |
  | H(x\|x-1) | 1.1-1.8 bits | 0.9-1.3 bits |
  | xz -9 ratio | 3.8-6.1x | 5.6-8.4x |

  `zlsim.py gate` (Strict v2) on the split recipe gives verdict **STRONG**,
  with no redundant series and no sibling clones:

  | Series | Best ratio | Top op | Production gap | Nearest family (fdist) |
  | --- | --- | --- | --- | --- |
  | step1 | 3.94 | `zl.delta_int` | -9.65% | `tr_ood:request_key_size_u8` (0.328) |
  | step2 | 4.78 | `zl.delta_int` | -30.52% | `esa_worldcover` landcover (0.593) |

  No EarthScope TA family (VEP, VM1, VCO) is among the 10 nearest neighbours
  of either series. Before the split, the combined series measured fdist
  about 0.61 against VEP and about 1.24 against VM1.
- **Lattice split (resolved by routing).** 37 of the 84 kept loggers report
  only even counts and 47 report on every count. Channel, Scale
  (1000 counts/A) and unit are the same, and the values are native counts.
  The judge's Strict v2 pre-check found the two lattice subsets to be distinct
  regimes: step1 vs step2 fdist 1.465, gap -9.65% vs -30.52%, best_bf 3.94 vs
  4.78. The station-years are therefore routed into two lattice-pure series,
  following the LQN gain-lattice precedent, rather than mixed in one.
  - The lattice does correlate with region. Every step1 logger is east of
    108.3° W, and all 15 western and Alaska/Yukon kept loggers, including the
    three 330HR units, are step2. Step2 also has 18 eastern loggers.
  - The cause (SOH ADC configuration or firmware) is not documented in the
    metadata.
- **Interleave advisory on step1** (`lag 8, ratio 0.0`). This is not
  interleaving: VEC is one scalar channel. With ±1 mA dithering, the
  equal-neighbour fraction is about 0.5 at every lag. A spot check of 6 step1
  files gave 0.45-0.56 for lags 1, 2, 4, 6, 8, 12 and 16, with no lag-8
  peak. Whether the median |x[i]-x[i-L]| that the screen uses comes out as 0
  or 1 therefore depends on chance, which yields ratio 0 at some lag. Step2
  (±2 mA steps, equal-neighbour fraction about 0.6) does not trigger it.
- **Housekeeping.** VEC is SOH housekeeping, but it is a calibrated physical
  measurement (amperes, documented scale), not a flag or an ID.
