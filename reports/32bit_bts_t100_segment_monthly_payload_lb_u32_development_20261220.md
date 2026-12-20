# BTS T-100 Segment monthly payload uint32 development

## Outcome

Accepted `bts_t100_segment_monthly_payload_lb_u32`. The source is the BTS TranStats "Air Carrier Statistics (Form 41 Traffic) - All Carriers" table T-100 Segment (All Carriers) (`T_T100_SEGMENT_ALL_CARRIER`), data years 1990-2025.

This family is distinct from the accepted `bts_ontime_airport_month_taxi_out_minutes_u8`, which takes per-departure taxi-out minutes from the Reporting Carrier On-Time Performance PREZIP files. This recipe keeps the carrier-reported monthly available payload capacity, in pounds, of every non-stop segment flown by a U.S. carrier. Neither the local nor the downstream corpus has another airline traffic or capacity quantity.

## Source and rights

- Source: TranStats form `DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45`, one anonymous ASP.NET postback per data year (cboYear=YYYY, cboPeriod=All, cboGeography=All), asking for 10 columns: YEAR, MONTH, UNIQUE_CARRIER, ORIGIN, DEST, AIRCRAFT_TYPE, AIRCRAFT_CONFIG, CLASS, DATA_SOURCE, PAYLOAD.
- Downloaded: 36 zips, 90,709,310 bytes (2026-12-20).
- Pinning: an order-independent canonical sha256 per year (sorted rows in fixed column order), recorded in `resources.tsv` for all 36 years. A mismatch is fatal unless `T100_ALLOW_REVISION=1`.
- License: US Government work, public domain (17 U.S.C. 105(a): "Copyright protection under this title is not available for any work of the United States Government"). The portal and license basis are the same as for the accepted on-time recipe.
- Safety: the rows are carrier operating statistics (carrier code, airports, aircraft type, pounds). There is no personal data.

## Shape and conversion

- Natural record: one data year of the T-100 Segment table, giving one sample per year.
- Rows kept:
  - Only U.S.-carrier rows (DATA_SOURCE `DU`/`IU`), in every year.
  - Foreign-carrier PAYLOAD is a 0 placeholder for every row in 1990-1996 and partly in 1997, and holds real values from 1998. The uniform U.S.-only scope avoids a year-dependent placeholder regime.
- Conversion: PAYLOAD (`<digits>.00`) is parsed to an integer and written unchanged as uint32 little-endian.
- Non-integer anomaly: one 2002 row (`22132.50`, 6C WLK-OTZ, September) is dropped and counted. A year with more than max(25, 0.01% of rows) such rows is fatal.
- Order: rows are sorted by (UNIQUE_CARRIER, ORIGIN, DEST, AIRCRAFT_TYPE, AIRCRAFT_CONFIG, CLASS, DATA_SOURCE, MONTH, PAYLOAD). This keeps each segment's months contiguous.
- Values are per-aircraft capacity times departures performed, for example multiples of 1,300 lb for bush aircraft and 49,760 lb for narrow-bodies.
- Known source characteristics, kept as reported:
  - 2002 adds small certificated and commuter carriers (283k to 427k source rows).
  - In 2000-2002 some small carriers file sub-monthly rows that are exact duplicates within the requested columns: 2.0%, 4.8% and 15.0% of U.S. rows, the 2002 ones all in January-June from H6, KS and GV.
  - The 2002 maximum of 92,093,842 lb (ZW DEN-PSC, a CRJ) is an implausible value, but it is a source value.

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `payload_lb_u32` (uint32 LE) |
| Samples | 36 (data years 1990-2025) |
| Primary values | 12,603,269 |
| Primary bytes | 50,413,076 |
| Smallest sample | 195,286 values (1991) |
| Median sample | 397,593.5 values (gate) |
| Largest sample | 517,739 values (2025) |
| Distinct values per year | 40,202 to 138,882 |
| Top value share per year | at most 3.26% (2002) |
| Values above 65,535 | 48.6% (2002) to 80.4% (1995) |
| Maximum | 92,093,842 (2002); 69,249,600 (2025) |
| Aggregate decoded SHA-256 (year order) | `6e932723b48f6b2f0a6f6df8cee89f5b1233e7880f37e442795b59cb2d06c9e1` |

Strict v2 verdict: OK.
- best_bf 2.82, top op `zl.sparse_num`.
- Nearest family: `azure_functions_blob2020_blob_bytes_u32` (fdist 0.2547, d_bf 0.38, c_top3 0.43), not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Reproducibility:** I ran `verify.sh` myself and it passes in 54 s. It re-derives all 36 samples byte for byte through an independent splitter and struct path, and checks the index fields, the ledger shas, the manifest totals and the degeneracy floors.
- **Pins and build:** the `resources.tsv` pins equal the ledger canonical shas for all 36 years. `build.sh` reads only the local zips.
- **Bytes:** I unpacked 7 years with `struct` and looked at percentiles, log2 histograms, top values, the first runs, zero counts and adjacent repeats. Value ranges and the capacity lattice match the claimed quantity. The 4th byte is used only rarely, but most values exceed 16 bits, so 32-bit is the honest native width. All 36 sample hashes are distinct.
- **Source rows:**
  - The repeated opening run in 1990 is the MIA-SDQ and SDQ-MIA directions of one segment.
  - Foreign-carrier zeros cover all rows in 1990-1996 and none from 1998, which justifies the uniform U.S. scope.
  - Exact duplicates, counted per year, are confined to small carriers in 2000-2002.
- **Rights:** I fetched the text of 17 U.S.C. 105(a). A BTS-hosted license sentence was not retrievable, as in the on-time precedent.
- **Novelty:** term search and type/instrument/archive search find no T-100, payload or airline-capacity family locally or downstream. The downstream `bts_*` u16 families come from the on-time table. The `novelty.py --url` mode crashed on an unrelated recipe URL, so I grepped manifests for `transtats` manually.
