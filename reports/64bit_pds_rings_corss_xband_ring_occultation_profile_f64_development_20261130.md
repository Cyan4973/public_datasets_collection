# Cassini RSS X-band ring occultation profiles (CORSS_8001 TAU_01KM) float64 development

## Outcome

`pds_rings_corss_xband_ring_occultation_profile_f64` is accepted after one metadata-only repair cycle. The cycle fixed three things: the phase-shift semantics, the stated median, and the citation.

This is the first planetary-ring radio occultation family in the corpus. Each sample is one diffraction-reconstructed radial profile of Saturn's rings from Cassini Radio Science at X band (3.5574 cm). The profiles have 1 km resolution and are sampled every 0.25 km of ring radius.

The only related local family is `jpl_gnssro_cosmic1_l1b_excess_phase_f64`, which is GPS excess phase through Earth's atmosphere in metres. That is a different quantity, so the novelty is labelled `new_quantity`. zlsim breadth verdict: OK.

## Source and rights

- **Source:** NASA PDS Rings Node, volume `CORSS_8001` (version 2, 2018), data set `CO-SR-RSS-4/5-OCC-V2.0`. Files are fetched individually over anonymous HTTPS from `pds-rings.seti.org/holdings/volumes/CORSS_8xxx/CORSS_8001/`.
- **Pinning:**
  - `CORSS_8001_md5.txt`: 325,301 bytes, MD5 `90979846f0c00f16c53e40a82666c210`.
  - `index.tab`, `index.lbl` and `aareadme.txt` are pinned by that list.
  - Each of the 50 tables is pinned by size (ROWS × 180) and by its MD5 from the list.
  - Download size: 2,302,139,879 bytes (50 tables, 100 labels, evidence files).
- **License:** `LicenseRef-NASA-SMD-Open-Data`. This is the same basis and host as the accepted `nasa_pds_voyager_iss_saturn_raw_u8` and `nasa_pds_cassini_iss_nac_lut8_raw_u8` recipes.
  - The pinned `aareadme.txt` has no copyright notice or use restriction.
  - Its section 5 gives the recommended citation, used verbatim: "Marouf, E., CASSINI ORBITER SATURN RSS RING RADIO OCCULTATIONS 2.0, CO-SR-RSS-4/5-OCC-V2.0, NASA Planetary Data System, 2018."

## Shape and conversion

- **Natural record:** one `*_TAU_01KM.TAB`, i.e. one occultation (one Rev, one direction, one DSN station). It is a PDS3 fixed-width ASCII table with 180-byte CRLF records and 13 columns.
- **Selection:**
  - Candidates are the 100 X-band TAU_01KM products in `index.tab`.
  - Products with the same Rev and direction whose ring-event time intervals overlap (transitively) are one event.
  - Per event, the product with the highest `HIGHEST_DETECTABLE_OPACITY` is kept; ties go to more rows, then the lower station number.
  - Result: 50 events (25 ingress, 25 egress, 29 Revs, Rev007 2005-123 to Rev137 2010-245). The other 50 products are simultaneous duplicate-station recordings.
- **Primary series:** two, each one native float64 sample per event in ring-radius order:
  - column 8 `PHASE SHIFT` (F12.6, degrees);
  - column 7 `NORMAL OPTICAL DEPTH` (E14.6, dimensionless).
- **Decode:** each value is parsed once with `float()` and written as little-endian IEEE-754 binary64.
- **Excluded columns:**
  - `NORMALIZED SIGNAL POWER`, a deterministic transform of tau;
  - radius, geometry and event times, kept only as index metadata.
- **Width:**
  - Phase needs float64: float32 changes 9,672,112 of 12,774,568 rows (75.7%).
  - Tau is nearly float32-exact, but 1,260 rows (0.0099%) would change. float64 is the smallest lossless IEEE width, and every mantissa bit is used.
- **Value behaviour (documented in the manifest and README):**
  - The phase is referenced to the spacecraft's UltraStable Oscillator, so it drifts slowly and wraps through (-180, 180]. It is smooth where the signal is detected and noise where tau exceeds the per-row threshold.
  - Tau goes slightly negative in gaps and is noise above the threshold (18.8% of rows). These rows are kept as archived.
  - There are no fill or sentinel values.

## Accepted output

| series | samples | values | bytes |
| --- | --- | --- | --- |
| `phase_shift_deg_f64` | 50 | 12,774,568 | 102,196,544 |
| `normal_optical_depth_f64` | 50 | 12,774,568 | 102,196,544 |

- Total: 100 samples, 25,549,136 values, 204,393,088 bytes.
- Per sample: minimum 101,725 values, median 284,666, maximum 291,999.
- Tau range: -0.07508102 to 9.243222. Phase range: -179.99998 to 179.999994.
- The most frequent value in any sample covers at most 0.004% of its rows.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings, and `verify.sh` OK when run by me.
  - verify re-slices every record at the label byte offsets, independently of `build.py`, and byte-compares against the samples.
  - It also re-checks the MD5s, the selection partition, the index min/max/sha256 and the manifest totals.
  - `build.sh` uses local files only, and the scripts contain no credentials.
- **Bytes:**
  - Raw TAB records match the stored doubles exactly.
  - Exact-float32 values are 0-18 per sample, and the low 32 bits are almost never zero.
  - Distinct values make up ≥99% of rows in every sample I inspected.
- **Repaired phase claims, re-measured on every row of all 50 tables** (the builder and the previous judge sampled every 7th row):
  - |phase| < 20° on 0.1103 of rows where tau is below half the threshold.
  - Median adjacent step where the signal is detected: 0.304°.
  - Median adjacent step in noise: 23.3°.
  - All three agree with the stated 11.0%, 0.30° and 22.6°. The README's per-event free-space range "about 0.08-0.24°" is slightly narrow (I measured 0.06-0.40 with a >137,500 km cut), but it is qualified with "about".
- **Duplication:** six same-grid ingress/egress pairs show tau correlation 0.91-0.96, mean absolute difference 0.13-0.18, 0-1 identical values, and uncorrelated phase. They are independent observations of the same rings, not duplicates.
- **Rights:** I read section 5 of the pinned `aareadme.txt` and the NASA SMD information-policy page myself.
- **Novelty:** `novelty.py` with the URL, the terms, `--type`, `--instrument`, `--archive` and `--vocabulary` finds no ring-occultation or optical-depth family locally or downstream.
- **Breadth (zlsim):** OK. Phase nearest 0.0523 (rMD17 coordinates, loss 0.074); tau nearest 0.0739 (GWOSC H1 strain, loss 0.54); no fill warnings.
