# NCEI Ionospheric Digital Database hourly ionosonde frequency characteristics (uint8): development

## Outcome

Accepted `ncei_idd_ionosonde_hourly_critical_frequency_u8`. It holds the hourly ionospheric characteristics that observers read by hand from analog vertical-incidence ionograms at worldwide ionosonde stations, 1957-1990. NOAA NCEI (formerly NGDC / World Data Center A) archives them as IIWG station-year ASCII files.

The recipe emits the five characteristics whose native unit is 0.1 MHz, each as its own series:
- foF2 (core)
- foEs
- fbEs
- fmin
- fxI

No ground-ionosonde scaled-characteristic family exists in the local corpus, the registry or the downstream mirror.

## Source and rights

- Source: `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/Ionospheric%20Digital%20Database/data/<YEAR>/`. The old `www.ngdc.noaa.gov/stp/...` path redirects there.
- Listing: 2,811 `.iwg` files, 1,345,509,275 bytes, dated 1993-12.
- Used: 2,796 files, 1,341,252,799 bytes, each pinned in `sources.tsv` by size, Last-Modified, station code, first data month and SHA-256.
- Excluded:
  - 11 files with Automatic scaling, a different generation process.
  - 4 misfiled copies (`54k60`, `54k61`, `24r79`, `01285`), each with the same first month and size as its twin.
- `1989/35289.iwg` (Irkutsk) is truncated as served. Its final month, 1989-06, is dropped under an explicit pin.
- Rights: the NCEI ISO 19115-2 records `gov.noaa.ngdc.stp.ionosonde:G01257` (Ionospheric Digital Database) and `G00004` (Worldwide Hourly Values of Ionospheric Characteristics) both state "Use Constraints: None" and "Access Constraints: No Constraints". This is a U.S. Government distribution, the same basis as the accepted `noaa_rstn_sagamore_hill_srs_spectra_u8`. `download.sh` re-checks both phrases on every run.

## Shape and conversion

- **Natural record:** one characteristic over one station-year, keeping only the hours that carry a numeric value, in time order. Each primary sample has an aligned auxiliary uint16 hour-of-year series.
- **Selection:** per month, by URSI code (00/30/32/42/51) plus parameter name plus unit `0.1 MHz`, never by column position. M3000F2, foE, foF1, the heights and 'Types Es' are never emitted.
- **Cell rule:** the value is the I3 field of each `DDDqd` cell, written verbatim as uint8. A cell is read only when the I3 field is right-justified digits and the qualifier column is not a digit. Qualifier and descriptive letters are discarded.
- **Block rules**, per (characteristic, month):
  - ≥5% misaligned or malformed cells: dropped whole. This removes 308 blocks, 303 of them Miedzeszyn 1976-85, where every cell is shifted one column.
  - ≥5% of values above 255: dropped whole. This removes 162 blocks, 157 of them fxI columns at Kerguelen, Ouagadougou and Terre Adelie that hold spread-F type codes.
  - The remaining 547 isolated values above 255 are dropped one by one and listed, never wrapped or clipped.
- **Sample rules:**
  - Samples under 1,000 values are dropped (367).
  - Samples with fewer than 5 distinct values or a mode share above 90% are dropped (22, all fmin pinned at a sounder's lower limit).
- **Coverage:** all 30,953 months are regular hourly (M equals the calendar days, 24 values per day, labels HH0000). No duplicate months occurred.

## Accepted output

| series | samples | stations | values = bytes | max mode share |
|---|---|---|---|---|
| `fof2_0p1mhz_u8` | 2,720 | 147 | 18,013,434 | 0.206 |
| `foes_0p1mhz_u8` | 1,875 | 124 | 11,514,103 | 0.667 |
| `fbes_0p1mhz_u8` | 1,300 | 111 | 7,593,297 | 0.728 |
| `fmin_0p1mhz_u8` | 1,917 | 125 | 13,882,074 | 0.895 |
| `fxi_0p1mhz_u8` | 954 | 81 | 5,988,718 | 0.207 |
| **primary** | **8,766** | 160 prefixes | **56,991,626** | |

- Median sample: 7,252.5 values. Minimum 1,001, maximum 8,780.
- Auxiliary hour-of-year uint16: 113,983,252 bytes, not counted toward the floors.
- zlsim breadth gate verdict: OK.
  - foF2 is individually redundant against downstream `midi_note_velocity_u8` (distance 0.049, loss 0.3%).
  - foEs (0.0505), fbEs (0.056), fmin (0.046 but loss 7.5%) and fxI (0.057) are not redundant.
  - The recipe needs only one non-redundant primary series.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: VERIFY OK in 80 s. The independent reader matches every sample byte for byte and reproduces all drop counts. Index fields and manifest totals agree.
- **Hashes and locality:** `sources.tsv` has 2,796 use=yes rows, all with 64-hex SHA-256. `build.sh` reads only `.data/downloads/<id>`. No credentials appear in any script.
- **Raw cells:** in Kiruna `16775.iwg`, cells `031UF`, `029  `, `033  `, `026 F`, `039 Z` become (3,31), (4,29), (5,33), (8,26), (9,39) in the emitted sample and its hour index.
- **Distributions:** foF2 1-99% is 1.8-14.4 MHz, median 5.8 MHz. Median per-sample entropy is foF2 6.2, fxI 6.0, foEs 5.3, fbEs 5.0, fmin 3.3 bits. fmin modes are E-qualified equipment-limit values: censored measurements, not fill.
- **fxI codes:** my own scan of the source found about 20 k `200F`/`200L`/`200C` spread-F code cells in total. The emitted fxI has only 29 cells with such letters and 451 values ≥200, and my recount of emitted fxI values (5,988,718) matches the build exactly.
- **Resolution:** about 13% of values are multiples of 10 and about 24% multiples of 5, with no coarse-lattice stations except 3 Huancayo foEs samples.
- **Duplicates:** no exact duplicates. One source-side duplicate exists: Auckland 1973 and Christchurch 1973 foF2 agree on 99.9% of 7,057 common hours (0.04% of foF2). It is left as published. The 70-80% fmin agreements between stations come from shared equipment-limit values.
- **Novelty:** `novelty.py` finds no ionosonde, IIWG or foF2 hits locally, in the registry or downstream. `--type`, `--instrument` and `--archive` return 0.
- **Rights:** I opened both downloaded ISO records and confirmed "Use Constraints: None" and "Access Constraints: No Constraints".
- **Known text slip:** the manifest `description` says "163 station prefixes". The used files realize 160, as README and `deterministic_notes` correctly state.
