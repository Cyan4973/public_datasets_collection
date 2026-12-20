# KNMI hourly horizontal visibility (VV code) uint8 development

## Outcome

Accepted `knmi_uurgeg_hourly_visibility_vv_code_u8`. The source is the KNMI climatology archive "uurgegevens van het weer in Nederland": hourly horizontal visibility at Dutch synoptic stations, kept as the native 2-digit KNMI/WMO VV code.

This is the corpus's first horizontal (meteorological) visibility quantity at any width. The accepted 8-bit met-station families nearby are:
- DWD present weather (ww)
- DWD total cloud cover (okta)
- DWD sunshine duration
- NOAA ASOS wind speed and temperature

Strict v2 measured the series as novel (OK). Its nearest family is `tr_ood:summer_vv_coh12_u8`: fdist 0.2417, d_bf 0.0112, c_top3 0.0349, gap −1.15% against 0.0%.

## Source and rights

- Landing page: https://www.knmi.nl/nederland-nu/klimatologie/uurgegevens (279 zip hrefs, 50 of them for 2011-2020)
- Resources: `https://cdn.knmi.nl/knmi/map/page/klimatologie/gegevens/uurgegevens/uurgeg_<STN>_2011-2020.zip`
  - 50 files, 63,078,671 bytes, S3 Last-Modified 2022-02-01
  - each pinned by name, station, exact size and MD5 (S3 single-part ETag) in `scripts/pinned_files.tsv`
  - per-file sha256 recorded in `download_inventory.tsv`
- License: CC0 1.0. https://www.knmi.nl/copyright says: "Tenzij anders vermeld is op de inhoud van deze website de Creative Commons zero verklaring (CC0) van toepassing."
  - Requested attribution: "bron: KNMI"; KNMI is not involved in derived works.
  - The landing page that links the data files states no exception.
  - `download.sh` re-checks the CC0 sentence on the live page.
- Excluded:
  - 2021-2030 files: regenerated daily, so they cannot be pinned.
  - pre-2011 decades: human-observer era or straddling the switch to automatic sensors.

## Shape and conversion

- **Natural record:** one station-decade file, one latin-1 CSV-like table per zip. A sample is that file's VV column in time order.
- **Decoding:**
  - The `# STN,` header is located and VV is taken by name.
  - Fatal checks: every row's width, the station id, and strictly increasing (date, hour).
  - Valid codes (0..50, 56..89) are written unchanged as uint8.
- **Blank hours:** dropped, with no sentinel and no gap filling. Counted per sample in `rows_blank_vv_dropped`.
- **Off-lattice values:** five 1-2 digit values are dropped and counted in `rows_invalid_vv_dropped`, never remapped. They are `51` at 267, 279, 290 and 370, and `98` at 269. More than 3 per file is fatal; anything non-numeric is fatal.
- **Excluded stations:** station-decades with fewer than 1,000 values, fewer than 5 distinct codes, or one code at 80% or more. Here that removed the 22 stations with no visibility sensor, whose VV is 100% blank.
- **Independent check:** `verify_vv.py` re-derives every sample with the csv module and a lookup table, then compares bytes, sha256, blank/invalid counts, min/max and the manifest totals.

## Accepted output

- Station-decades planned: 50; kept: 28; excluded with all-blank VV: 22
- Source rows scanned: 4,205,520
- Blank VV hours dropped in kept stations: 103,799, of which 98,512 are trailing runs at 210, 323 and 356 where the sensor ended
- Off-lattice values dropped: 5
- Primary samples: 28
- Primary values and bytes: 2,245,244 (uint8)
- Sample sizes: minimum 26,335, median 87,535 (gate) / 87,553 (upper-middle, as in the README), maximum 87,672
- Distinct codes: 80, range 0..84
- Top code overall: 70 (13.5%); highest single-code share in any sample: 16.35%
- Aggregate SHA-256 of the samples concatenated in index order: `56303eae60178bfccbedcaef452750df4fd9468c191a30a0b222f91cd52125e5`

## Judge checks

- **Mechanics.** `gate.py` passed with no warnings. I ran `verify.sh` myself and it passed (`samples=28 values=2245244 … excluded={'thin': 22}`). `build.sh` reads only `.data/downloads/<id>/`.
- **Bytes.**
  - A third, regex-based parser I wrote reproduced stations 260, 242, 210, 356, 323, 380 and 235 byte for byte.
  - The first raw VV values at station 260 (5, 2) match the first output bytes.
  - Per-sample entropy is 4.81-5.21 bits, lag-1 equality 0.26-0.33 and median |Δ| 2, with 1-4% fog hours below 1 km.
  - Stations 260 and 344 agree on only 19.5% of aligned hours: separate sensors, not near-duplicates.
- **Lumpy histogram.** Codes 65/70/75/80 show up as peaks at every station. Among codes ≥ 65 their share is steady by year (0.63-0.69) and changes smoothly with hour of day (0.52 at midday, 0.78 at night). That is not a step at fixed reporting hours, so it reads as a property of the source processing, not a mix of regimes.
- **Homogeneity.** The IX indicator is 5/6/7 (automatic) for every kept VV hour except a single IX=1 hour at 290, Schiphol included. This confirms the whole decade is in the automatic-sensor regime the README claims.
- **Rights.** I fetched https://www.knmi.nl/copyright myself and confirmed the CC0 sentence and the attribution text. I also checked the landing page for any exception and found none. No credential patterns in any script.
- **Novelty.**
  - `novelty.py --url` crashes inside the tool (Invalid IPv6 URL in `normalize_url`, caused by an existing corpus URL), so I ran `--terms` instead and grepped `datasets/`, `staging/`, `attempts/` and `pipeline/` for `knmi.nl`. The only hits are this recipe and its ledger row.
  - The other "visibility" hits are interferometric (EHT, VLTI), GNSS CN0, the unrelated downstream `appl_visibility`, and one f64 column in the mixed `appliances_energy_uci` table, which comes from another source.
  - `--type/--instrument/--archive` return 0 matches.
- **Minor, non-blocking.**
  - The README's statement that the automatic switch happened in 2002-2003 is not checked against KNMI station histories; the IX evidence covers the kept decade.
  - The README median (87,553) is the upper-middle value, while the gate reports 87,535.
