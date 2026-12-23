# USGS HVO AGI 722 analog borehole tiltmeter Xtilt voltage float64 development

## Outcome

Accepted `usgs_hvo_agi722_analog_tiltmeter_xtilt_volt_f64`. It holds the raw X-axis output voltage, `Xtilt(volt)`, of the Hawaiian Volcano Observatory's Applied Geomechanics 722 analog electrolytic borehole tiltmeters on Kīlauea. Coastal Environmental Systems Zeno-3200 dataloggers record it once per minute, and the USGS ScienceBase data releases publish it on an exact 1e-6 V decimal lattice.

The local corpus and downstream have no tiltmeter or ground-tilt family at any width. The nearest related types are geodetic deformation sensors at 32 bit: borehole strain, GNSS daily displacement and superconducting gravity. This is therefore a new quantity in a known broad modality (`new_quantity`), not a new modality.

## Source and rights

- Yearly and half-year releases, parent folder `678173b2d34ee8e22c8b64aa`, which has 9 child items (confirmed by an API listing). Six of them hold AGI 722 analog zips:
  - 2020 UWE/SDH (doi:10.5066/P13SWUMJ)
  - 2021 Kīlauea (P133YZ5J)
  - 2022 Kīlauea (P1SPIMMW)
  - 2023 Kīlauea (P1435ZZ5)
  - 2024 Kīlauea (P14APFQU)
  - Jan-Jun 2025 Kīlauea (P1ZGFGBI)
- Not used: JKA 2014 is digital only, and Mauna Loa 2021/2022 contain only `MLO_analog.zip`, which is a Pinnacle 5000 and is excluded.
- Monthly items, "July 1, 2025 to present with 60-day latency", parent `68ae1fb1d4be025fdd4ae0df`. The POC, KAE and IKI station items are used, months 2025-07 to 2026-09 as of the 2026-12-23 snapshot. KAE 2025-12 to 2026-07 are 212-byte header-only placeholders and are not pinned.
- Pinned inventory (`scripts/resources.tsv`): 70 files, 176,156,272 bytes. That is 21 yearly zips, 37 monthly zips, 3 station readmes and 9 FGDC XMLs. Each is pinned by item id, content-addressed `file/get` URL, size, publisher MD5 and SHA-256.
- Rights:
  - The item JSON `rights` field for the 2021-2025 releases and the three monthly items reads "This work is marked with (the) Creative Commons Zero v1.0 Universal (CC0-1.0)".
  - The 2020 item has no rights field. Its FGDC `useconst` and `accconst` are "None.", its originators are USGS HVO staff and it is USGS-published, so it is US public domain (17 U.S.C. 105).
  - The 2023-2025 FGDC `useconst` reads "No use constraints. We request that the suggested citation … be included".

## Shape and conversion

Each natural record is one station CSV member of a pinned zip, as the publisher cut it:
- Yearly releases: a station-year file, or a station segment around outages and re-levels.
- Monthly items: a station-month file.

A record is kept only if all of these hold:
- its station readme contains `Tiltmeter: Applied Geomechanics 722`, `Tiltmeter Type: analog` and `Zeno-3200`
- its header begins `UTCDateTime, Xtilt(volt), Ytilt(volt)`
- it has at least 1,000 non-missing values

The build applies `float()` to column 2 and packs the values as little-endian IEEE-754 binary64 in row order. Missing-value handling:
- Empty or NaN tokens are dropped and counted.
- Rows with the wrong field count are dropped and counted.
- Tokens off the lattice (more than 6 decimals) or above 20 V fail the build.

Left out:
- Ytilt, the symmetric second axis.
- EastTilt/NorthTilt, which are derived from Xtilt/Ytilt with station constants.
- Temperatures and supply voltage.

Re-level voltage steps and eruption tilt steps are kept as published.

## Accepted output

- CSV members read: 60. Dropped below 1,000 values: 4.
  - POC 2021: 0 non-NaN values
  - POC 2022: 49 non-NaN values
  - POC 2023-01-01..01-11: 2 non-NaN values
  - KAE 2025-11: 419 rows
- NaN rows dropped: 1,066,608, all but one in the excluded POC files. Malformed rows: 0.
- Primary samples: 56.
  - 20 yearly or segment files: UWE 2020-2024, IKI/KAE 2021-2025H1, POC 2023-2025H1, POO 2021.
  - 36 station-months: POC 15, IKI 15, KAE 6.
- Primary values: 8,505,633
- Primary bytes: 68,045,064
- Sample size: minimum 27,480 values (KAE 2026-08), median 44,640, maximum 526,887 (KAE 2024).
- Value range: -6.228405 V to 3.072456 V.
- Aggregate SHA-256 of the sample bytes, concatenated in sorted path order: `c47577b227786484160ec497adfc1638d0a2cd84fc488994d6feff67ca5bb05e`
- Strict v2 (driver): verdict OK, best_bf 5.61 (top op `zl.delta_int`), production gap -0.91%. The nearest family is `google_pd1_nn_tuning_valid_ce_loss_f64:valid_error_rate_f64` at fdist 0.214 (d_bf 0.055, c_top3 0.19). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` reports PASS with no warnings.
- **verify.sh:** I re-ran it and it passed (23 s). It checks sizes, MD5 and SHA-256 for all 70 files, then does an independent csv+Decimal re-derivation and an exact comparison of the stored doubles. Counters, min/max, the degeneracy floor (at least 100 distinct values, span at least 1e-4 V), duplicates, strays and the manifest totals all check out. `build.sh` reads only `.data/downloads`. The scripts contain no credentials.
- **Bytes (struct, all 56 files):**
  - Every value equals the double of `round(x*1e6)/1e6`, and the micro-unit gcd is 1.
  - About 10% of values are multiples of 10 µV and about 1% of 100 µV, so the 6th decimal is used in both yearly and monthly files.
  - The minute-to-minute |Δ| median is 26-670 µV depending on station, with no flatlines. The modal value covers at most 0.11% of a sample. zlib ratios are 1.47-2.51x.
- **Cadence and overlap:**
  - Timestamps are monotonic at 60 s: 8,496,603 intervals plus 8,669 gaps.
  - KAE 2021 shows 1-second logger clock jitter; UWE 2020 has one duplicated row, kept as published.
  - Yearly releases end 2025-06-30 and monthly files start 2025-07-01, so no data is duplicated.
- **KAE re-install:** after its Aug 2026 outage, KAE has a new offset (about 0.27 V) and lower noise. The publisher's cX=49.8 still reproduces EastTilt from Xtilt, so it remains the same AGI 722 channel.
- **Rights:** I opened all 9 item JSONs and all 9 FGDC XMLs locally; the results are as listed under Source and rights.
- **Novelty:**
  - `novelty.py --terms` finds no tiltmeter material anywhere except this candidate.
  - `--type/--instrument/--archive` return 0 matches each.
  - `--url` crashes on an unrelated corpus URL, so I grepped the ScienceBase hosts and item ids by hand in `datasets/*/manifest.toml`: there is no overlap with any accepted recipe.
- **Population:** I probed the API listings of the parent folder and the unused releases. The recipe exhausts the AGI 722 analog population available up to the pinned monthly snapshot.
- **Minor documentation note (not blocking):** `semantic_meaning` says "about 50 microradians per volt". That holds for UWE, IKI, KAE and POO, but POC's published scale is about 100 µrad/V (cX=99.8).
