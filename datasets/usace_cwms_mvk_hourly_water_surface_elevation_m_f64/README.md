# USACE CWMS, Vicksburg District (MVK): Hourly Water-Surface Elevation Aug 2017-2025, Float64 m

Hourly instantaneous water-surface elevation from the U.S. Army Corps of
Engineers Corps Water Management System (CWMS). The time series are
`<Location>.Elev.Inst.1Hour.0.DCP-rev`, from Vicksburg District GOES
data-collection-platform gauges, revised by the district. Each sample is one
gauge location's record for 2017-08-01T00Z to 2025-12-31T23Z (at most 73,800
values), stored as little-endian IEEE float64 metres. The bits are exactly
the double that CWMS serves with `unit=SI`. The download window is
2016-2025, but rows before 2017-08-01 are not emitted (see "Why 2016 is
excluded" and "Why the build starts 2017-08-01").

Realized output (build of 2026-12-23): 117 samples, 8,490,292 values,
67,922,336 bytes, median 72,995 values per sample (range 55,460-73,794).
Of the 140 pinned locations, 17 were rejected as off_lattice and 6 as
out_of_range.
`expected_samples.tsv` pins each sample's value count and sha256.

Site types: Mississippi, Red, Ouachita, Yazoo and Arkansas river stages;
reservoir pools and tailwaters (Sardis, Enid, Grenada, Arkabutla, Degray,
Blakely, Narrows, Ross Barnett, ...); Red River lock-and-dam upper and lower
pools; and landside/riverside gauges at levee drainage structures and pumping
plants. All of them measure the open-water surface elevation.

## Source and license

- API: `https://cwms-data.usace.army.mil/cwms-data/timeseries`, the public
  CWMS Data API. Access is anonymous and needs no key.
- License: a U.S. Government work, so public domain under 17 U.S.C. 105
  ("Copyright protection under this title is not available for any work of
  the United States Government"). The usace.army.mil policy pages return 403
  to scripted clients, so `download.sh` fetches the statute text from
  law.cornell.edu and fails if that sentence is missing. Only MVK's own
  `DCP-rev` version is used. Partner-supplied versions in other offices
  (USGS-raw, SFWMD, APCO) are not touched.

## Location selection (`locations.tsv`, pinned 2026-12-23)

`discover.sh` (`scripts/discover.py`) reads two catalog responses:

1. `catalog/TIMESERIES?office=MVK&like=^[^.]+\.Elev\.Inst\.1Hour\.0\.DCP-rev$`
   returns 169 MVK entries, all with unit m.
2. Keep entries whose catalog extent covers the whole window
   (earliest-time <= 2016-01-01T00Z and latest-time >= 2026-01-01T00Z).
   Every extent ends at 2026-09-14, so the backend appears frozen.
3. Using `catalog/LOCATIONS?office=MVK`, drop locations whose name or
   description mentions a piezometer, seepage, groundwater or a well. This
   removes `Buck Chute-Water Elevation`, described as "Buck Chute Piezometer
   Site Water Elevation", which also fails the extent rule.

That leaves 140 locations. By location kind and type: 84 SITE/Stream Gauge,
9 PROJECT/RESERVOIR, 6 SITE/RESERVOIR (tailwaters and pools), and 41
untyped SITE or PROJECT entries (structure and pump landside/riverside,
lock-and-dam pools, tailwaters, Wallace Lake).

## Download

There is one request per location. A 10-year hourly window fits on a single
page with `page-size=100000`.

```
GET /cwms-data/timeseries?office=MVK&name=<loc>.Elev.Inst.1Hour.0.DCP-rev
    &begin=2016-01-01T00:00:00Z&end=2025-12-31T23:59:59Z&unit=SI&page-size=100000
Accept: application/json;version=2
```

Each response is about 2.8 MB, about 395 MB in total. Probes took 3-15 s per
request. Every response is validated:

- `name`, `office-id`=MVK, `units`=m and `interval`=PT1H must match;
- `value-columns` must be `[date-time, value, quality-code]`;
- `total == len(values)` and no `next-page`, so the response is one complete
  page (the response always carries a `page` cursor);
- there are at most 87,672 rows, with strictly increasing on-the-hour
  timestamps inside the window.

Invalid payloads are retried. `download_inventory.json` records the URL,
size, SHA-256 and row and non-null counts. A catalog snapshot is stored for
provenance. The run fails if more than 2% of the locations fail.

## Build

- Build window: rows with timestamps before 2017-08-01T00Z are skipped.
- Missing-value policy: drop rows whose value is null or non-finite, or
  whose CWMS quality code has the validity bit MISSING (0x4) or REJECTED
  (0x10). Everything else is kept as stored. In the probes that was quality 0
  (unscreened) plus a few `0x80000A83` and `0x80001383` values (manual
  replacement, protected). Gaps are not filled.
- A location is rejected if any of these holds:
  - it has fewer than 36,900 kept values (50% of the 73,800 hourly slots
    2017-08-01T00Z..2025-12-31T23Z);
  - a value lies outside -50..1000 m;
  - fewer than 97% of its values sit on the 0.01 ft lattice
    (`|x/0.003048 - round(x/0.003048)| < 1e-4`);
  - it has fewer than 50 distinct values;
  - one value holds more than 50% of its values.
- Conversion: the JSON number is parsed to the same binary64 and written
  with `struct.pack('<d')`. There is no rounding, rescaling or datum offset.
- Outputs: `filtered/<id>/location_decisions.tsv` records every decision.
  The index rows carry the location, native datum, sha256 and min/max.

### Why 2016 is excluded

The first full build showed that in 2016 the district stored many sites in
another representation. Values are off the 0.01 ft lattice, for example
Belzoni 8,736/8,736 off in 2016 against 0-39 per year in 2017-2025, Natchez
6,535/8,758, and Batesville 7,273/8,741. Over 2016-2025 that pushed about 35
genuine sites down to an 85-93% lattice share. Nine sites (Arkabutla
Tailwater, Bodcau Tailwater, Cairo, Canal 43, HWY 82, Hollandale, Little Rock,
Memphis, New Orleans) also carry about 3,200-5,300 rows each of the fill value `5.479368675060338e+307`, with quality 0, in
early 2016. Mixing that year in would break the one-representation rule.
Rounding the values would break the bit-exact rule. The download still
requests 2016-2025 and validates every row, so this choice can be audited
from the stored responses. The 2020-only author probe did not reveal this.

### Why the build starts 2017-08-01

January-July 2017 still carries the tail of the district's 2016 datum
processing. Three artifact classes are visible in the stored responses:

- Sardis Lake-Tailwater and Grenada Lake-Tailwater: 4,914 rows each
  (2017-01-01T01Z..2017-07-25T15Z) carry the datum twice, a constant extra
  +204.00 ft and +160.01 ft. At 2017-07-25T16Z the values drop from
  123.514 m to 61.335 m and from 97.307 m to 48.536 m.
- 2017-03-16T18Z..2017-03-17T12Z: about 18 rows of stage without the datum
  (for example Murfreesboro 99.34 m dropping to about 30.8 m) at 11 accepted
  sites: Grady, Grenada Lake-Tailwater, Lake Village, Murfreesboro, Sarah,
  Sardis Lake-Tailwater, Shreveport, Transylvania, Warren, Webb and Whaley.
  Wabbaseka, which is rejected anyway, also has it.
- The 2017-01-01T00Z row at 23 accepted sites holds 0.30-0.65 times the next
  hour's value, which looks like a second feet-to-metres conversion (for
  example Wilmot 8.3910879168 m, then 26.435304 m at 01Z).

One uniform start date of 2017-08-01T00Z removes all three without editing
any value. The excluded 2017 months are about 6% of the download.

### Rejected locations and kept glitches

- off_lattice (17): Canal 43, Clarksdale_BigS, Helena, Little Rock, Memphis
  and Grace are in another representation (0-29% lattice share). Cairo
  (70%) is off until 2020. Catahoula Center, Fool River Pump LS/RS,
  Hernando, Jonesville L&D-Lower, Locopolis, Long Branch-RS, Marks_Cassidy,
  Marks_Coldwater and Sardis Lake fall between 82% and 96.9%. (Hernando,
  96.93%, became off_lattice when the window moved to 2017-08.)
- out_of_range (6): Como, McKinney Pump, Stuttgart, Tendal, Wabbaseka and
  Wild Cow Weir-Upper hold stored spikes below -50 m (down to -3032 m;
  Stuttgart has 552 rows stuck at -335.15 m).
- Accepted sites keep as-stored glitches that stay inside the -50..1000 m
  range. They are DCP-rev content, the policy is not to edit values, and
  they are kept. This is what remains in the 2017-08..2025 output
  (checked on the stored bytes):
  - Ha Ha Bayou Pump-Riverside: 56 isolated 0.0 m readings (about 0.09%;
    the other values are 10 m or more).
  - Ross Barnett-Tailwater: 36 readings at 0.0 or 0.003 m in four runs in
    July and August 2019, the longest 15 h.
  - Warren: a 56 h run at 425.726352 m (2020-05-30T09Z..2020-06-01T16Z).
  - Leland: 4 h at 277.76 m (2020-08-11). Macon Lake: 4 readings at
    428.32 m in three bursts (September and December 2017).
  - Star City: two readings near -10.4 m (2019-10-04). Pearl River: one
    -1.54 m reading (2019-10-22).
  - Asc Tippo Str-LS: its last 604 hours (2025-12-06T17Z..2025-12-31T23Z)
    hold a constant 30.48 m (exactly 100.00 ft, a placeholder). Connerly Dam
    has 83 h at 30.48 m in August 2019.
  - HWY 82: 93 h flat at 24.390096 m (2020-06-12T20Z..06-16T16Z), its minimum.
  - Darling: a step up of about 15 m on 2017-09-01 (49.75 m to 65.37 m),
    a smooth recession, then a step back down to about 48 m at 2017-09-05T18Z.
  - Long flat stretches at regulated or ponded gauges, which may be a gate
    that stayed closed or a stuck sensor. The longest unchanged runs are
    Bodcau Lake-Tailwater 3,987 h, Wallace Lake-Tailwater 2,424 h, Ha Ha
    Bayou Pump-Landside 1,567 h, Reed Road 1,421 h and Bodcau Lake 1,318 h.
    No site's mode share exceeds 9.3%.
  - New Orleans has 385 values below 0.5 m. These are low Mississippi stages
    near the datum, not glitches.

### Why 97% rather than 99% on the lattice

The lattice test exists to keep one representation: the binary product of
0.01-ft readings and 0.3048. A location in another representation scores
about 0%. For example, Memphis is on a datum-shifted lattice (ft values like
202.00076...); in the 2020 probe it scored 0.000, and over 2017-08..2025 it scores 19%. On-representation series score 97.9-100%.
The off-lattice remainder is linear gap interpolation that the district
stored in DCP-rev, sometimes flagged (`0x80000A83`, replacement method
linear interpolation) and sometimes not (quality 0, e.g. 31.065 ft between
31.05 and 31.13). In the 2020 probe year, 7 of 26 on-representation sites
fell between 97.9% and 99%. Over 2017-08..2025, accepted sites range from
97.25% (Darling) to 99.997%. A
99% threshold would drop genuine sites for a cosmetic reason, so the
threshold is 97%. Off-lattice values are kept as stored, never rounded.

## Verify

`verify.sh` (`scripts/verify.py`) re-parses each response with Decimal
floats, decodes the quality bits, and applies the lattice test in exact
rational arithmetic. Each sample must be byte-identical to that
re-derivation, the index fields and manifest counts must match, every series
must be non-constant, and there must be at least 50 samples with a median of
at least 1,000 values. If `expected_samples.tsv` is present (written after
the first build), each sample's value count and sha256 must also match it.
DCP-rev data can be re-revised upstream, so a mismatch there means upstream
drift, a transient failure; re-pin it deliberately.

## Probe evidence (2026-12-23)

- 2020 probe, 26 locations of every type: Memphis was rejected as
  off-lattice; the other 25 had a mode share of at most 5.2% (Ross Barnett
  pool), 340-3,400 distinct values per year, and zlib 2.2x-7.6x. None comes
  near the 80% one-value fill warning.
- Degray Lake 2016-2025: 87,541 non-null values, 2,779 distinct, zlib 5.0x,
  and about half the values are not representable with 6 decimals
  (unrounded product form).
- Strict v2 (`zlsim.py gate`) on the realized 117-sample 2017-08..2025
  output: verdict OK. The nearest family is `appliances_energy_uci:appl_t2`
  at fdist 0.174, then `appl_t8` at 0.228. No clones, no sibling clones, no
  fill or interleave warnings, best_bf 14.7 (`zl.delta_int`), production gap
  -2.9%, mode share 1.6%.
- Strict v2 on the earlier 118-sample 2017-2025 output: verdict OK.
  The nearest family is `appliances_energy_uci:appl_t2` at fdist 0.179, then
  `appl_t8` at 0.22. No clones, no sibling clones, no fill or interleave
  warnings, best_bf 15.9 (`zl.delta_int`), mode share 1.5%.
- Strict v2 on 19 one-year probe samples (author phase): verdict OK. The
  nearest family is `appliances_energy_uci:appl_press_mm_hg` at fdist 0.22,
  then Binance kline prices at about 0.26-0.29, all non-clones.
  `usgs_nwis_gage_height_daily` is not among the 10 nearest neighbours.
  best_bf is 13.8 and the production gap +12.4%.

## Novelty and caveats

- New source: no recipe, registry or ledger entry uses the CWMS Data API.
  The closest families share the measurement type `streamflow_stage`:
  `usgs_nwis_gage_height_daily` (f64, USGS daily-mean decimal feet) and
  `usgs_waterdata_iv_gage_height_centift_i16` (USGS 15-minute values as
  int16). This recipe holds hourly instantaneous SI doubles in product form
  from a federal dam, levee and navigation operations database. It is the
  same physical modality (water level), so the novelty is new source and new
  representation, not a new modality.
- Width honesty: every value is 0.01 ft x 0.3048, so a judge may see the
  stream as centifeet integers widened to f64. Counter: CWMS stores and
  serves this double natively in SI, and the unrounded product mantissas are
  the source bytes.
- 2016 to July 2017 is fetched (about 16% of the download) but not emitted;
  see above.
- Datums differ by site (mostly NGVD-29; Steele Bayou, Helena and Leland
  are NAVD-88). Raw stored values are kept; magnitudes span about 0-130 m.
- Landside/riverside and upper/lower pairs at the same structure are
  different water bodies with different regimes (pumped or ponded interior
  vs. river). They are separate samples of the one primary series, not
  sibling series.
