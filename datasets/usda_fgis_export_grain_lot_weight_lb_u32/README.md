# USDA AMS FGIS Export Grain Inspection Lot Weight (Pounds), UInt32, CY1983-CY2025

The USDA Agricultural Marketing Service's Federal Grain Inspection Service
(FGIS) officially inspects and weighs US export grain. It publishes one CSV per
calendar year, `CYyyyy.csv`, with one row per export inspection certificate:
<https://fgisonline.ams.usda.gov/ExportGrainReport/>, linked from
<https://www.ams.usda.gov/resources/fgis-data-and-statistics>.

This recipe emits a single primary series: the certificate's **Pounds** column,
the official lot weight in whole pounds, stored as little-endian `uint32`. It
writes one sample per calendar-year file in native file order, for CY1983 to
CY2025 (43 files).

## Material

- **Quantity.** The officially weighed grain quantity of one export lot
  certificate. Commodities include wheat, corn, soybeans, sorghum, barley and
  other graded grains. Carriers include ocean vessels, barges, rail, trucks and
  containers.
- **Range.** About 27,000 lb (a single truck or container) to over 2e8 lb (a
  large ocean vessel).
  - CY2023 probe: 22,859 certificates, min 44,000, max 189,113,140, 2,922
    distinct values; 95% of values exceed 65535 and 16% exceed 2^24. Standard
    container lot sizes repeat (1,080,000 lb x 3,896; 594,000 x 1,127;
    54,000 x 1,060), and 90% of values are multiples of 100.
  - CY1983 probe: 8,492 certificates, vessel-heavy (75% carrier type 1), min
    27,000, max 224,210,000, 5,829 distinct values; 50% exceed 2^24, and every
    value is a multiple of 1,000.
- **Regime shift across years.** The carrier mix moves from bulk vessel and
  rail lots in the 1980s to container-dominated rows in the 2010s-2020s
  (carrier type 6 is 68% of CY2023 rows). Unit, lattice (whole pounds) and
  generation process (official FGIS weighing on certified scales) stay the
  same. Per-year statistics are written to
  `filtered/<id>/ingest_stats.json`. They cover blanks, zeros, carrier mix,
  min, median and max, distinct values, the fraction above 2^16 and 2^24, the
  fraction of multiples of 100, and the top values.
- **One row per certificate.** `Serial No.` has no duplicates within CY1983 or
  CY2023, and build records duplicate-serial counts for every year.
  `Subl/Carrs` is the number of sublots or carriers that the certificate
  covers, for example the cars of a unit train or a set of containers. It is a
  count on the same row, not a separate sublot row, so nothing is
  double-counted.
- **Not emitted.**
  - `1000 Bushels` and `Metric Ton` are FGIS conversions of Pounds:
    `Metric Ton == round(Pounds / 2204.6226)` on every probed row. They are
    used only as a unit or rescale check.
  - Grade-factor decimals (test weight, moisture, protein, dockage and so on)
    are a different material.
  - Text fields (carrier names, ports, destinations) are not numeric.

## Source and pins

- `resources.tsv` lists the 43 files with exact byte sizes and the HTTP
  `Last-Modified` stamps from 2026-12-20. Total: 319,851,694 bytes.
- `checksums.sha256` pins SHA-256 digests. It is complete for every file
  after the first driver download; the CY1983 and CY2023 digests were pinned
  from the author-phase probe.
- CY2026 is excluded because FGIS rewrites it weekly (last updated
  2026-12-14).
- FGIS also republishes older years at times: CY2022 in 2025-08, and CY2024
  and CY2025 in 2026-06. `download.sh` fails on any size or SHA-256 drift,
  and on a Last-Modified change of more than 600 s; re-pinning is a
  deliberate edit.
- FGIS sits behind two load-balanced IIS backends (`X-Usda-Info: WEB-P1` /
  `WEB-P2`) whose copies of a file carry Last-Modified stamps a few seconds
  apart (CY2023 alternates between 16:00:16 and 16:00:19 GMT at the same
  Content-Length). The first driver download failed on exactly this, so
  `download.sh` tolerates a skew of up to `LM_TOLERANCE_S` (600 s) and logs
  it. The SHA-256 pins decide whether the content is identical.
- The server ignores HTTP Range: a ranged GET returns the full 200 body. Files
  are 3-13 MB, so `download.sh` discards any partial file and re-fetches it
  whole. Stalls are bounded by `--speed-limit/--speed-time`, with curl retries
  and no `--max-time`.

**Extraction ratio, stated plainly.** About 320 MB of wide 112-column CSV
yields 2,310,388 bytes of uint32 (577,597 certificates, about 0.7%). No
leaner anonymous bulk source for per-certificate weights was found: the FGIS
listing offers only these yearly files, which have no column projection and
are not compressed. This is
per-record column extraction, not an aggregate, and the full documented
population (every certificate of every published complete year) is taken.

## Missing-value policy (build and verify)

- Header names are stripped of spaces. The source writes some of them as
  `"HT" ,`. `Pounds` is located by name in every file.
- A row whose field count differs from the header is **fatal**.
- Blank `Pounds` makes the row **missing**: it is excluded and counted per
  year.
- `Pounds` equal to 0 means no recorded weight. The row is excluded and
  counted per year.
- Non-digit `Pounds`, or a value above 2^32-1, is **fatal**.
- A year is **dropped**, and recorded in `ingest_stats.json`, when any of
  these holds:
  - more than 5% of its rows lack Pounds;
  - it keeps fewer than 1,000 rows;
  - `Metric Ton` can be checked on fewer than half of its kept rows;
  - `Metric Ton` disagrees with `Pounds/2204.6226` by more than 1 t on more
    than 1% of checked rows (a possible blank or rescaled column).
- Realized build (all 43 years): 0 blanks; 8 zero rows excluded (CY2017 1,
  CY2018 1, CY2024 1, CY2025 5); Metric Ton mismatches on 2 rows in total
  (CY1995 1, CY2013 1); 0 duplicate serials in any year; no year dropped.

## Realized output

43 samples (CY1983-CY2025), 577,597 values, 2,310,388 bytes. Per-year rows
range from 5,306 (CY1986) to 27,061 (CY2024). Medians fall from about 16-33M lb
(vessel-dominated 1983-2004) to about 0.86-1.0M lb (container-dominated
2007-2025); maxima stay at 1.6-2.5e8 lb. A handful of very small values exist
(e.g. 1, 3, 5, 11 lb in some 2009-2025 files); they are kept as published,
because they are digit-valid and non-zero (the Metric Ton cross-check cannot
distinguish them at that scale; they are likely clerical entries or sample
lots, and there are very few of them).
The fraction above 2^16 is 0.89-1.00 per year and the fraction above 2^24 is
0.16-0.64.

## Scripts

- `download.sh` fetches the pinned files and checks size, Last-Modified
  (within the backend-skew tolerance) and SHA-256. It then validates semantics:
  - CSV, not an HTML error page;
  - the 112-column header with a single `Pounds`;
  - a field count equal to the header on the first 2,000 rows;
  - `Cert Date` within the file's year;
  - digit-only Pounds.
- `build.sh` checks that every file is SHA-256-pinned, then runs
  `scripts/fgis.py build`. That step parses with `csv.reader` (latin-1, which
  cannot fail to decode), writes
  `samples/<id>/<id>/CYyyyy.u32le.bin`, `index/<id>/samples.jsonl`, with
  per-sample year, min, max, distinct count and sha256, and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/fgis.py verify`, which re-parses every file with
  an independent regex field tokenizer (no `csv` module), tested against
  `csv.reader` on synthetic quoted, comma- and quote-escaped input. CY2020
  contains 4 malformed quoted text fields with bare inner quotes (for example
  vessel name `""HOPE""`). `csv.reader` (non-strict) reads each one as a
  single field. The tokenizer falls back to a lenient one-line rule: the field
  ends at the first quote followed by a delimiter. That gives the same field
  count, and the count of such fields is logged per year. None of them is in
  the Pounds column, and the exact sample-byte comparison confirms this.
  It then:
  - re-applies the policy and compares sample bytes and index fields
    exactly;
  - checks that the dropped-year decisions match;
  - rejects degenerate samples: fewer than 100 distinct values, fewer than
    half the values above 65535, any zero, or one value covering 50% or more
    of the sample;
  - checks the floors (at least 10,000 values or 100 KB in total, and a
    median sample of at least 1,000 values) and the manifest
    `sample_count`/`total_size_bytes`.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/usda_fgis_export_grain_lot_weight_lb_u32/`.

## Rights

The files are works of a US federal agency (USDA AMS), published as open
anonymous downloads, and are public domain under 17 U.S.C. 105. FGIS gives no
separate license sentence. The rights basis is the statute, as for the
accepted BOEM OGOR-A and FHWA HPMS recipes. The records describe businesses
and logistics (certificates, vessels, ports, destination countries), not
people, and only Pounds is emitted.

## Novelty

`tools/autocollect/novelty.py --url fgisonline.ams.usda.gov/ExportGrainReport
--terms 'export grain' 'grain inspection' FGIS` (2026-12-20) found no URL,
recipe, registry or downstream match. It is a new source and a new quantity:
commodity shipment lot weights on a lot-size lattice. The nearest local u32
families are other US federal per-record integer columns, such as BOEM OGOR-A
monthly volumes and FHWA HPMS AADT. Those have different generating processes
and distributions, but the byte-level Strict v2 gate is the arbiter.
