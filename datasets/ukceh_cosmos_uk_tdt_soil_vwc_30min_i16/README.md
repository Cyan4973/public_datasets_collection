# UKCEH COSMOS-UK 30-minute buried-TDT soil water content (int16)

In-situ volumetric soil water content (%) every 30 minutes from the buried
TDT (time-domain transmissometry) probes of the UK Centre for Ecology &
Hydrology COSMOS-UK soil-moisture network, complete calendar years
2013-2025. Each sample is one probe (`tdt1_vwc`..`tdt10_vwc`) at one site over
one calendar year, stored as little-endian int16 hundredths of a percent
(36.22 % -> 3622).

## Source and license

- API: COSMOS-UK OGC-EDR API, `https://cosmos-api.ceh.ac.uk/` (version 1.3.8
  at authoring), collection `30M`. No key or login.
- Catalogue record: <https://catalogue.ceh.ac.uk/documents/e29d2d3b-8aaf-4b13-9577-5ca9b8215e73>,
  "COSMOS-UK API (2013 to current day)": "The COSMOS-UK API provides public
  access to near real-time COSMOS-UK soil moisture and meteorological data
  ... Data is freely available under an Open Government License (OGL)."
- License: Open Government Licence v3.0. Attribution to UKCEH COSMOS-UK.

## Scope

- Sites: the 51 sites in `sites_20261216.tsv`. This is the
  `/collections/30M/locations` list captured on 2026-12-16, minus CAMBO,
  which was installed in 2026 and has no complete past year. It includes the
  four decommissioned sites COCHN, HARWD, RDMER and WYTH1.
- Parameters: `tdt1_vwc`..`tdt10_vwc` only. Each request asks for all ten.
  Most sites have only tdt1/tdt2 (10 cm). Profile sites such as CHIMN and
  COCHN also have probes at 5, 15, 25 and 50 cm. Depth comes from the CSV
  `parameter-name` ("TDT 03 - Volumetric Water Content at 5cm") and is
  recorded per sample as `depth_cm`.
- Excluded: `tdtN_tsoil`, the STP soil temperatures `stp_tsoil*` (a different
  quantity, sometimes reported with 3 decimals, so a different lattice), the
  CRNS-derived `cosmos_vwc`, and all meteorology.
- Years: 2013-2025 UTC calendar years. The API is near-real-time, so the
  current year is never used.

## Download

`download.sh` makes 51 anonymous GETs, one per site:

```
https://cosmos-api.ceh.ac.uk/collections/30M/locations/<SITE>?datetime=2013-01-01T00:00:00Z/2025-12-31T23:30:00Z&parameter-name=tdt1_vwc,...,tdt10_vwc&f=CSV
```

Requests are 3 s apart, with curl retries and up to 3 validated attempts
per site. Each reply is a ZIP holding one CSV:

```
timestamp,<request time>
site-id,ALIC1
site-name,Alice Holt
date-installed,...
date-decommissioned,N/A
parameter-id,tdt1_vwc,...,tdt10_vwc
parameter-name,TDT 01 - Volumetric Water Content at 10cm,...
parameter-units,%,...
2016-01-01T00:00:00Z,36.22,,,,,,,,,
```

Missing slots are empty cells. No NaN or numeric sentinel showed up in the
probes. The API returns a row for every 30-minute slot from the site's
install date. `scripts/cosmos_tdt.py check` rejects any payload that does not
match the expected structure: the header keys, the site id, the exact
parameter list, `%` units, depth labels, 11 fields per row, on-grid and
strictly increasing timestamps inside the range, and numeric-or-blank cells.

Because the data is live and may be re-QC'd, and every reply embeds its
request time, there is no upstream checksum. `download_plan.tsv` records the
ZIP sha256 and the sha256 of the CSV minus its first (timestamp) line. Build
and verify both re-check them. The expected download is about 60-90 MB.

## Build

`build.sh` runs `scripts/cosmos_tdt.py build`:

1. Parse each site CSV and drop empty cells.
2. Group the values by (probe, UTC calendar year).
3. Convert exactly, with no floats: `d[.f]` -> `int(d)*100 + int(f.ljust(2,'0'))`.
   A value with more than 2 decimals aborts the build.
4. Inclusion rules, fixed before download, per probe-year:
   - valid slots >= 50% of the year's slots (17,520 or 17,568)
   - all values within 0..100 %. A violation, such as a -9999 sentinel,
     excludes the whole probe-year. Nothing is clamped.
   - at least 2 distinct values
   - the most frequent value covers at most 80% of the valid slots
     (stuck-sensor guard)
5. Write `samples/<id>/tdt_vwc_i16/<SITE>_tdtNN_<YYYY>.bin`, one int16 array in
   time order. `index/<id>/samples.jsonl` adds `site_id`, `probe`,
   `depth_cm`, `year`, `slots_in_year`, `valid_count`, `missing_count`,
   `min`, `max` and `sha256`. Every probe-year decision is listed in
   `filtered/<id>/probe_year_stats.tsv`.

Exact 0.0 readings occur in some probe-years. They come from failing deep
probes, such as CHIMN tdt10 at 50 cm. They are published values inside the
range, so they are kept unless the mode-share guard excludes the probe-year.

## Verify

`verify.sh` re-parses every ZIP with `csv` + `decimal.Decimal`, a code path
independent of the builder's string arithmetic. It then:

- re-derives every inclusion decision and every sample's bytes, and compares
  them byte for byte
- checks the checksums, the index bookkeeping and the manifest
  `sample_count` / `total_size_bytes`
- fails on constant, out-of-range or duplicate samples and on the
  acceptance floor

## Probe results (authoring, 2026-12-16)

Three full-range site queries were tested: CHIMN (2.2 MB), MOORH (0.97 MB)
and COCHN (1.0 MB). They built 124 samples (2.13 M values, 4.26 MB). 14
partial install/decommission years were dropped for low coverage, and the
median sample has 17,520 values. Values are 2-decimal (or 1-decimal with the
trailing zero dropped), with no tokens other than blank. The card's probe of
ALIC1 2021 found steps on a non-uniform TDT lattice (deltas of ±6, ±11/12,
±17/18, ±23 hundredths).

## Realized build (2026-12-16)

- Download: 51/51 sites returned data, 77.1 MB of ZIPs (960 s).
- Primary output: 2,262 probe-year samples, 37,967,072 int16 values,
  75,934,144 bytes, all 51 sites, years 2014-2025 (no 2013 year reached
  50% coverage). The median sample has 17,520 values and the smallest 8,768.
- Depths: 10 cm 962 samples (tdt1/tdt2 at every site), 5 cm 322, 15 cm 326,
  25 cm 329, 50 cm 323 (the profile sites).
- Probe-year decisions: 2,262 kept, 197 dropped for coverage below 50%
  (partial install, decommission or outage years), 1 dropped by the mode-share
  guard (HLACY tdt10 2018). None was dropped for out-of-range values: no
  sentinel and no value outside 0..100 % appeared.
- Value range: 0 to 92.80 %. Readings above 80 % come from peat or organic
  sites (TADHM, GLENS, GLENW, CHOBH, HARWD and others).
- Exact 0.00 readings: 226 samples contain at least one. In 27 of them zeros
  are more than 10% of the values and in 12 more than 30%. These are almost all
  deep (25-50 cm) probes at HLACY, EUSTN and CHIMN, the failing-sensor case
  described above. They stay in under the pre-registered rules; the largest
  share is 66.7% (HLACY tdt10 2019).
