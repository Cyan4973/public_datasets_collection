# MaStR solar unit gross capacity (Bruttoleistung, watts), uint32

Gross installed capacity (`Bruttoleistung`, module peak power) of every commissioned
photovoltaic generation unit (`EinheitSolar`) in the German Marktstammdatenregister
(MaStR, run by the Bundesnetzagentur), from the pinned **Gesamtdatenexport of
2026-10-01** (Stichtag snapshot, export version 26.1). The register publishes kW with
exactly three decimals (1 W resolution); the recipe stores each value exactly as an
integer number of watts in little-endian `uint32`. One sample is one commissioning-year
cohort (all units whose `Inbetriebnahmedatum` falls in that calendar year), values in
publisher file order.

## Source and licence

- Page: <https://www.marktstammdatenregister.de/MaStR/Datendownload>. It lists
  "Gesamtdatenauszug vom 01.10.2026 · Download Daten [ZIP / 3.142.869 KB] · Typ: XML ·
  Letzte Aktualisierung: 01.10.2026 03:30:15 · **Lizenz: Datenlizenz Deutschland –
  Namensnennung – Version 2.0** · Nutzungsbedingungen: Link"
  (→ <https://www.govdata.de/dl-de/by-2-0>).
- Required attribution: *Datenlizenz Deutschland – Namensnennung – Version 2.0,
  Bundesnetzagentur, Marktstammdatenregister.*
- Zip: `https://download.marktstammdatenregister.de/Stichtag/Gesamtdatenexport_20261001_26.1.zip`,
  3,218,297,640 bytes, Last-Modified 2026-10-01T01:30:10Z, 440 DEFLATE members, no
  zip64, central directory at offset 3,218,251,631 (45,987 bytes).

## What is downloaded (about 1.1 GB, not the 3.2 GB zip)

The 66 members `EinheitenSolar_1.xml` … `EinheitenSolar_66.xml` are contiguous in the
zip (local headers from 673,446,492 to 1,772,179,752 inclusive): 1,098,729,904 bytes
compressed, 22,358,148,758 bytes of UTF-16LE XML uncompressed. `download.sh`:

1. scrapes the Datendownload page for the `Stichtag/Gesamtdatenexport_20261001_*.zip` link
   (older Stichtag exports have been renamed with a `_<hash>` suffix), falling back to the
   pinned name, and checks the licence line is present;
2. checks the total size through a one-byte range GET (`Content-Range`);
3. fetches the central-directory tail (SHA-256 pinned) and checks EOCD (440 entries,
   offset, size), the 66 solar members, their contiguity and totals;
4. fetches the solar byte range in 64 MiB pieces, each required to be HTTP 206 with the
   exact length, appended to a `.part` file (re-runs resume), then walks every local
   header against the central directory;
5. fetches the 1.5 MB export documentation zip (PDF + XSD, SHA-256 pinned).

Nothing is extracted to disk: build and verify inflate each member in streaming fashion
with `zlib.decompressobj(-15)` and check CRC32 and uncompressed size per member.

## Conversion

- Members in publisher numbering order 1..66, `<EinheitSolar>` elements in file order.
- Value: the element's single `<Bruttoleistung>`; text must match `[0-9]+\.[0-9]{3}`;
  `watts = int(Decimal(text) * 1000)` (exact); values > 2^32−1 are fatal.
- Key: year of the single `<Inbetriebnahmedatum>` (`YYYY-MM-DD`).
- Only `Bruttoleistung` is read as a value. `Nettonennleistung`,
  `ZugeordneteWirkleistungWechselrichter` (inverter power), storage units and other unit
  types are different quantities and are not mixed in.
- Output: `samples/<id>/solar_bruttoleistung_w_u32/inbetriebnahme_<YYYY>.bin`, plus
  `index/<id>/samples.jsonl` (with `commissioning_year`, `min`, `max`,
  `distinct_values`, `fraction_gt_65535`, `sha256`) and `filtered/<id>/ingest_stats.json`
  (per-member unit counts, all exclusion counts, Energietraeger histogram).

## Missing-value / exclusion policy (identical in build and verify)

- Units **without `Inbetriebnahmedatum`** are excluded (planning stage; their
  Bruttoleistung is a plan value, not an installed unit). Counted by
  `EinheitBetriebsstatus`.
- **Sparse commissioning years** (< 1,000 units: placeholder dates such as 1900 and
  the pre-EEG 1980s/1990s) are excluded and counted per year.
- **Malformed elements** (Bruttoleistung missing, duplicated or not exactly 3 decimals;
  duplicated or malformed Inbetriebnahmedatum) are excluded and counted; more than 0.01%
  of units is fatal.
- Zero values are kept as published (counted). No imputation.

## Width

The values form a product lattice (module count × module watt rating) with strong modes
at 600/800 W balcony systems and 3–30 kWp rooftops, and a long tail of MW-scale parks
(up to 162,262,200 W). In the full build 158,800 of 6,463,005 values (2.46%) are above
65,535 W. Per cohort the share runs from 0.06% (1998) to 8.40% (2018). It is 4–8% in
2009–2020 and about 1.2–1.6% in the 2023–2026 balcony-PV boom. Per-year fractions are in
`samples.jsonl` (`fraction_gt_65535`) and in the table below. (The author-phase probe of
member 1 alone overstated this at 7–19%.) Every cohort from 1997 on has a maximum above
65,535 W, so uint16 would be lossy for all 30 samples. uint32 is the smallest native lossless integer width; float32 kW cannot hold 1 W
resolution above ~8.4 MW.

## Realized output

Built 2026-12-21 from the 2026-10-01 Stichtag export. verify.sh re-derived every sample
byte for byte, and the gate passed.

- 66 members, 6,535,547 `EinheitSolar` elements (all Energietraeger 2495 = solare
  Strahlungsenergie). CRC32 and size OK for every member.
- **Emitted: 30 samples (commissioning years 1997–2026), 6,463,005 uint32 values,
  25,852,020 bytes.** Median sample: 76,483 values. Smallest: 1,478 values (1997).
- Excluded, no `Inbetriebnahmedatum`: 68,565 units, all `EinheitBetriebsstatus` 31
  (in Planung).
- Excluded, sparse years (< 1,000 units): 3,977 units in 1900–1996. These include
  placeholder or implausible dates such as 1900–1960 and the pre-EEG 1990s.
- Excluded as malformed: 0. Every element had exactly one Bruttoleistung with exactly
  3 decimals. Zero-valued units emitted: 0.
- Values are kept as published. 3,796 units (0.06%) are below 100 W. Minimum values of
  1 W appear in many cohorts and are very likely entry errors (W typed into the kW field).
  They are register content, so they are neither filtered nor corrected.

| year | values | min W | max W | distinct | > 65,535 W |
|---:|---:|---:|---:|---:|---:|
| 1997 | 1,478 | 10 | 1,016,000 | 326 | 0.20% |
| 1998 | 1,598 | 240 | 435,000 | 354 | 0.06% |
| 1999 | 2,334 | 10 | 999,000 | 416 | 0.17% |
| 2000 | 9,320 | 10 | 441,030 | 1,014 | 0.21% |
| 2001 | 21,950 | 1 | 750,000 | 1,564 | 0.42% |
| 2002 | 18,218 | 120 | 750,000 | 1,765 | 0.71% |
| 2003 | 19,798 | 5 | 1,000,000 | 2,058 | 0.34% |
| 2004 | 47,185 | 9 | 6,300,000 | 4,968 | 1.11% |
| 2005 | 67,216 | 1 | 5,291,000 | 6,599 | 1.19% |
| 2006 | 63,885 | 30 | 5,000,000 | 5,916 | 1.19% |
| 2007 | 76,946 | 6 | 5,567,600 | 6,554 | 1.75% |
| 2008 | 115,432 | 130 | 10,026,720 | 8,114 | 2.12% |
| 2009 | 182,406 | 4 | 54,356,000 | 11,555 | 3.99% |
| 2010 | 258,562 | 8 | 24,240,600 | 16,149 | 5.87% |
| 2011 | 260,753 | 3 | 24,715,460 | 15,747 | 5.45% |
| 2012 | 174,329 | 7 | 25,559,140 | 12,611 | 6.34% |
| 2013 | 120,006 | 1 | 10,000,000 | 7,976 | 4.00% |
| 2014 | 72,780 | 80 | 9,999,450 | 5,505 | 4.15% |
| 2015 | 48,157 | 10 | 10,000,000 | 4,209 | 4.61% |
| 2016 | 51,212 | 20 | 9,999,510 | 3,833 | 3.87% |
| 2017 | 66,568 | 5 | 9,998,100 | 4,636 | 4.71% |
| 2018 | 76,019 | 1 | 20,996,010 | 6,426 | 8.40% |
| 2019 | 112,268 | 4 | 12,798,810 | 8,153 | 8.11% |
| 2020 | 188,639 | 1 | 62,147,280 | 8,632 | 4.67% |
| 2021 | 238,078 | 1 | 88,680,540 | 8,082 | 2.95% |
| 2022 | 402,199 | 1 | 153,131,420 | 8,162 | 1.67% |
| 2023 | 1,106,297 | 1 | 109,712,930 | 12,355 | 1.19% |
| 2024 | 1,105,643 | 1 | 162,262,200 | 14,408 | 1.51% |
| 2025 | 908,862 | 1 | 102,286,800 | 13,149 | 1.58% |
| 2026 | 644,867 | 1 | 70,398,000 | 9,648 | 1.15% |

## Privacy

Operator IDs, unit names, municipality, postcode and all other text fields are discarded
at parse time and never written. Only integer watts are emitted, keyed by year.

## Runtime

The full build took about 1 min 54 s and verify about 1 min 55 s (single core, streaming
inflate of 22.4 GB of UTF-16 XML).
