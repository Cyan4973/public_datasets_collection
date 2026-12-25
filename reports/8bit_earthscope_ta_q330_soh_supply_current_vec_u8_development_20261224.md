# EarthScope TA Q330 SOH main supply current (VEC) uint8 development

## Outcome

Accepted `earthscope_ta_q330_soh_supply_current_vec_u8`. It holds the Quanterra Q330 datalogger's main supply current draw from the USArray Transportable Array:
- SEED channel `VEC`, empty location code, 0.1 samples/s.
- Scale 1000 counts/A, so 1 count = 1 mA.
- One complete 2013 station-year per sample, stored as native integer counts in uint8.

Loggers report VEC on one of two count lattices, so the output has two lattice-pure primary series:
- `ta_q330_soh_supply_current_vec_ma_step1_u8`: 1 mA steps.
- `ta_q330_soh_supply_current_vec_ma_step2_u8`: 2 mA steps. Counts are even only and stored undivided.

The first judge review (repair cycle 1) found the single mixed series to be two compression regimes and asked for this split. The rebuilt recipe matches the requested scope exactly.

This is a new quantity, load current, from a known source. It is the fourth TA Q330 state-of-health channel in the corpus, after:
- VEP supply voltage (`earthscope_ta_q330_soh_supply_voltage_vep_u8`);
- VM1 mass position (`earthscope_ta_q330_sts2_mass_position_vm1_i8`);
- VCO oscillator control (`earthscope_ta_q330_soh_vco_control_u16`).

No VEC or other supply-current family exists locally or downstream at any width.

## Source and rights

- Data: NSF EarthScope (formerly IRIS DMC) fdsnws-dataselect, one request per station-year: `net=TA&sta=<sta>&loc=--&cha=VEC&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00`.
- Station metadata: fdsnws-station text listing.
  - 659 VEC epochs at 651 stations overlap 2013, all at Scale 1000.0, ScaleUnits A, 0.1 sps and an empty location code.
  - 222 stations have one standard `Quanterra 330…` epoch spanning the whole year.
  - 8 of these returned no data in a two-day probe and were dropped.
  - 100 of the remaining 214 are pinned in `selection.tsv`, evenly spaced (`floor(i*214/100)`) in station-code order, `060A` .. `Z53A`.
  - `check-station` re-checks every pin against the live listing.
- Download: 100 of 100 fetched, 0 no-data and 0 invalid. The miniSEED totals 360,513,536 bytes, and the downloads directory 360,675,771 bytes.
- License: CC BY 4.0.
  - The EarthScope data-license page (44,906 B, sha256 `43b8e6d2…`) says: "Effective immediately, all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". It names GAGE and SAGE.
  - TA was operated for EarthScope/SAGE. This is the same basis as the accepted VEP, VM1, VCO, BDF and Hyperion TA recipes.
  - `download.sh` re-checks the sentence on every run.
- Citation: IRIS Transportable Array (2003), doi:10.7914/SN/TA.

## Shape and conversion

- Natural record: one station's VEC stream over calendar year 2013, at most 3,153,600 values.
- Decoding:
  - Pure-stdlib miniSEED 2.4 parser and Steim2/Steim1 decoder, with an X0/Xn check on every record.
  - Stream ID, encoding, word order and rate pair are asserted. All realized records are 4096-byte Steim2.
- Assembly:
  - Records are sorted by time and overlaps de-duplicated, with 0 mismatching values.
  - The stream is trimmed to 2013 UTC.
  - Gaps are concatenated without fill: 116 segments in step1 and 89 in step2.
- Quality policy. A station-year is kept only if:
  - it is at least 90% complete;
  - all values are in 0..255 (otherwise it is rejected, never clipped);
  - it has at least 8 distinct values;
  - no single value covers 60% or more;
  - at least 50% of covered days have a daily range of at least 8 mA.
- Routing:
  - All in-year values even: step2.
  - Any odd value: step1.
  - A step1 year with any even-only covered UTC day would be rejected as `mixed lattice`. There were 0.
  - Every series must keep at least 20 station-years.
- Verification: `verify.sh` recomputes the lattice and the even-only days from the stored bytes.
- Sibling SOH channels (VEP, VEA, VKI, VCO, LCQ, VM*) are not collected.

## Accepted output

- Pinned station-years: 100
- Rejected: 16, all incomplete: 060A E51A L47A TOLK U49A U51A V49A V51A V53A W49A W51A W53A X52A Y22D Y52A Y54A. Eleven of them hold one segment covering about 0.666 of the year.
- Primary samples: 84 in two series
- Primary values = primary bytes: 262,342,986

| | step1 (1 mA lattice) | step2 (2 mA lattice) |
| --- | --- | --- |
| Samples | 47 | 37 |
| Bytes | 146,893,375 | 115,449,611 |
| Min / median / max values per sample | 2,902,698 / 3,153,596 / 3,153,600 | 2,887,783 / 3,153,600 / 3,153,600 |
| Completeness | 0.920–1.0 (23 complete) | 0.916–1.0 (19 complete) |
| Segments (max) | 116 (P48A 8) | 89 (EPYK 14) |
| Value range | 39–106 mA | 40–236 mA |
| Distinct values (median) | 35–50 (39) | 17–33 (22) |
| Dominant share | 0.162–0.317 | 0.173–0.570 (M65A) |
| Zero first differences | 0.373–0.544 | 0.533–0.694 |
| Odd-value share | 0.442–0.560 | 0 |
| Loggers | 47 × 330 Linear Phase Composite | 34 × 330 LPC, 3 × 330HR |
| Regions | 45 east of 95° W; 121A, O20A at 95–110° W | 18 east, 4 at 95–110° W, 15 west incl. EPYK (Yukon), TCOL (Alaska) |
| Aggregate SHA-256 (sample_path order) | `ec724999dca3fb3bb263a85910627be3ac209584b1d1cace8f36ea2dd9ff2176` | `edae48f9ba28932d2165a4b12845c0d3d00d8f0259e3bfbaa0f05c863f9be27a` |

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge, exit 0.
  - The selftest includes the new routing, mixed-lattice and half-covered-day cases.
  - All 84 samples are byte-equal to a re-decode of the pinned sources.
  - The lattice, recomputed from the stored bytes, is correct.
  - Per-series manifest totals match.
- Independent decode: a separate struct-based Steim2 decoder written by the judge (sort, overlap drop, trim) reproduces the stored bytes exactly for:
  - step1: 121A, D49A, Z50A;
  - step2: TCOL, 214A, 153A.

  These include gapped and partial years.
- Bytes, from a stdlib pass over all 84 files:
  - Every step1 sample has gcd(Δ) = 1. Every step2 sample has gcd(Δ) = 2 and no odd value.
  - value_count equals file size, and sha256 matches the index.
  - There is no near-duplicate pair: the minimum histogram L1 is 0.114 in step1 and 0.189 in step2.
- Rights: the judge read the CC BY 4.0 sentence in the downloaded page; its sha256 matches the manifest. There are no credentials in any script and no personal data.
- Novelty:
  - VEC appears in `datasets/` only in the VEP and VCO "not collected" lists.
  - `novelty.py --terms` matches only this candidate. Registry and downstream have none.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `novelty.py --url` still crashes ("Invalid IPv6 URL", a tool bug), so the URL check was done by grep.
- Strict v2: STRONG.

  | Series | best_bf | Top op | Gap | Nearest family (fdist) |
  | --- | --- | --- | --- | --- |
  | step1 | 3.94 | `zl.delta_int` | −9.65% | `tr_ood:request_key_size_u8` (0.328) |
  | step2 | 4.78 | `zl.delta_int` | −30.52% | `esa_worldcover` landcover (0.593) |

  There are no redundant series, sibling clones (step1 vs step2 fdist 1.465) or fill warnings.
- Interleave advisory on step1 (lag 8, ratio 0.0): false positive. VEC is one scalar channel. The equal-neighbour fraction is flat at 0.47–0.51 for lags 1–31 (K51A: 0.37 at every lag). So the screen's median |x[i]−x[i−L]| comes out 0 or 1 by chance, and the ratio median over 6 files can land on 0.
- Documentation corrections (non-blocking; the bytes are unaffected and the numbers here are authoritative):
  1. Both `semantic_meaning` strings and the README call the ±16–18 mA motif a "two-state load-switching process … about 3-4% of transitions" from "a power-cycled load such as the GPS". Measured on every sample, it is a **single-sample upward spike**:
     - 99.3–99.9% of ≥12 mA up-jumps return on the next sample;
     - height +15–18 mA (median 16);
     - median spacing 14–15 samples (about 150 s);
     - |Δ| in 16–18 is 6–12% of transitions, and |Δ|≥12 is 13.0–13.5%.

     The cause of the periodic event is not documented.
  2. The step2 "reference sites with extra loads draw 126–236 mA" are exactly the three 330HR units: 214A 172–236, KSCO 134–186 and TUL1 120–174. The lower bound is 120, not 126.
