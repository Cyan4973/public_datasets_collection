# NESO GB system frequency 1 s, integer-mHz uint16: development report

## Outcome

Accepted `neso_gb_system_frequency_1s_mhz_u16`. The quantity is the electrical frequency of the Great Britain synchronous power system, as published by NESO (formerly National Grid ESO) at one reading per second on its native 0.001 Hz lattice. It is stored as exact integer millihertz, one little-endian uint16 sample per monthly publication file.

This is the first grid-frequency family at 16 bits. Grid frequency already exists at 32 bits in `fingrid_nordic_grid_frequency_10hz_f32` and the downstream OOD `nordic_grid_frequency_10hz_f32`, so the novelty is new content in a known modality. The two families differ in:
- operator and synchronous area: NESO/GB vs Fingrid/Nordic
- cadence: 1 Hz vs 10 Hz
- resolution: 1 mHz vs 10 µHz
- width: uint16 vs float32

Strict v2 measured the family STRONG.

## Source and rights

- Source: NESO Data Portal, CKAN package `system-frequency-data` (id `cb1cc925-ecd8-4406-b021-3a3f368196e1`), 155 monthly resources from 2014-01 to 2026-11.
- Pinned objects: 23 monthly resources (21 CSVs and 2 single-member deflate ZIPs), 1,695,883,829 bytes in total. Each has its resource id, URL, size and Cloudflare R2 ETag (= MD5, checked on download) pinned in `sources.tsv`. For the two ZIPs, the member name, size and CRC32 are also pinned.
- License: NESO Open Data Licence v1.0 (based on OGL v3.0). It grants a worldwide, royalty-free, perpetual, non-exclusive licence to copy, publish, distribute, adapt and exploit commercially. Attribution: "Supported by National Energy SO Open Data".
- The licence applies to datasets explicitly associated with it. `package_show` for this package reports `license_id = "ESO"` and `license_title = "NESO Open Data Licence"`, and `download.sh` re-checks both on every run.
- Access is anonymous HTTPS (302 to presigned R2). There is no personal data.

## Shape and conversion

Natural record: one NESO monthly historic-frequency file (`f-YYYY-M.csv` for 2014-2019, `fnew-YYYY-M.csv` for 2020 onward, or the same CSV inside a ZIP). A sample is that month's `f` column in file order: 31 days × 86,400 s = 2,678,400 values.

Conversion:
- Each decimal token (0-3 fractional digits) becomes integer mHz as integer part × 1000 plus the fraction right-padded to 3 digits.
- No float is involved, and the conversion is lossless and invertible (Hz = mHz / 1000).
- Timestamps come in three era formats. They are used only for monotonicity and gap statistics and are not emitted.

Scope:
- January and July of 2014-2026: a winter and a summer month per year, with no DST transition.
- 2018-01, 2018-07 and 2019-01 sit on NESO's coarser 2.5 mHz publication lattice (last digits 0/2/5/7 only). They are excluded before download, with probe evidence in `excluded_months.tsv`.
- The same lattice rule (daily fine-digit share ≥ 0.40) and a coverage rule (≥ 90%) are enforced on the data, identically in build and verify.

Missing-value policy: gaps are kept as gaps, and null or out-of-range tokens are dropped and counted. The realized build has none of either.

## Accepted output

- Primary samples: 23 (2014-01, 2014-07, 2015-01, 2015-07, 2016-01, 2016-07, 2017-01, 2017-07, 2019-07, 2020-01, 2020-07, 2021-01, 2021-07, 2022-01, 2022-07, 2023-01, 2023-07, 2024-01, 2024-07, 2025-01, 2025-07, 2026-01, 2026-07)
- Primary values: 61,603,200
- Primary bytes: 123,206,400
- Sample size: 2,678,400 values (5,356,800 bytes) each, so the median is 2,678,400
- Value range: 49,569-50,352 mHz; per-month distinct values 434-691
- Coverage: 1.0 in every month; 0 gaps, 0 duplicate timestamps, 0 dropped rows
- Months excluded at build time: none
- Aggregate SHA-256 of the sample SHA-256s: `e648278f02c44c1d1efad3f490ec6fa6310e1ed7410b47e452676160588e660e`
- Strict v2: STRONG
  - nearest: `contact_engineering_nanoscope_afm_height_codes_i16`, fdist 0.5047, d_bf 0.243, c_top3 0.256
  - best_bf 4.93 (top op `zl.delta_int`), gap -1.0%
  - no redundant series, sibling clones, fill warnings or interleave warnings

Known features kept as published:
- Five months contain flat runs over 60 s, probably publisher value-hold fills: 2020-07 (73 s and 1,202 s), 2021-07 (476 s), 2022-01 (1,618 s), 2022-07 (1,556 s) and 2026-07 (364 s and 97 s). That is 5,386 s, or 0.009% of all values.
- Rare one-sample telemetry spikes appear in 2014-07 and 2016-01, and genuine step events (generation trips) in recent months.
- 2025-01 (25 of 31 days) and 2026-01 (days 1-11) show a 1 s zig-zag jitter: negative lag-1 delta autocorrelation and up to 70% of steps at |Δ| ≥ 5 mHz. It is on the same lattice, unit and publisher series, so it is natural variability within one family.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- Ran `verify.sh` myself: exit 0, `verify ok samples=23 values=61603200 bytes=123206400`. build.sh and verify.sh read only local files. The download log shows 23 MD5 = ETag validations and package_show licence fields ok.
- Bytes:
  - Full-sample `struct` statistics on all 23 months (above) and a 1-hour-window MD5 cross-check: 0 duplicate windows.
  - Independent spot check of 2,002 random rows per month in 2014-07, 2019-07, 2020-07 (ZIP) and 2025-01 against `Decimal(f)*1000` from the raw CSV: 0 mismatches.
  - The fine-digit share is about 0.60 in every month, which confirms the 1 mHz lattice.
- Exclusion: a ~100 KB range probe of excluded `f-2018-7.csv` found last digits {0,2,5,7} only (101 distinct values in 2,972 rows), which confirms the 2.5 mHz regime.
- Rights: fetched the NESO Open Data Licence page and confirmed the grant and attribution terms. Confirmed the package-level licence fields in the local `package_show.json`. No credentials in any script.
- Novelty: `novelty.py --url` (package_show, portal page), `--terms neso "system frequency" grid_frequency`, `--type grid_frequency --instrument neso_gb_system_frequency_meter --archive api.neso.energy`, `--vocabulary` and `--list-width 16`. The only grid-frequency families are the 32-bit Fingrid ones (local and downstream); NESO had no prior match.
