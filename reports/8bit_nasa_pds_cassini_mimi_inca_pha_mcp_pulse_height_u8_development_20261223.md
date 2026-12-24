# Cassini MIMI INCA PHA MCP pulse-height uint8 development

## Outcome

Accepted `nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8`. It is built from the Cassini MIMI Ion and Neutral Camera (INCA, JHU/APL) pulse-height-analysis (PHA) telemetry archived by NASA PDS PPI.

The recipe emits two primary uint8 series, one value per analysed time-of-flight event:
- `inca_pha_front_start_mcp_pulse_height_u8`: the encoded pulse height of the front (Start) microchannel plate.
- `inca_pha_rear_stop_mcp_pulse_height_u8`: the same for the rear (Stop) plate.

This is the first MIMI/INCA material in the corpus. Detector pulse heights already exist at 8 bits (`mast_fuse_fuv_ttag_raw_pha_u8`, `heasarc_rosat_pspcb_event_pha_u8`) and at 16 bits (`nasa_pds_lro_crater_pha_events_u16`, `imap_codice_hi_direct_event_ssd_energy_u16`, `nasa_pds_messenger_fips_pha_ion_tof_u16`). The novelty kind is therefore new content in a known modality, and Strict v2 confirms that the bytes are not redundant with any of these families.

## Source and rights

- Source: NASA PDS PPI, PDS4 bundle `cassini-mimi-inca-raw`, collection `data-pha` (`https://pds-ppi.igpp.ucla.edu/data/cassini-mimi-inca-raw/data-pha/`). This is the PDS4 migration of `CO-E/J/S/SW-MIMI-2-INCA-UNCALIB-V1.1` (doi:10.17189/1519597).
- Products: 60 daily `IPHA0_<yyyyddd>_0004.CSV` files plus their PDS4 `.xml` labels. They are pinned in `days.tsv` by CSV size, CSV MD5 (equal to the label's `md5_checksum`), sci record count and label sha256 (`days.tsv` sha256 `c67f394e55e4b0c188df56d8fd68391c8a06f94b6791ebb261aec9c6828be55c`).
- Download: 2,121,794,260 CSV bytes plus 1,870,729 label bytes.
- License: the NASA Science Data license (`https://science.data.nasa.gov/about/license`) makes data from NASA-led missions CC0 "unless the data file is marked with a restrictive notice or license", and states "There are no restrictions on the usage of these data." Cassini is NASA-led and MIMI is a NASA-funded investigation. None of the 60 labels and not the bundle `readme.txt` carry any licence, copyright or restriction wording. This is the same rights basis as the accepted Cassini CAPS, CIRS, VIMS, RPWS and ISS recipes.

## Shape and conversion

- **Natural record:** one daily PHA product, i.e. every pulse-height-analysed event of one UTC day.
- **Day selection:** the 60 days are evenly spaced over the 4,683 Saturn-tour products listed at >= 2.0 MB (`round(i*(n-1)/59)`), with a >= 10,000-record label check. Every slot's first-choice product passed.
- **File layout:** each CSV has a seven-row PDS4 Header object (the column-name row plus the valid_min, valid_max, min, max, mean and stdev summary rows), which is never emitted. It is followed by 22-field `"sci"` rows.
- **Conversion:** for each sci row, 0-based columns 16 (`Pulse_Height_Front`) and 17 (`Pulse_Height_Rear`) are parsed as decimal integers and written as one byte each, in stored order. Nothing is scaled, calibrated or remapped.
- **Validation:** the label defines both fields as ASCII_Integer with valid range 0..255. The parser checks the label field numbers and names, the header names at positions 16 and 17, 22 fields per row, sci-only data rows, the sci count against the label `records`, and the observed min/max against the file's own summary rows.
- **Excluded fields:** Time_of_Flight, Azimuth, Elevation and Mass_Range are different quantities and are not included.

## Accepted output

- Days: 60 (2004-183 .. 2017-252, 3-5 per year)
- Events per day: 62,600 minimum, 203,618 median, 761,743 maximum
- Front series: 60 samples, 15,406,362 values, 15,406,362 bytes
- Rear series: 60 samples, 15,406,362 values, 15,406,362 bytes
- Primary total: 120 samples, 30,812,724 values, 30,812,724 bytes
- Values: 0..63 in both series, 64 distinct values each. Series mode share is 0.300 (front) and 0.163 (rear).
- Download-to-kept ratio: about 69:1 (ASCII CSV; no leaner source exists)

Strict v2 (driver):

| series | verdict | best_bf | top op | nearest family | fdist | d_bf | c_top3 |
|---|---|---|---|---|---|---|---|
| front | OK | 2.96 | `zl.fse` | `tr_ood:avg_speed_mph_u8` | 0.208 | 0.014 | 0.34 |
| rear | OK | 2.19 | `zl.range_pack` | `hf_nvidia_qwen36_35b_a3b_nvfp4_e4m3_block_scales_u8` | 0.215 | 0.002 | 0.002 |

There are no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Caveats

- The onboard encoding is documented only as "encoded pulse height data". The codes are monotone and ADC-like: the rear plate piles up at the saturation code 63.
- Operating states are kept as recorded: Sensor_Bitrate 1-4 mixes, ENA/ion mode and Mass_Range 1/3.
- The realized coincidence fraction ranges from 4.9e-5 to 0.377: about 0.10-0.38 in 2004-05, below 1% from 2006 and around 1e-4 by 2015-17. The README's "about 0.05-2%" refers only to the scout's probed prefixes and understates this.
- Gradual MCP gain drift lowers the rear mean from about 8-12 (2004-05) to about 5-6 (2010-17). These are variations of one sensor and one code lattice, not separate regimes.

## Judge checks

- **gate.py:** re-ran `python3 tools/autocollect/gate.py staging/<id>`. PASS with no warnings: 30,812,724 values, 120 samples, median 203,618.
- **verify.sh:** re-ran `bash staging/<id>/verify.sh`. VERIFY OK (independent byte-level re-parse of all 60 CSVs, byte-exact against the samples). The index has 120 rows, matching 60 files in each series directory.
- **build path:** read `build.sh`, `build.py` and `inca_pha.py`. They read only local downloads, make no network calls and contain no credentials.
- **Bytes:** inspected all 120 samples with stdlib Python (per-day min, max, distinct, mode, mean, H0, lag-1 equality and code histograms).
  - Distributions have a consistent shape over 13 years: front mode 1-2, rear mode 3-4.
  - Codes missing on some late days are single-count tail gaps, not a lattice change.
  - No exact duplicate rows in 2004-270, 2008-201 or 2016-126.
- **Raw CSV:** looked at the header, the summary rows and the first sci rows of 2004-183. Per-(bitrate, coincidence, mass range) means on three days show only modest shifts within the same lattice.
- **Rights:** fetched the NASA Science Data license page, grepped all 60 labels for licence, copyright and restriction wording (none found), and probed the bundle listing and `readme.txt` (no restrictive notice).
- **Novelty:** ran `novelty.py --terms` (only unrelated substring hits), `--url` with the host path (no match) and `--type/--instrument/--archive` (same type only at 16 bits; no instrument or archive overlap). `novelty.py --url` crashes on `https://` URLs (ValueError "Invalid IPv6 URL"), a tool issue unrelated to this candidate.
