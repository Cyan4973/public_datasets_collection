# NZ EMI half-hourly grid exit point offtake energy (kWh), uint32

Whole-number **active energy (kWh) taken from the New Zealand transmission
grid** at every grid exit point (GXP), per 30-minute trading period, as
measured by reconciliation revenue meters. The source is the Electricity
Authority's EMI wholesale dataset `Metered_data/Grid_export`
(<https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Grid_export>),
served from the anonymous Azure container
`emidatasets.blob.core.windows.net/publicdata`.

"Grid export" is the grid's point of view: energy leaving the grid into a
distribution network or a direct-connect load (Tiwai Point smelter, Glenbrook
steel mill, ...), i.e. regional electricity demand at bulk-supply level.

One sample is one monthly CSV (`YYYYMM_Grid_export.csv`). The recipe takes the
fixed **Jan/Apr/Jul/Oct lattice from 2009-01 to 2026-10: 72 samples**.
Realized build: 25,457,158 uint32 values, 101,828,632 bytes, 338,870-370,896
values per sample (median 352,656), 530,178 kept rows.

## License and attribution

CC BY 4.0. The Electricity Authority copyright statement,
<https://www.ea.govt.nz/copyright-disclaimer-transparency/>, says:

> Copyright material on this website is protected by copyright owned by the
> Electricity Authority on behalf of the Crown. Unless indicated otherwise for
> specific items or collections of content (either below or within specific
> items or collections), this copyright material is licensed for re-use under
> the Creative Commons Attribution (CC-BY) 4.0 international licence.

The EMI site footer links to that statement. Its exclusions cover logos,
design, imagery, third-party works and MOSP agreements, not market data. There
is no dataset-specific licence page: the grant is the Authority's site-wide
statement, the same one relied on by the accepted `nz_emi_*` recipes.

Credit: *Electricity Authority (Te Mana Hiko), Electricity Market Information
(EMI), Metered_data/Grid_export, CC BY 4.0.*

## Source layout

Header `POC,Nwk_Code,Generation_Type,Trader,Unit_Measure,Flow_Direction,Status,Trading_Date,TP1..TP50`;
each row is one POC × network × generation type × trader × trading date.

| months | header case | Trading_Date | TP cells |
|---|---|---|---|
| ..201912 | upper case (`NWK_Code`, `UNIT_MEASURE`, ...) | `DD/MM/YYYY` | plain integers |
| 202001.. (re-published) | mixed case (`Nwk_Code`, ...) | `YYYY-MM-DD` | `NNN.0000` |

Headers are matched case-insensitively. `Unit_Measure` is `kWh` everywhere
except 31 rows of 200907 spelled `KWH`, also matched case-insensitively.
`Flow_Direction` is `X` on every row.

`Generation_Type` (GN, GG, GD and, until about 2018, EN) labels the kind of
embedded generation behind the GXP; rows of different generation types or
traders at the same POC are separately metered/reconciled quantities, not
duplicates, and all are kept in stored order.

## Scope choices

### Month lattice

The full archive is 362 monthly files (199610..202611, 794 MB). Taking every
third month on the fixed calendar lattice Jan/Apr/Jul/Oct (the same idea as the
accepted FinalEnergyPrices recipe) bounds the output near 100 MB and samples
all four seasons each year. 202610 is the last lattice month published at
listing time (2026-12-23).

### Why the recipe starts at 200901

uint32 cannot hold negative values. Full scans found negative (net-injection)
kWh cells at one POC, GLN0332/NZST/GN/TPNZ (the Glenbrook steel mill with
on-site cogeneration), in every probed month from 199710 to 200810: 199710,
199801, 199904, 200004, 200610, 200710, 200804, 200807, 200810 (887-1,491
negative cells per month, down to -26,769 kWh). 199610, 199704 and 199707 were
non-negative but would leave an 11-year hole in the lattice. From 200901 the
same POC is published non-negative (and split into an EN row for the embedded
network), and every probed later month (200901, 200907, 201001, 201007,
201101, 201201, 201301, 201501, 201910, 202001, 202604, 202610) is fully
non-negative. The recipe therefore takes the single contiguous non-negative
era. Download, build and verify all fail on any negative cell rather than
dropping it. The realized download validated all 72 lattice months
non-negative (global minimum 0).

## Conversion and row policy

- **Status.** Only `F` (final) rows are kept. `I` and `W` rows are dropped and
  counted. In the kept era they are double publications: e.g. 200901 and
  200907 each carry 31 `W` rows for OTA1102/CTCT/GD that duplicate an `F` row
  for the same key with different numbers (550 vs 270 kWh). Earlier files
  (outside the recipe) also have F/I twins and I-only rows. Any other status
  is fatal, and a repeated F key (POC, network, generation type, trader, date)
  is fatal. The index records, per month, the dropped non-final rows and how
  many of them have an F twin.
- **Values.** TP cells must be whole, non-negative numbers (plain integers
  before 2020, `.0000` after). A non-zero fraction, a sign, or anything
  non-numeric is fatal. Each value is written as little-endian uint32.
- **Order.** Published file order (rows grouped by POC, then network,
  generation type, trader, date), then TP1..TPn.
- **DST.** The number of trading periods is 46 on DST-start days (last Sunday
  of September), 50 on DST-end days (first Sunday of April), 48 otherwise.
  TP1..TPn must be non-blank and TPn+1..TP50 blank; anything else is fatal.
  Only those structural trailing blanks are skipped. `build` uses the
  statutory rule; `verify` derives the count independently from the
  `zoneinfo` `Pacific/Auckland` day length. DST-start days fall in
  September, which is not on the lattice, so the realized output has no
  46-period rows: 525,871 rows of 48 periods and 4,307 of 50 (April DST-end
  days).
- **Realized row policy.** Of 530,301 source rows, 530,178 are kept (F). The
  123 dropped rows are all status `W`, and every one has an F twin. Unit
  spelling: 530,147 `kWh` and 31 `KWH`. Generation types among the kept rows:
  GN 368,407, GG 100,099, GD 61,211, EN 461.
- POC, network, generation type, trader, status and date are used only for
  validation and ordering; they are not emitted.

## Width honesty

Most values need 8 to 13 bits (median about 2.4k-3.4k kWh per half hour,
17-26 % zeros at idle or backed-up GXPs). The largest bulk-supply points
(Tiwai Point, Auckland/Otahuhu, Penrose, Glenbrook) carry 200k-317k kWh per
half hour. Over the realized 72 samples: global max 317,313 kWh (201201),
per-sample max 209,515-317,313, 262,434 values (1.03 %) above 65535, per-sample
share above 65535 0.66-1.36 % (median 1.08 %), zero share 16.7-26.9 %, and no
month fits in uint16. Pre-build probe scans of selected months:

| month | values | max | share > 65535 | zero share |
|---|---|---|---|---|
| 200901 | 354,144 | 209,515 | 0.70 % | 16.7 % |
| 200907 | 360,096 | 254,385 | 1.07 % | 19.3 % |
| 201001 | 362,640 | 295,406 | 0.66 % | 17.4 % |
| 201201 | 358,608 | 317,313 | 0.69 % | 18.7 % |
| 201501 | 366,048 | 291,767 | 0.86 % | 20.8 % |
| 201910 | 352,656 | 302,103 | 1.13 % | 23.6 % |
| 202001 | 353,760 | 300,859 | 1.36 % | 23.0 % |
| 202604 | 348,964 | 292,630 | 1.05 % | 25.7 % |
| 202610 | 364,560 | 293,550 | 1.00 % | 24.3 % |

So the uint32 width rests on a thin (~0.7-1.4 %) but consistent tail at the
biggest GXPs; no probed month fits in uint16, and the large GXPs are not
dropped to shrink the range. uint32 is the natural unsigned container (the
range would fit 19 bits). `build_stats.json` and verify report the per-sample
min/median/max share above 65535 and list any month that stays inside uint16.

## Pinning and integrity

`sources.tsv` comes from the container listing taken on 2026-12-23 (see
`discover.sh`). It pins each file's Content-Length, ETag and Last-Modified,
plus the base64 Content-MD5 for the 42 files whose listing carries one
(200901..201807). The 30 files from 201810 have no listing MD5. Total: 72
files, 183,429,434 bytes.

`download.sh` checks the size and the response ETag, verifies the MD5 when
pinned, fully validates each file with the build parser, and records each
file's SHA-256 and row/value counts in `download_plan.tsv`. Transfers use
`curl -C -` with `--speed-limit 1024 --speed-time 120` and no `--max-time`.
Recent months may be revised upstream (wash-ups); an ETag mismatch is fatal
and means `discover.sh` must be re-run and the pins refreshed.

## Relation to other recipes

- `nz_emi_metered_reactive_power_net_kvarh_i32` uses the sibling folder
  `Metered_data/Reactive_power`: same CSV layout, but a different file set and
  quantity (signed net reactive energy, kVArh, different POC set). No file is
  shared.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-23): verdict OK,
  not redundant. Nearest features were `tcia_eclipse_rtdose_u32` (fdist 0.37),
  `nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32` (0.41, d_bf 0.10) and the
  TR eclipse dose grid (0.48). The clone threshold is fdist < 0.15. Best
  depth-3 ratio 3.78 (top op `tokenize_numeric_sorted`), production gap
  +1.25 %, mode share 0.24.
- `nz_emi_final_energy_nodal_price_cents_i32` and
  `nz_emi_energy_offer_tranche_megawatts_kw_u32` are prices and offers, not
  metered energy.

## Files

- `download.sh`, `build.sh`, `verify.sh`: acceptance path; logs under
  `$DATA_DIR/logs/nz_emi_grid_export_offtake_kwh_u32/`.
- `discover.sh`: how `sources.tsv` was derived (not run by the pipeline).
- `scripts/emi_grid_export.py`: discover / validate / build / selftest.
- `scripts/verify_emi.py`: independent re-derivation (no csv module,
  zoneinfo DST, struct packing).
