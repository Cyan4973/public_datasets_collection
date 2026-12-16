# NOAA NDBC DART Deep-Ocean Tsunameter Historical Archive (101 stations, 2003-2025): Bottom-Pressure-Recorder Water-Column Height at 15-Minute Standard Cadence (T=1 records) per Station-Year, Exact 1 mm Fixed-Point as Int32

- Candidate id: `ndbc_dart_bpr_water_column_height_mm_i32`
- Width: int32
- Quantity: Water-column height above the DART bottom pressure recorder (seafloor pressure converted to metres of seawater), published as metres with exactly 3 decimals (1 mm lattice). Typical values are 1,500,000 to 5,900,000 mm: the abyssal depth plus ocean tides of ±1-2 m, mm-level noise, level steps when a buoy is redeployed, and tsunami or seismic transients.
- Source: https://www.ndbc.noaa.gov/data/historical/dart/
- Resources: https://www.ndbc.noaa.gov/data/historical/dart/, https://www.ndbc.noaa.gov/data/historical/dart/21413t2015.txt.gz, https://www.ndbc.noaa.gov/dart/dart.shtml
- License: U.S. Government Public Domain (NOAA/NWS)
- License evidence: https://www.weather.gov/disclaimer
- License quote: The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose so long as you do not: 1) claim it is your own ... 2) use it in a manner that implies an endorsement or affiliation with NOAA/NWS
- Natural record: One NDBC DART historical file <station>t<year>.txt.gz, i.e. one station-year of the BPR record, keeping only T=1 (15-minute standard-mode) rows in file order. T=2 (1-minute) and T=3 (15-second) event-mode rows are a different cadence and are excluded, so the series stays homogeneous.
- Estimated samples: 1,100
- Estimated primary values: 28,000,000
- Estimated download bytes: 144,000,000
- Estimated primary bytes: 112,000,000
- Decode path: gzip.open(...) then text lines. Skip the '#' header lines. Fields are YY MM DD hh mm ss T HEIGHT. Keep rows with T=='1'. Parse HEIGHT exactly as an integer in mm by stripping the decimal point after checking for exactly 3 decimals (no float round trip). Drop the documented missing sentinel (9999.000 or similar) and record the drop count. Pack as little-endian int32 with struct/array.
- Novelty kind: new_source
- Measurement type: seafloor_bottom_pressure
- Instrument line: NOAA DART II / DART 4G tsunameter bottom pressure recorder (Paroscientific quartz pressure sensor), NDBC deep-ocean network
- Archive collection: noaa_ndbc_dart_historical
- Novelty evidence: novelty.py --url on the dart/ path only matched the sibling NDBC stdmet and swden recipes, which are other products at 64 bits. No DART or tsunameter recipe, registry row, ledger row or downstream family exists. The measurement_type seafloor_bottom_pressure has one family, ooi_rca_axial_botpt_nano_bottom_pressure_f64 (Axial Seamount, 20 Hz psia, f64, 64-bit only), so nothing exists at 32 bits and nothing from a different network or deep-ocean basin. The archive_collection noaa_ndbc_dart is unused.
- Homogeneity: One quantity (water-column height in mm), one instrument line (DART II/4G Paroscientific BPR), one cadence (15-min T=1 rows only), one series. Station depths differ (offsets of 1.5-5.9 km) but the signal regime is the same everywhere: tides plus noise plus rare transients.
- Risks: (1) Strict v2: a very smooth tidal fixed-point i32 with deltas of about ±20 mm on a roughly 5.8e6 offset may land near other smooth i32 families (LOLA radius along track, Terrarium elevation, NWM streamflow), although periodic tidal structure differs from random-walk topography. (2) The exact missing-value sentinel and any duplicate timestamps need checking in the builder's bounded inspection. (3) A few files may contain mostly event-mode rows and leave short T=1 series, so the builder should apply a minimum of about 1,000 values per sample. (4) The ndbc.noaa.gov disclaimer page returned 403 to curl, so the license evidence is the NWS-wide public-domain statement on weather.gov (NDBC is an NWS office), matching the precedent in the accepted NDBC recipes.
- Probe evidence: 2026-12-16: the directory listing returned HTTP 200 with 1,175 *.txt.gz station-year files for 101 stations (2003-2025), summing to about 143.8 MB gz from the listing sizes. A range GET of the first 3 KB of 21413t2015.txt.gz decompressed to '#YY MM DD hh mm ss T HEIGHT' with rows like '2015 01 01 00 00 00 1 5823.585' at 15-minute steps and mm-level variation (5823.585 -> 5823.318 over 6 h of tide). weather.gov/disclaimer returned 200 with the public-domain quote.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_065844_851919.jsonl`).
