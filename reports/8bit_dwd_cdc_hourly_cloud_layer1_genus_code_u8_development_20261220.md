# DWD CDC hourly lowest-layer cloud genus uint8 development

## Outcome

Accepted `dwd_cdc_hourly_cloud_layer1_genus_code_u8`. It is built from the quality-controlled `historical/` annual version of DWD CDC's hourly `cloud_type` product (zips dated 2026-06-10, data to 2025-12-31).

Each sample is one German station's hourly WMO cloud genus code for the first (lowest) reported cloud layer (`V_S1_CS`: 0 Ci, 1 Cc, 2 Cs, 3 Ac, 4 As, 5 Ns, 6 Sc, 7 St, 8 Cu, 9 Cb). The codes come from human synoptic observers and are kept in native time order.

This is a new quantity on a known portal. The accepted DWD siblings read other product directories: `hourly/cloudiness` (V_N oktas), `hourly/weather_phenomena` (WW) and `hourly/sun`. The only other cloud-type family, `nrel_nsrdb_goes_v322_cloud_type_codes_i8`, holds satellite PATMOS-x retrieval classes, which come from a different generation process.

## Source and rights

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/cloud_type/historical/>
- Listing of 2026-12-20: 595 `stundenwerte_CS_*_hist.zip`, 1,236,588,474 B in total.
- Planned and downloaded: 247 zips, 1,206,976,459 B, pinned by name and exact size in `scripts/pinned_files.tsv`. The pre-filter keeps zips whose name span overlaps 1991..2025 by at least 2 years and that are at least 300 kB.
- Validation: `download.sh` checks every zip's CRCs, members, the 22-column header, the station id and the V_S1_CS alphabet, and writes a sha256 inventory.
- License: CC BY 4.0. It is stated in `Terms_of_use.txt` (sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`, "Status: May 2024") and in the COPYRIGHT section of the product description PDF v24.03 (sha256 `89ea0e8ad101e31bcc9a816be20881cae27de182fb862397fbcfd850c5aec64e`). Attribute Deutscher Wetterdienst.

## Shape and conversion

- **Natural record:** one station's `produkt_cs_stunde_*.txt` (latin-1, `;`-separated).
- **Selection rule, applied to every station.** A station-year qualifies when:
  - the year is 1991 or later (the SYNOP FM 12 genus era);
  - it has at least 8,000 rows (hourly cadence);
  - at least 75% of rows have `V_S1_CS != -999`;
  - at least 98% of rows have `V_N_I = 'P'` (human observer).

  The station's longest run of consecutive qualifying years (at least 2) becomes the sample. Inside the run, rows with `V_N = -999` (incomplete observation) are dropped and counted. Missing hours are not inserted.
- **Codes:** 0..9 are stored unchanged. `-1` (genus not determinable, nearly always with the sky obscured) becomes 254. `-999` (no layer genus reported, mostly clear sky with V_N = 0) becomes 255.
- **Scope:** layers 2-4, heights and layer amounts are never emitted. `V_S1_CSA` is only cross-checked against `V_S1_CS`, with 0 mismatches.

## Accepted output

- Stations scanned: 247. Kept: 123. Excluded: 124 (121 with no qualifying year, 3 with a single one).
- Station-years kept: 2,053, from 1991 to 2025. Coverage is 36 stations in 1991, a peak of 105 in 1999, 25 in 2019 and 3 in 2025.
- Primary values: 17,892,754 (17,892,754 bytes, uint8).
- Values per sample: min 16,493, median 148,661, max 285,192. Run lengths are 2-33 years (median 17).
- Row accounting, out of 68,042,796 product rows:
  - 16,320,471 before 1991;
  - 32,810,431 in non-qualifying years;
  - 991,832 in qualifying years outside the longest run;
  - 1,257 with V_N = -999, dropped inside runs;
  - 26,051 values in stations with too short a run.
- Histogram:

  | code | values |
  |---|---|
  | 0 Ci | 1,539,930 |
  | 1 Cc | 5,307 |
  | 2 Cs | 133,808 |
  | 3 Ac | 1,635,788 |
  | 4 As | 172,594 |
  | 5 Ns | 25,300 |
  | 6 Sc | 4,477,505 |
  | 7 St | 2,779,558 |
  | 8 Cu | 4,956,809 |
  | 9 Cb | 181,451 |
  | 254 | 225,423 |
  | 255 | 1,759,281 |

  The top share overall is 27.7% (Cu). The highest share of any single code at one station is 42.0%.
- Strict v2: STRONG.
  - Own compression: best_bf 5.04 (top op `zl.delta_int`), production gap -5.64%.
  - Nearest family: `dwd_cdc_grids_germany_daily_frost_depth_cm_u8`, fdist 0.498, d_bf 1.46.
  - No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Verify:** `verify.sh` re-run by the judge (2026-12-20 15:00:57-15:05:28) returned `verify ok: samples=123 values=17892754 median_values=148661`, `excluded={'short_run': 124}`. The independent csv-module derivation matches every sample byte for byte, along with the drop counts and the manifest totals.
- **Local files only:** `build.sh` and `verify.sh` read only local files and contain no network calls or credentials. The pin's name/size columns match `plan.tsv`.
- **Bytes, all 123 samples:** decoded with `struct`.
  - The alphabet is {0..9, 254, 255}, with no duplicate sha256 values or 4 kB heads.
  - Values per run-year are 8,024-8,772, so the cadence is hourly.
  - Per-sample xz ratio is 0.163-0.243 and runs/length is 0.196-0.316.
- **Source rows against sample bytes:** I parsed raw rows for Aachen 1991-01-01 and Potsdam 1992-01-03 and they match the sample bytes exactly.
  - In Potsdam's run, 255 is V_N = 0 in 19,160 cases, obscured in 1,092 and cloudy without a genus in about 1,850. 254 is obscured in 1,444 cases. This is the documented mix.
  - Potsdam's run has 245,210 one-hour steps against 91 longer gaps.
- **Excluded stations:** I profiled the 4 largest excluded zips.
  - Göttingen and Freudenstadt: fewer than 8,000 rows a year, or instrument cover.
  - Kahler Asten and Zugspitze: genus reported in only about 60% of hours.

  All four are excluded correctly by the documented rule. Excluded-station zips are 478,904,236 B of the download; kept-station zips are 728,072,223 B.
- **License:** confirmed in the downloaded terms file and the description PDF; both hashes match the pins.
- **Novelty:**
  - `novelty.py --terms` hits only the satellite NSRDB cloud-type family.
  - `--type/--instrument/--archive` returned 0/0/0.
  - `--url` crashes with "Invalid IPv6 URL" on some other recipe's URL (a tool bug), so I grepped `datasets/`, `staging/`, `attempts/` and `pipeline/` for `hourly/cloud_type`, `stundenwerte_CS` and `V_S1_CS`. No match outside this candidate.
  - Downstream `transformer/source_data/u8` has no cloud or SYNOP family.
- **Download ratio:** about 1.21 GB downloaded for 17.9 MB kept. This is tolerable because the kept material is individual hourly observations rather than an aggregate, and qualification can only be decided from the data.
