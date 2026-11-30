# OOI RCA Axial Seamount BOTPT Nano bottom-pressure float64 development

## Outcome

Accepted `ooi_rca_axial_botpt_nano_bottom_pressure_f64`: 20 Hz absolute seafloor bottom pressure, in psia, from the Paroscientific Nano-Resolution quartz pressure sensor of the OOI Bottom Pressure and Tilt instrument BOTPTA301. The instrument sits in the central caldera of Axial Seamount, Regional Cabled Array site RS03CCAL-MJ03F, about 1520 m deep.

This is the first seafloor geodetic bottom-pressure family in the corpus and the first OOI family at 64 bits. The two earlier OOI recipes (VEL3D u8 and OPTAA u16) use the same raw-data host but different instruments, sites and quantities. The nearest material by type is the f64 tide-gauge water-level series (NOAA CO-OPS, NOAA tides, STOFS), so this counts as a new quantity in a known environmental time-series modality, not a new modality. Measured breadth (zlsim) is OK: the nearest family is `ncbi_assembly_genome_size` at distance 0.1013 with compression loss 0.62, and no tide family is nearby.

## Source and rights

- Source: OOI Raw Data Archive, <https://rawdata.oceanobservatories.org/files/RS03CCAL/MJ03F/BOTPTA301/>, anonymous HTTPS.
- Files: 22 daily port-agent logs `BOTPTA301_10.31.6.5_9338_YYYYMMDDT0000_UTC.dat`, 2,342,147,007 bytes in total. `sources.tsv` pins each file's size, nginx ETag and Last-Modified. `download.sh` checks the ETag before fetching, validates each file semantically and records a SHA-256 for each in `download_plan.tsv`. build and verify re-check those hashes.
- License: OOI Data Use Policy 1102-00010 v2-00 with User Terms and Conditions 1102-00020. Policy PDF sha256 `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`, re-fetched and matched by the judge.
  - Section 4.1 grants the right "to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy" OOI data.
  - Section 3 states that "all data produced as a consequence of the OOI infrastructure are considered OOI data", which covers these raw logs.
  - NSF/OOI acknowledgement is required.
  - These are the same terms as the accepted OOI VEL3D and OPTAA recipes.

## Shape and conversion

- **Natural record:** one complete raw daily log file, kept whole (not trimmed to the UTC day). At least 99.985% of each file's rows are dated on the file's own day. Selected days are at least two months apart, so no value appears in two samples.
- **Selection:** the 15th of every second month from 2021-02 to 2024-08 (22 targets). An ineligible target (not a full log opened at 00:00, under 100 MB, or not closed near midnight) is replaced by the next eligible day of the same month: 2022-02-17, 2022-06-18, 2023-08-17, 2023-12-16 and 2024-02-19. The window ends at 2024-08 because from 2024-09 the logger writes NANO,P at 1 Hz. 20 Hz files also exist before 2021 (102 MB daily files in 2018 and 2020); the 2021-02 start is a chosen bounded subset.
- **Conversion:** only strictly well-formed `NANO,P,YYYY/MM/DD HH:MM:SS.fff,PPPP.pppppp,T.ttt…` lines with 2200 ≤ p ≤ 2300 psia are kept. Field 4 is parsed with `float()` and written as `'<d'` in file order.
  - Not emitted: LILY and IRIS tilt lines, HEAT lines, NANO verify and clock-sync lines, timestamps, and the temperature column.
  - Nothing is imputed. Logger gaps are left as gaps.
- **Width:** the printed pressures have 10 significant digits at a 1e-6 psia step. float32 spacing at about 2253 is about 2.4e-4 psia, roughly half of the median 20 Hz step, so float64 is the narrowest IEEE float that keeps every printed value.

## Accepted output

- Samples: 22
- Values: 37,955,866
- Bytes: 303,646,928
- Values per sample: minimum 1,702,951 (2021-02-15), median 1,727,942.5, maximum 1,728,010
- Daily means: 2253.64–2253.96 psia. Daily sd: 0.58–1.29 psia (tides). Overall range: 2251.24–2255.66 psia.
- Distinct values per day: 1,009,116–1,295,802. A value repeats from one row to the next 0.055–0.075% of the time; the longest run of one value is 3.
- Gaps (any step other than 50 ms):
  - 2021-02, 2021-04 and 2021-06 have 116–249 per day, mostly about 5 s, at most 8.25 s.
  - Later days have 2–6, around the file rotation.
  - 2023-02-15 has one 356.9 s outage.
- Bad lines: one truncated NANO,P line on each of 2024-06-15 and 2024-08-15, skipped and counted. No out-of-range values and no non-increasing timestamps.

## Judge checks

- `gate.py` gives `gate PASS` with no warnings: values=37955866, bytes=303646928, samples=22, median 1727942.5, widths [64].
- I ran `verify.sh` myself: `verify ok samples=22 values=37955866 bytes=303646928`, exit 0, 4m54s. It uses a separate integer micro-psia parser and compares every sample byte for byte. It also checks the index rows and min/max, the download SHA-256 values, the manifest totals, the scale and degeneracy.
- `build.sh` works only from local files: botpt.py reads the pinned downloads and checks their size and sha256. All network I/O is curl in `download.sh` and `discover.sh`. No credentials.
- Byte inspection with stdlib `array`/`struct` over all 22 samples:
  - one IEEE exponent (1034) everywhere, no NaN
  - every value on the 1e-6 grid
  - index min/max equal to the stored doubles
  - delta statistics consistent with 20 Hz tidal plus noise signal
- Raw cross-check on 2023-02-15:
  - Tag counts: NANO,P 1,720,811 (equal to the sample's value count), LILY 86,039, IRIS 79,019, HEAT 31,470, plus one `NANO,*` clock-sync echo.
  - 2000 random positions printed with `%.6f` match the source text exactly.
- `ingest_stats.json` confirms the gap, coverage and malformed-line counts the builder reported.
- Rights: I fetched the policy PDF, its hash matched, and I extracted the section 3 and section 4.1 text with stdlib.
- Novelty:
  - `novelty.py --url/--terms`: same-host OOI recipes only, for different instruments.
  - `--type`/`--instrument`: no matches.
  - `--archive ooi_rawdata`: OPTAA only.
  - Vocabulary shows water_level, met-station pressure and ocean CTD, but no seafloor bottom pressure.
  - Downstream le-u64 has only the Seattle CO-OPS water level in this area.
  - zlsim measured breadth OK.
- A listing probe showed that 20 Hz daily files also exist in 2018 and 2020. The manifest's "(20 Hz era)" parenthetical describes the window loosely; the realized scope matches what the recipe claims.
