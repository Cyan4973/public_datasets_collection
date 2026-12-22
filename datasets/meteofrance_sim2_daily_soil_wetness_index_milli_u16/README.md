# Météo-France SIM2 daily Soil Wetness Index (milli-SWI, int16)

> **Dtype note.** The dataset id ends in `_u16` because it was assigned
> before the full files were read. The full 1959–2022 files contain small
> negative SWI values (down to −0.079), so the stored dtype is **signed
> int16**. The series id is `sim2_swi_milli_i16`, and the manifest and index
> declare `numeric_kind = "int"`. The width (16-bit) is unchanged.

Daily soil wetness index (SWI) of the ISBA land-surface model from the
Météo-France SIM2 (SAFRAN-ISBA-MODCOU) hydrometeorological reanalysis over
metropolitan France, published on data.gouv.fr as *Données changement
climatique - SIM quotidienne*. The recipe takes one complete calendar-year
file per sample and emits only its SWI column.

## Source

- Dataset page: https://www.data.gouv.fr/datasets/donnees-changement-climatique-sim-quotidienne
  (API: https://www.data.gouv.fr/api/1/datasets/6569b27598256cc583c917a7/)
- Files: `https://meteofrance.s3.sbg.io.cloud.ovh.net/data/REF_CC/SIM/QUOT_SIM2_<year>.csv.gz`
  (anonymous OVH S3; `discover.sh` lists the prefix)
- License: Licence Ouverte / Open Licence 2.0 (Etalab). The API returns
  `"license": "lov2"`, organization Météo-France. It allows reuse and
  redistribution with attribution.

## Scope

- 22 annual files: every 3rd year from 1959 to 2022 (1959, 1962, …, 2022),
  pinned in `sources.tsv` by size and S3 ETag. Total download is
  3,045,997,056 bytes (about 138 MB per file).
- Excluded:
  - 1958, which starts on 1 August.
  - 2023–2026, because the provider re-publishes the last four years every
    two weeks (they were re-uploaded on 2026-12-02), so pins would drift.
    2026 is also a partial year.
  - `QUOT_SIM2_latest`, a rolling 60-day file.
- Each file holds all 9,892 SAFRAN cells (8 km, Lambert II étendu) × 365/366
  days, so a sample has 3,610,580 or 3,620,472 values. Five of the selected
  years are leap years (1968, 1980, 1992, 2004, 2016).
- Realized output: 22 samples, 79,482,220 values, 158,964,440 bytes. Values
  range from −79 to 2128 milli-SWI, with 1,677–1,937 distinct values per
  year.

## Conversion

- The header is asserted to be exactly the 29 columns
  `LAMBX;LAMBY;DATE;PRENEI;PRELIQ;T;FF;Q;DLI;SSI;HU;EVAP;ETP;PE;SWI;SSWI_10J;DRAINC;RUNC;RESR_NEIGE;RESR_NEIGE6;HTEURNEIGE;HTEURNEIGE6;HTEURNEIGEX;SNOW_FRAC;ECOULEMENT;WG_RACINE;WGI_RACINE;TINF_H;TSUP_H`.
  SWI is column 15.
- SWI is written as text with at most 3 decimals and trailing zeros trimmed
  (`0.9`, `0.901`, `1.32`). It is parsed as an exact decimal:
  `int(ip)*1000 + int(fraction.ljust(3,'0'))`. No float rounding is involved.
  A leading `-` negates the value. The following tokens are fatal:
  - blank
  - `+`-signed or double-signed
  - exponent form
  - more than 3 decimals
  - outside the plausibility range −1000..5000 milli (int16-safe)
- Negative SWI is genuine ISBA output: the root-zone water content is below
  the wilting point (SWI = (w − w_wilt)/(w_fc − w_wilt) < 0). Every year
  has some, all small: 23 (1977) to 4,385 (2022) cell-days, at least
  0.0006% and at most 0.12% of a year's values, minimum −0.079 (2019).
  The values are kept as-is. Clamping them to 0 for uint16 would be lossy.
- Output is little-endian int16 in native file order: each cell's 365/366
  days form one contiguous block, and the blocks keep the file's cell order.
  The build asserts that cells are contiguous and their dates run
  consecutively from YYYY0101 to YYYY1231, with exactly 9,892 cells per year.
- Lattice/homogeneity check: in every year at least 80% of SWI tokens must
  carry 3 decimals. If a year used coarser precision, the build would fail.
  The full build gives the same split in all 22 years: about 90.0%
  3-decimal, 9.0% 2-decimal and 1.0% 1-decimal tokens, with none lacking
  decimals. That is exactly what trimming trailing zeros produces on a
  uniform 0.001 lattice, so precision is homogeneous across 1959–2022.
- No other SIM2 column is emitted.

## Verification

`verify.sh` (`scripts/verify_swi.py`) re-derives every sample independently
and compares the two value by value. It uses a different decoder:
- zlib streaming decompression
- a full 29-field split of each row
- `decimal.Decimal` parsing of SWI

It also re-checks:
- the size and ETag of every download (single-part MD5, or 8 MiB-part
  multipart MD5)
- every index field and sha256
- that every year has the same cell set
- that the per-year negative count matches the index and stays below 1%
- that no sample is degenerate (at least 500 distinct values and a span of at
  least 500)
- that no two samples are duplicates
- the repository floors
- the manifest totals

## Compressibility versus the nearest soil-moisture families

Full built samples (int16 milli-SWI, 7.2 MB each):

| year | zlib -9 | xz -6 | zero deltas |
|---|---|---|---|
| 1959 | 1.61x | 2.43x | 2.9% |
| 1992 | 1.60x | 2.36x | 2.2% |
| 2022 | 1.63x | 2.48x | 3.1% |

Earlier head probes (first 4 MB of gzip, about 108k values, about 297 cells)
as milli-SWI:

| year | min | max | distinct | zlib -9 | xz | zero deltas |
|---|---|---|---|---|---|---|
| 1959 | 48 | 1378 | 1248 | 1.66x | 2.39x | 2.6% |
| 1992 | 88 | 1325 | 1175 | 1.64x | 2.34x | 1.9% |
| 2025 | 65 | 1328 | 1215 | 1.60x | 2.28x | 1.7% |

- `fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16` (accepted):
  - Each sample is one whole-globe spatial raster (1920×960) per dekad, from
    satellite/energy-balance retrieval.
  - Values are permille 0..1000 with a −9999 nodata fill over ocean, so it
    compresses well through long constant runs.
  - SIM2 has no fill. It consists of daily per-cell temporal series (smooth
    recession/re-wetting runs of 365 values, with a jump at each cell
    boundary), and values above 1000 (wetter than field capacity) are common.
- `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16` (accepted):
  - In-situ 30-minute probe volumetric water content in 0.01 %. It is much
    more densely sampled, so its deltas are smaller and more often zero.
  - SIM2 is a daily model field with larger day-to-day steps and only 2–3%
    zero deltas.
- Other soil-moisture families are at different widths or are different
  processes: ESA CCI SM (f32 satellite) and DWD nFK (u8 model). The
  driver's Strict v2 gate decides redundancy on the bytes; the main risk is
  that this smooth 16-bit series lands near one of the families above.

## Notes and caveats

- Kept/downloaded ratio is about 5%: 1 of 29 columns, behind 138 MB of gzip
  per year. The upstream has no column-projected source.
- A sample concatenates the per-cell annual series in published file order.
  This is the file's native layout, not a local re-tiling, and one annual
  file is the provider's natural record.
