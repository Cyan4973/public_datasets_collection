# MRO Radio Science DSN ODF two-way Doppler int32 development

## Outcome

Accepted `nasa_pds_mro_rss_odf_two_way_doppler_i32`. It holds the native int32 two-way coherent X-band Doppler observable of the Mars Reconnaissance Orbiter (MRO), as archived in DSN TRK-2-18 Orbit Data Files (ODF) in the MRO Radio Science Mars gravity raw data archive (PDS Geosciences Node, `MRO-M-RSS-1-MAGR-V1.0`, volume `mrors_0xxx`, release 79).

The nearest existing family is `pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64`. It differs in mission, file format (TRK-2-34 TNF) and quantity (absolute received carrier frequency, float64). No DSN radiometric tracking family exists at 32 bits, locally or downstream. Novelty kind: `new_source`.

## Source and rights

- **Source:** <https://pds-geosciences.wustl.edu/mro/mro-m-rss-1-magr-v1/mrors_0xxx/odf/>.
  - Population: 3,554 ODF/label pairs (2006-242 .. 2017-117, 7,633,963,008 ODF bytes). ODFs stopped being a standard product on 2017-04-27 (`aareadme.txt`).
- **Selection:** the stems are sorted, the 16 ODFs under 360,000 bytes are dropped, and every 6th of the remaining 3,538 is kept. That gives 590 files: 1,319,060,736 ODF bytes plus 34,508,726 label bytes.
- **Pins:**
  - Each file is pinned by listing size and by its MD5 in the official volume manifest `mrors_0xxx_261202.md5` (6,260,324 bytes, MD5 `60ab7330d1673feef1eb7f21479e95f7`).
  - `download.sh` fetches that manifest and checks all 1,180 pinned MD5 lines against it.
- **License:** CC0 1.0. The NASA SMD science data license page (<https://science.data.nasa.gov/about/license>) says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - MRO is a NASA/JPL mission, and the ODFs are DSN products (PRODUCER_ID DSN).
  - The labels and `aareadme.txt` carry no restrictive notice.

## Shape and conversion

- **Record layout:** each ODF is a sequence of fixed 36-byte big-endian records. The Orbit Data Group is the record range `[^ODF3C_TABLE, P)`, where `P` is the next label pointer.
  - The header keys (109 before the group, 2030/3030/-1 after it) and FILE_RECORDS × 36 are checked.
  - The format id must be 2 on every record.
- **Keep rule:**
  - data type 12 (two-way Doppler, Hz);
  - downlink, uplink and exciter band all 2 (X);
  - validity 0;
  - compression time Item 21 = 100 (1.00 s);
  - transmitting station = receiving station;
  - Item 4 ≠ INT32_MIN (176 sentinel records in 64 files);
  - |Item 5| < 1e9.
- **Natural record:** one track = one ODF × receiving station (Item 7) × Doppler channel (Item 15), in stored time order. Time tags must be strictly increasing inside a track (fatal otherwise).
  - Parallel channels of one station duplicate the same epochs. Larger tracks take precedence, and the duplicate epochs are dropped from the smaller ones (18,290 records).
  - Tracks with fewer than 1,000 records are not emitted (7,877 records).
- **Conversion:** each stored value is the big-endian MSB_INTEGER source word with its bytes reversed. There is no arithmetic.
  - `odf_dt12_observable_integer_hz_i32` is Item 4, the integer part in Hz.
  - `odf_dt12_observable_fraction_1e9hz_i32` is Item 5, the fractional part × 1e9.
  - Both series are primary and record-aligned. The full observable is `Item4 + Item5 × 1e-9` Hz.

## Accepted output

- **Files:** 590 decoded; 7 of them emit no track.
- **Orbit records:** 36,151,168 in total, of which 23,678,076 survive the record filters.
  - Dropped by data type: 11 (one-way) 9,209,055; 13 (three-way) 3,246,382; 37 (range) 9,937; 51 and 52 (angles) 3,771 each.
- **Per series:** 1,855 samples, 23,651,909 values, 94,607,636 bytes.
- **Track length:** 1,000 (min), 12,146 (median), 72,762 (max) values.
- **Total primary:** 47,303,818 values and 189,215,272 bytes.
- **Stations:** 14. DSS-14/15/24/25/26 (Goldstone), 34/35/36/43/45 (Canberra), 54/55/63/65 (Madrid).
- **Tracks per year:**

  | Year | Tracks |
  |---|---|
  | 2006 | 44 |
  | 2007 | 169 |
  | 2008 | 190 |
  | 2009 | 185 |
  | 2010 | 179 |
  | 2011 | 156 |
  | 2012 | 157 |
  | 2013 | 177 |
  | 2014 | 180 |
  | 2015 | 174 |
  | 2016 | 181 |
  | 2017 | 63 |

- **Strict v2:** STRONG.
  - Integer part: best_bf 23.02, top op delta_int, gap -12.68%, nearest fdist 0.59.
  - Fraction part: best_bf 1.25, gap -15.79%, nearest fdist 0.063, with d_bf 0.33, so not a clone.
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate and verify:**
  - `gate.py` passes with no warnings.
  - I ran `verify.sh` myself: VERIFY OK, 590 files re-derived into 1,855 tracks with 23,651,909 values, byte-exact against the reversed source words, integer/fraction sign disagreement 0/23,651,124.
  - `build.sh` reads only the local `.data/downloads`.
- **Field decoding:** I checked every bit field `odf.py` and `verify.py` use against the label START_BIT/BITS definitions: Items 6-14 in word 5, Item 15 in word 6 bits 1-7, Item 21 in bits 21-42 of words 8-9. Data type 12 is "Two-way Doppler; Hertz" and band code 2 is X-band. All 23,678,252 data-type-12 records carry spacecraft ID 74 (MRO).
- **Integer-part bytes:**
  - On 1-s-contiguous triples (578k sampled), second differences are 0 for 49.0% and ±1 for 49.5%.
  - 55% of |values| exceed 32,767 and none exceed 2^20, so native int32 is honest: it needs about 21 bits.
  - Hourly 100 kHz resets with no time gap (e.g. 101,831 → -219 at 3,601-s spacing) coincide exactly with steps in the Items 18/19 reference frequency (X-band uplink, about 7.183 GHz). They are native ODF behaviour.
- **Glitch values:** 23 tracks contain rare loss-of-lock values, mostly at end of pass (3,823 values in total, extremes -318,002,257 and 737,382,225). They are flagged valid in the source and left unfiltered, as the missing-value policy states. The README and manifest phrase "within-track values span up to about ±1.7e6 Hz" describes the bulk (p90 per-track range 2.08e6), not these outliers.
- **Fraction-part bytes:** it uses the full ±1e9 range and its low decimal digits are uniform. The median |second difference| of the full observable is about 0.077 Hz, so only 3 to 4 of its roughly 31 bits are predictable. It is genuine, noise-dominated sub-Hz measurement, not proxy material. Strict v2 found it non-redundant.
- **Duplicates:**
  - There is no time overlap between same-station tracks from different files.
  - 15 same-file overlaps between channels cover different epochs, with 0 near-duplicates within ±1 s and 200 Hz.
  - All sha256 values are unique.
- **Rights:** I opened the NASA SMD license page myself and quoted the CC0 clause above. I grepped `aareadme.txt` and all labels for restrictive notices and found none. There are no credentials in any script.
- **Novelty:**
  - `novelty.py --terms` finds only the MAVEN TNF f64 family, plus SHARAD (an MRO radar instrument, a different archive and quantity). The downstream registry has only `rcv_carr_obs_twoway_xband_f64` (MAVEN).
  - `novelty.py --url` crashes ("Invalid IPv6 URL", a tool bug), so I checked URLs by grep: no other recipe uses `mrors_`, `MRO-M-RSS` or ODF.
