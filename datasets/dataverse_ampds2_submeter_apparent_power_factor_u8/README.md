# AMPds2 per-minute apparent power factor, 21 meters (uint8 hundredths)

AMPds2 ("The Almanac of Minutely Power dataset, Version 2"; Makonin et al.,
Simon Fraser University) is the metering record of one house in Burnaby, BC,
Canada, from 2012-04-01 to 2014-04-01. It is published on Harvard Dataverse at
[doi:10.7910/DVN/FIE0S4](https://doi.org/10.7910/DVN/FIE0S4). The electricity
part comes from DENT Instruments PowerScout 18 multi-circuit meters that log
once a minute. There is one file per meter, `Electricity_<METER>.tab`, with
1,051,200 rows (730 days x 1,440 minutes, gap-free) and 12 columns:
`unix_ts,V,I,f,DPF,APF,P,Pt,Q,Qt,S,St`.

This recipe keeps only **APF**, the apparent power factor (real power P over
apparent power S, dimensionless, 0.00-1.00 at the meter's 0.01 resolution).
It stores APF as uint8 hundredths, `v = round(APF*100)` in 0..100, which is
exact and reversible. One sample is one meter's complete 2-year record of
1,051,200 values in time order.

## License

Dataverse version 3.1 (RELEASED 2020-01-16) carries this `termsOfUse`:

> Creative Commons Attribution licence (CC-BY) see
> https://creativecommons.org/licenses/by/4.0/
>
> You must cite:
>
> Makonin, S. et al. Electricity, water, and natural gas consumption of a
> residential house in Canada from 2012 to 2014. Sci. Data 3:160037 doi:
> 10.1038/sdata.2016.37 (2016).

The structured `license` field of that version is null, so the termsOfUse
text is the grant. All 21 files used here are `restricted = false`.
`download.sh` aborts unless the version is 3.1 RELEASED and the terms contain
the CC BY 4.0 URL and the required citation. **Required citation:** Makonin
et al., Sci. Data 3:160037 (2016), doi:10.1038/sdata.2016.37. Also cite the
dataset DOI 10.7910/DVN/FIE0S4.

## Scope

All 21 per-meter files, whose ids, APF varIds and fingerprints are pinned in
`sources.tsv`:

| meter | circuit (DDI description) |
|---|---|
| B1E | North bedroom |
| B2E | Master/south bedroom |
| BME | Basement plugs & lights |
| CDE | Clothes dryer |
| CWE | Clothes washer |
| DNE | Dining room plugs |
| DWE | Dishwasher |
| EBE | Electronics workbench |
| EQE | Security/network equipment |
| FGE | Kitchen fridge |
| FRE | HVAC furnace fan & thermostat |
| GRE | Garage sub-panel |
| HPE | Heat pump |
| HTE | Instant hot water unit |
| OFE | Home office |
| OUE | Outside plug |
| RSE | Rental suite sub-panel |
| TVE | Entertainment TV/PVR/amp |
| UTE | Utility room plug |
| WHE | Whole house |
| WOE | Kitchen wall oven |

Realized output: 21 samples x 1,051,200 values = 22,075,200 bytes.

Excluded:
- the other 11 columns, in particular **DPF**. DPF is the displacement power
  factor, a sibling column that is near-binary (0.99/1.00 for most rows). It
  would be a sibling clone of this series with little content.
- `Electricity_I/P/Q/S.tab`, multi-meter matrices of other quantities.
- `Electricity_Billing.tab`, `Electricity_Monthly.tab` and
  `Electricity_Statements.pdf`.
- the water and natural-gas files.

## Homogeneity

There is one quantity (APF), one unit and lattice (hundredths, 0-100), one
meter model and logging process (PowerScout 18, 1 min), one house and the same
2-year span for every sample. The meters differ only in the load they serve,
which is the natural variation of this family. For example:

- the heat pump sits around 0.70-0.72 when its compressor runs and around 0.97
  in another state;
- the fridge is bimodal;
- the furnace fan holds steady around 0.68;
- the network equipment stays around 0.75 (max 0.83);
- intermittent appliances are dominated by their off-state reading.

GRE, RSE and WHE are panel-level meters that aggregate several circuits. They
measure the same quantity with the same instrument, and their APF is a blend
of loads (WHE median 0.90).

## Known characteristics (fill-dominated samples)

Several intermittent-appliance circuits spend most of the two years idle. At
idle the meter reports a constant APF, 1.00 for some circuits and 0.00 for
others. In the realized build (2026-12-21), four meters have a single
code holding at least 80% of their 1,051,200 minutes:

| meter | top code | top-code share | distinct codes |
|---|---|---|---|
| DWE, dishwasher | 100 | 97.8% | 80 |
| CWE, clothes washer | 100 | 97.1% | 90 |
| WOE, wall oven | 0 | 97.1% | 63 |
| DNE, dining room plugs | 100 | 86.7% | 70 |

The next highest are OUE (code 100, 76.5%), CDE (code 0, 66.0%), EBE (code
100, 55.1%) and B1E (code 5, 51.7%). GRE was expected to be fill-dominated
from its DDI mean (0.025), but its top code (0) holds only 40.0% and it has
64 distinct codes, because it varies at low values. All other meters have a
top-code share at or below 41%.

These are real meter readings (the idle-state value), not fill or sentinel
values. `verify.sh` prints the exact top-code share of every meter, and the
index carries `top_code` and `top_code_share`. The recipe keeps the whole
population and documents them here rather than hiding them, so a reviewer
can drop the four meters above if preferred (that would leave 17 samples,
17,870,400 bytes).

The single house is the main scope caveat. The counter-argument is that this
is 21 independently sub-metered loads with two full years of minutes each.

## Files and pipeline

- `sources.tsv`: per meter, the file id, filename, APF varId, caseQnty, APF
  UNF v6 fingerprint, and DDI min/max/mean/median. Generated from the 21 DDIs
  on 2026-12-21. Some files were re-uploaded with different ids (CDE 2741426,
  WHE 2741423); the others are in 26994xx.
- `download.sh`:
  1. Fetches the version 3.1 JSON and checks the license, release state and
     the 21 files (`check-metadata`).
  2. Per meter, fetches the DDI and checks the file id, name, caseQnty
     1051200, the APF varId name, vald/invd and the pinned UNF (`check-ddi`).
  3. Per meter, fetches the APF column subset
     `/api/access/datafile/<id>?variables=<varId>` (curl `-fL`, retries,
     `--speed-limit 1024 --speed-time 120`, `--max-filesize`, no
     `--max-time`). A failed subset is re-fetched from zero because it is
     generated per request.
  4. Validates each subset (`check-subset`): header `APF`, exactly 1,051,200
     value lines, every value finite, an exact hundredth and in [0,1]. The
     recomputed **UNF v6** of the column must equal the pinned DDI UNF, and
     the mean and min/max must equal the DDI statistics.

  The UNF is the content checksum here, since on-the-fly subsets have no
  static checksum. It also pins row order. The UNF implementation was
  validated against the real DDI UNF of the HPE column during authoring.
- `build.sh` → `scripts/ampds_apf.py build`: re-runs the DDI and subset checks
  from local files and writes `round(float(s)*100)` as one byte per row to
  `samples/<id>/ampds2_meter_apf_hundredths_u8/<METER>.bin`. It also writes
  `index/<id>/samples.jsonl` (standard fields plus `min`/`max` from the stored
  uint8, `sha256`, meter, file id, varId, UNF, start timestamp 1333263600,
  cadence 60 s, distinct codes, top-code share), `filtered/<id>/meters.tsv`
  and `build_summary.json` (with sha256 per sample).
- `verify.sh` → `scripts/verify_samples.py`: independent of the build code.
  - Re-parses each subset with `decimal.Decimal` (`Decimal(s)*100` must be
    integral and in 0..100; empty, NaN or malformed lines are fatal, the same
    policy as the build).
  - Recomputes the UNF with a separate Decimal-based formatter and requires
    each `.bin` to equal the re-derived bytes.
  - Checks the index fields, min/max and sha256, and the manifest
    sample_count and total_size_bytes.
  - Rejects constant and byte-identical samples, and reports fill-dominated
    samples.

## Missing values

None expected: every DDI reports vald = 1,051,200 and invd = 0 for APF. Any
empty, NaN, malformed, off-lattice or out-of-range value is fatal. Nothing is
filled or replaced.
