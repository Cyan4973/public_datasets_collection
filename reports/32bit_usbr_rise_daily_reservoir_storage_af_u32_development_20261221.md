# USBR RISE daily reservoir storage uint32 development

## Outcome

Accepted `usbr_rise_daily_reservoir_storage_af_u32`. It holds daily reservoir storage volume from the US Bureau of Reclamation's Reclamation Information Sharing Environment (RISE). Each sample is one reservoir's complete daily record in whole acre-feet, stored as native little-endian uint32.

This is the corpus's first reservoir storage family. The nearest hydrologic families measure different things: the USGS NWIS streamflow and gage-height families (float64) measure a flow or a water level, and NWM retrospective streamflow (int32) is a simulated flow. Storage is an integrated volume state, with seasonal fill and drawdown and multi-year drought and flood cycles. Strict v2 rates the family STRONG: the production transformer gap is -11.3%, and the nearest family is `tr_ood:cyprus_pmu_parity_channels_f32` at fdist 0.308.

## Source and rights

- Source: RISE API `https://data.usbr.gov/rise/api/`, anonymous and keyless.
- Data: one `result/download?type=csv&itemId=<id>&after=1900-01-01&before=2026-09-30&order=ASC` CSV per catalog item. `download.sh` checks each item against `catalog-item/<id>`: parameterId 3 `Lake/Reservoir Storage`, unit `af`, timestep `daily`, transformation `instant`, `isModeled=false`, and the pinned source and location codes.
- Pins: `items.tsv` holds per-item `series_rows` and `series_sha256`, the SHA-256 of the bytes after `#SERIES DATA#`, because the preamble carries the download date. Both come from the 2026-12-21 download.
- License: US Government work (17 U.S.C. 105). The DOI Copyright, Restrictions and Permissions notice states: "Generally, materials produced by federal agencies are in the public domain and may be reproduced without permission." The catalog describes the items as "California Great Basin Region Water Operations Data", i.e. Reclamation's own operational records, not donated material. The only RISE disclaimer says the data are provisional.
- Download: 11 CSVs plus catalog JSON, 36,884,624 bytes.

## Shape and conversion

- Each natural record is one RISE catalog item: one reservoir's full daily storage series. The decimal `Result` text is parsed to an exact integer and written as little-endian uint32 in ascending UTC timestamp order.

Row policy, mirrored independently in verify:
- empty `Result` is dropped (540 rows at Havasu);
- `resultType` other than `observed` is dropped (none occurred);
- interior zero runs are dropped as placeholders (31 Whiskeytown weekend and holiday zeros during first filling in 1963, and 2 Havasu zeros on 1994-10-08/09);
- leading empty-pool zero runs at dam closure are kept (2 each at Berryessa and Whiskeytown);
- non-zero values are never altered.

Series policy:
- A series is rejected whole, never rounded, if it has any fractional, negative or out-of-range value, has fewer than 1,000 values or 100 distinct values, or has a maximum below 65,536 af. This rejected Lake Mohave (1 fractional row), Folsom (4), Cachuma (1,064) and New Melones (76).
- The four afterbays (Keswick, Lewiston, Natoma, Spring Creek) are excluded because they stay in the uint16 range.
- Excluded source systems: uchdb2 (57 items) and GPHYDROMET (83) publish fractional af, CPNHydromet (66) has scattered one-decimal rows, and UCHDB2 (4) is modeled.

## Accepted output

| item | reservoir | period | values | min af | max af | distinct |
|---|---|---|---|---|---|---|
| 6124 | Lake Mead | 1937-05-28..2026-09-30 | 32,633 | 6,826,340 | 29,904,000 | 17,621 |
| 6129 | Lake Havasu | 1938-10-01..2026-09-30 | 31,600 | 23,500 | 856,600 | 6,022 |
| 10782 | Lake Berryessa | 1957-01-09..2026-09-30 | 25,463 | 0 | 1,733,450 | 9,845 |
| 10807 | Millerton Lake | 1944-02-22..2026-09-30 | 30,169 | 24,700 | 528,768 | 10,872 |
| 10827 | Whiskeytown Lake | 1963-05-01..2026-09-30 | 22,947 | 0 | 258,552 | 2,325 |
| 10854 | Trinity Lake | 1962-11-01..2026-09-30 | 23,342 | 222,350 | 2,588,340 | 10,974 |
| 10864 | Shasta Lake | 1943-12-30..2026-09-30 | 30,223 | 15,200 | 4,550,300 | 12,880 |

- Primary samples: 7
- Primary values: 196,377
- Primary bytes: 785,508
- Minimum / median / maximum sample: 22,947 / 30,169 / 32,633 values
- Aggregate decoded SHA-256 (index order): `38632ed840914f760f62fc0400607af7a68694b6a4e032f0e8c943842023d0ca`

## Caveats

- The family is small (7 samples, about 0.8 MB). That is the whole integral-af population of large RISE reservoirs.
- Only 3 of the 66 CPNHydromet storage items were probed (American Falls, Kachess, Grand Coulee). All three have scattered one-decimal fractional rows, so the whole system was excluded. A few fully integral CPN records may exist.
- Values are provisional. If upstream revises a record, the pins make `download.sh` stop instead of silently drifting.
- Published artifacts are kept as is:
  - Two Havasu data-entry spikes: 856,600 on 1952-12-02 (also the sample maximum) and 60,000 on 1977-05-09.
  - Three Lake Mead area-capacity-table steps: +3.30M af on 1942-06-18, -3.95M af on 1949-09-30, -0.92M af on 1967-03-31.
  - A one-day Lake Mead dip on 1943-09-12.

  The README discloses the Havasu spikes but mentions the Mead table only as "older".
- The precision grid shifts within each record: 1,000-af or 100-af steps in early decades, 1-10 af recently.

## Judge checks

- `gate.py staging/usbr_rise_daily_reservoir_storage_af_u32`: PASS with no warnings.
- `bash verify.sh`: verify OK, run by the judge. It re-checks the pins against the stored CSVs, compares bytes with its own independent re-derivation, and checks the index, the decisions file and the manifest totals.
- Independent re-derivation with the judge's own csv parser and zero-run rule: all 7 samples byte-identical, and index min/max agree.
- Byte inspection with `struct`:
  - Ranges and units are plausible for each reservoir, and the most common value covers at most 0.8% of a sample.
  - The largest one-day rises match documented floods: Millerton December 1955; Shasta and Trinity December 1964, January 1974 and 1996-12-31.
  - Every sample's maximum is at least 258,552 af, so the uint32 width is honest.
  - There is no interleaving, and no sample is a concatenation of records.
- Build and verify use only local files; neither contains curl, urllib or http. No credentials anywhere in the scripts. `download.sh` and `rise.py` predate the last download run; only the `items.tsv` pins changed afterwards, and verify confirms them.
- Rights: the judge read the public-domain sentence in the stored DOI copyright page and the catalog metadata.
- Novelty:
  - `novelty.py --terms`: no hydrologic match locally or downstream.
  - `--type/--instrument/--archive`: 0 matches each.
  - `--url` crashed on a malformed URL elsewhere in the corpus, so manifests were grepped for `usbr.gov`: only this recipe matches.
- Fractional-row probes of CPNHydromet: American Falls 402 rows (1926-2013), Kachess 882 rows (1985-2026), Grand Coulee 9 rows (1997, anomalous low values). This supports excluding the system.
