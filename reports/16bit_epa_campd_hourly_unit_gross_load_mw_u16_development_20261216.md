# EPA CAMPD hourly unit gross load (integer MW) uint16 development

## Outcome

Accepted `epa_campd_hourly_unit_gross_load_mw_u16` from the US EPA Clean Air
Markets Program Data (CAMPD) 2023 state hourly-emissions bulk files.

The family is the hourly gross electrical output of individual fossil-fuel
generating units (combined-cycle units, coal and gas boilers, combustion
turbines), as recorded by each plant's 40 CFR Part 75 data acquisition and
handling system. It is distinct from these accepted families:

- `eia930_ba_hourly_balance_mw_i32`: balancing-authority aggregate MW, 32-bit.
- `aemo_nem_fpp_bess_4s_measured_mw_f32`: battery SCADA at 4 s.
- `ceda_ukdale_iam_appliance_power_u16` and the downstream `power_global_*`
  families: household and appliance consumption.

No other local or downstream family is per-generator dispatch power.

## Source and rights

- Source: `https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-<st>.csv`.
  These are anonymous direct downloads. The keyed listing API is not used.
- States: 29 pinned state files: AR AZ CO CT DE IA ID LA MA MD ME MN MS MT
  ND NE NH NM NV OK OR RI SC SD UT VT WA WV WY.
- Download size: 2,258,348,687 bytes. The national 2023 set is 7.87 GB, above
  the per-candidate cap.
- Pinning: each file is pinned by byte size, S3 multipart ETag (recomputed
  locally from 5 MiB part MD5s) and Last-Modified date in `sources.tsv`.
- Observed SHA-256 values are logged in `logs/<id>/observed_sources.tsv`.
- License: EPA Data License (<https://edg.epa.gov/EPA_Data_License.html>):
  "Unless otherwise specified, all data produced by the U.S EPA is by default
  in the public domain and is not subject to domestic copyright protection
  under 17 U.S.C. § 105."
- Part 75 emission and operating data are public under Clean Air Act §114(c).
- The same license evidence backs the accepted
  `epa_radnet_fixed_gamma_window_cpm_u16`.

## Shape and conversion

Each natural record is one generating unit (Facility ID + Unit ID) over the
calendar year 2023: 8,760 hourly rows in Date/Hour order.

The `Gross Load (MW)` column is selected by header name:

- An ASCII-integer cell becomes that value in MW.
- A blank cell with Operating Time 0 or blank becomes 0 MW (unit offline).
- A blank cell with Operating Time > 0 counts as missing.
- Anything else is invalid.

Values are written as little-endian uint16. Steam load, emissions, heat
input and descriptor columns are excluded.

Pre-declared unit-year policy, shared by the build and the independent
verifier: a unit-year is dropped for any of the following.

- an invalid cell, or a conflicting duplicate hour
- a partial year
- missing hours above 1% of operating hours
- fewer than 1,000 values
- mode share above 75% (the activity filter for mostly idle peakers)
- fewer than 16 distinct values
- a byte-identical payload

## Accepted output

- Unit-years parsed: 1,175.
- Unit-years dropped: 609.
  - mode share above 75% (`dominant_value`): 498
  - partial year (`incomplete_year`): 70
  - gross load not reported while operating (`gross_load_not_reported`): 41
- Primary samples: 566. Every sample is 8,760 values with no omitted hours.
- Primary values: 4,958,160
- Primary bytes: 9,916,320
- Facilities: 265, with 1 to 8 units each.
- Unit types: combined cycle 312, dry-bottom wall-fired 90, CT 70,
  tangentially fired 67, other boilers 27.
- Primary fuel: pipeline natural gas 394, coal 134, natural gas 30, other 8.
- Per-sample maximum: 18 to 1,432 MW (median 292).
- Distinct values per sample: 17 to 889 (median 190).
- Mode share: 0.02 to 0.748 (median 0.30). 0 MW is 33.0% of all values.
- Source data checks: 0 invalid cells, 0 duplicate rows, and 0 hours with
  load reported while not operating. The 167,857 missing hours all fall in
  dropped unit-years.
- Strict v2: STRONG.
  - best_bf 6.48, top op `zl.range_pack`, production gap +0.54%.
  - Nearest family `gamma_plan_physical_dose_grid_u16`: fdist 0.427,
    d_bf 2.3%.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` passed with no warnings.
- **verify.sh:** passed on my own run (57 s): samples=566, values=4,958,160,
  bytes=9,916,320, 566 distinct payloads.
- **build.sh:** reads only local downloads.
- **download.sh:** validates size, recomputed ETag, the exact header and
  every row's State/Date/Hour. No credentials appear anywhere in the recipe.
- **Independent re-derivation:** I wrote my own csv.reader parser for RI, MT
  and NM. It matched all 42 of their samples byte for byte.
  - Every row with blank load has Operating Time 0, and every non-blank row
    is a pure integer. So 0 MW is the source's own offline state, not a fill
    code.
  - Operating Time takes fractional values in about 3% of rows. Gross load is
    still integer there.
- **Byte inspection (struct, all 566 samples):** every sample has 8,760
  values and min 0. The series show real dispatch shapes: CC plateaus near
  240–290 MW with ramps, shutdown ramps (229 → 29 → 0 MW), and small CTs on
  20–26 MW plateaus.
  - The largest peaks are physically plausible: John E. Amos 3 at 1,432 MW,
    Mountaineer at 1,428 MW.
- **Near-duplicates:** of 501 same-facility unit pairs, none is ≥95% equal
  hour for hour and only 2 are ≥90%. The top pair (Las Vegas Generating
  Station CTs 4/5) is equal on only 77.8% of its non-zero hours. This is
  natural co-dispatch of identical machines, not duplication.
- **Rights:** I opened the EPA Data License page myself and quoted the
  public-domain clause. No CAMPD-specific overriding terms were found.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - `--type/--instrument/--archive` return 0, 0 and 0 members.
  - `novelty.py --url` crashes on a malformed URL in another recipe
    ("Invalid IPv6 URL", a tooling issue that needs a separate fix), so I
    grepped `datasets/` and `attempts/dataset_status.tsv` by hand for
    api.epa.gov, campd and easey, with no hits.
  - The downstream 16-bit power families are household consumption.
  - Labelled `new_source` rather than `new_modality`, because hourly grid MW
    exists at 32 bits (EIA-930 BA aggregates).
- **Volume:** the 0.44% extraction ratio is accepted.
  - The kept data are raw per-unit hourly measurements (566 natural samples,
    about 5 M values), not an aggregate.
  - No anonymous leaner source exists.
  - The state subset is a stated cap-driven bound, and the claimed 29 states
    are all realized.
