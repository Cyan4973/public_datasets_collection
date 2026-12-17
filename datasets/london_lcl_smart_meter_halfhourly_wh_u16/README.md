# london_lcl_smart_meter_halfhourly_wh_u16

Half-hourly whole-house electricity consumption from the UK Power Networks
**Low Carbon London (LCL)** smart-meter trial, Nov 2011 to Feb 2014, published
on the London Datastore under **CC BY 4.0**. Each standard-tariff household
becomes one `uint16` little-endian sample of integer watt-hours per half hour,
in DateTime order.

## Source

- Dataset page: <https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households>
- Resource (the only data file fetched):
  `https://data.london.gov.uk/download/vqm0d/04feba67-f1a3-4563-98d0-f3071e3d56d1/Partitioned%20LCL%20Data.zip`.
  Size 795,722,689 B, ETag `"f3e020799f8feae94a2d9036dfae3331-152"`,
  Last-Modified 2025-10-21T18:46:36Z.
- It holds 168 DEFLATE CSV members `Small LCL Data/LCL-June2015v2_<0..167>.csv`,
  about 1M rows each and 8.54 GB of text in total. `members.tsv` pins every
  member's CRC32, sizes and offset. `discover.sh` produced it from a 64 KiB
  tail range.
- Not fetched: `LCL-FullData.zip`, which holds the same rows as one CSV, and
  `Tariffs.xlsx`, the dToU price schedule.
- No upstream checksum is published. `download.sh` validates the archive
  against `members.tsv`: it inflates all 168 members and checks CRC32, size
  and CSV header. It also enforces the SHA-256 observed on the first
  download (2026-12-16):
  `149a6a9c43c622fd0a14b7d11be055665317d3018d9fb7e1043bd51420bfaea5`
  (`PINNED_SHA256` in `download.sh`, `sha256` in `manifest.toml`).

## Licence

The dataset page's schema.org JSON-LD declares
`"license":"https://creativecommons.org/licenses/by/4.0/"` with creator
`UK Power Networks`, and the page's Licence panel reads "Creative Commons
Attribution". `download.sh` re-checks this on every run. Households are
pseudonymised (`MAC000002` etc.), and the CSVs contain no personal attributes.

## Format and conversion

Example row: `MAC000002,Std,2012-10-12 00:30:00.0000000, 0.36 \r\n`.

- The value field is stripped of blanks and parsed as text, never as a
  float. It must be `digits[.1-7 digits]`, and one of two cases must hold:
  - Fraction digits 4-7 are zero. The value is then an exact multiple of
    0.001 kWh, and `Wh = int * 1000 + first 3 fraction digits`.
  - The value has exactly 7 decimals and **equals the float32 rendering of a
    0.001 kWh lattice point**, i.e. `text == '%.7f' % float32(k/1000)` with
    `k = round(value * 1000)`; then `Wh = k`.
- **Float32-rendered values.** The full archive has 1,015,466 such rows,
  about 0.6 % (858,420 of them in Std households). Examples:
  `1.0089999` = float32(1.009) and `10.2550001` = float32(10.255).
  - All of them are at least 1 kWh. They are scattered across 4,890
    households, mixed with ordinary 3-decimal readings.
  - The upstream export evidently passed some readings through float32.
  - Recovering `k` is exact, because float32 spacing below 65.536 is under
    4e-6, far below 0.001.
  - Every 7-decimal off-lattice text in the archive matches this rule. No
    other off-lattice value exists, so 0 rows are rejected.
  - The rule was established by a full-archive scan in the build phase. The
    first build, which rejected these rows, failed at 1,015,466 rejects (0.6 %
    > 0.1 %).
- Values above 65535 Wh are fatal. The realized maximum is 10,761 Wh.
- `Null` values are skipped and counted. Other unparsable or off-lattice values
  are skipped and counted as rejected; more than 0.1 % of rows is fatal.
  Realized: 0 rejected.
- **Off-grid DateTimes.** 5,560 of the 5,566 households (4,438 of 4,443 Std)
  have exactly one row whose DateTime is not on the :00/:30 grid, e.g.
  `2012-12-19 12:37:27.0000000`.
  - These rows always carry `Null`.
    They look like a per-meter marker or read-event row.
  - They are skipped and counted as `off_grid_null_rows`.
  - An off-grid row with a non-`Null` value would be fatal, and none exists.
  - These are the only `Null` values in the archive. The DateTime must still
    be well formed.
- Rows are sorted by LCLid, and a household's run can continue into the next
  member. Members are processed in numeric order (`_0`, `_1`, ...). An LCLid
  that reappears after its run ended is fatal, so contiguity is checked rather
  than assumed.
- Within a household, kept rows are stable-sorted by DateTime. Fixed-width ISO
  text sorts chronologically. **Duplicate DateTimes:** the first row in source
  order (member order, then line order) is kept and later ones are dropped.
  The counts, and how many duplicates carried a different value, go to
  `filtered/<id>/ingest_stats.json`.
- Gaps in the half-hourly grid are not filled. No timestamp auxiliary series is
  emitted. Each index row records the household's `first_datetime`,
  `last_datetime`, `source_members`, row, null, reject and duplicate counts,
  `min`/`max`, `mode_share` and `sha256`.

## Regime selection

- **Kept: households whose rows are all `stdorToU = Std`** (4,443 of 5,566 households;
  4,431 emitted).
- The `ToU` group is excluded. In 2013 those households were moved to a
  dynamic time-of-use tariff with price signals, which deliberately changed
  their load shape, so including them would mix two behavioural regimes. Their
  rows are still parsed and counted in the statistics.
- Households are also excluded and counted when they have mixed labels, are
  constant, or have one value filling at least 80 % of readings (vacant homes
  or stuck meters). This keeps each sample a genuine consumption profile and
  satisfies the fill check.

## Output

- `samples/<id>/lcl_std_household_halfhourly_wh_u16/<LCLid>.bin`: uint16 LE,
  one file per household. This is the natural record and is not sharded.
- `index/<id>/samples.jsonl`: one row per sample, in LCLid order.
- `filtered/<id>/ingest_stats.json`: row tallies (nulls, rejects by kind,
  decimals histogram, duplicates, out-of-order rows) and household tallies by
  tariff and exclusion reason.
- **Realized scope:** 4,431 samples, 133,829,648 values, 267,659,296 bytes.
  Per household: median 31,112 readings, min 359, max 39,724.

## Realized ingest tallies (build of 2026-12-16)

- Rows: 167,932,474 in total; 134,148,703 in Std households.
- Off-grid `Null` marker rows: 5,560 (4,438 of them Std). There are no other
  `Null` values, and 0 rows were rejected.
- Decimals histogram over value rows: 0: 2,014,584; 1: 1,286,242;
  2: 15,152,363; 3: 148,458,259; 7: 1,015,466 (all float32-rendered).
- Std duplicate DateTimes: 92,215 rows dropped. None carried a different
  value, so the first-in-source-order rule loses nothing. Out-of-order rows
  within a household: 0.
- Households: 4,443 Std and 1,123 ToU, with none mixed. Std households
  excluded: 5 with no non-Null readings, 1 constant, and 6 with
  one value filling at least 80 % (191,237 values). 4,431 were emitted.
- Mode share per sample: median 0.014, p99 0.29, max 0.78. These are under
  the 80 % limit by construction. On a 1/40 subsample of the pooled values,
  the most common value (0 Wh) has a 1.0 % share.

## Verification

`verify.sh` does not import the build code. It:

- inflates members by their pinned offsets with raw zlib and parses them with
  the `csv` module;
- validates values with `decimal.Decimal`. For the float32 case it takes the
  exact Decimal expansion of float32(k/1000), quantized to 7 places, which is
  a different path from build's `'%.7f'`;
- applies the off-grid `Null` policy independently and checks its tally;
- regroups, dedups and filters independently, then byte-compares every sample;
- checks every index field, the ingest tallies, the manifest counts and sizes,
  the floors and the 1 GB cap.

## Novelty

- No Low Carbon London or smart-meter data exists in the local recipes,
  registry or downstream corpus (`novelty.py` terms: "low carbon london",
  "smartmeter", "smart meter", "data.london.gov.uk", "LCLid").
- Nearest families, all `energy_load_series`:
  - `household_power_uci`: one house, minute kW;
  - `ceda_ukdale_iam_appliance_power_u16`: 6-s appliance watts;
  - `electricity_load_diagrams_uci`: 15-min kW of 370 clients;
  - downstream `power_global_active`.
- This recipe differs from all of them: half-hourly billing-interval energy
  across thousands of homes.
