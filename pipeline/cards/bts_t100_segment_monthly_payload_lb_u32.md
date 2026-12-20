# BTS TranStats Air Carrier Statistics T-100 Segment (All Carriers, US Government Work): Monthly Available Payload in Whole Pounds per Carrier x Origin-Destination Segment x Aircraft Type, One Data Year per Sample (1990-2025), UInt32

- Candidate id: `bts_t100_segment_monthly_payload_lb_u32`
- Width: uint32
- Quantity: Available aircraft payload capacity in pounds (PAYLOAD) for all departures performed on one non-stop segment by one carrier and aircraft type in one month, as reported on Form 41 Schedule T-100
- Source: https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45
- Resources: https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45, https://www.transtats.bts.gov/Fields.asp?gnoyr_VQ=FMG
- License: Public domain (US Government work, 17 U.S.C. 105)
- License evidence: https://www.law.cornell.edu/uscode/text/17/105
- License quote: Copyright protection under this title is not available for any work of the United States Government. (BTS/USDOT TranStats data; the same licence basis was accepted for bts_ontime_airport_month_taxi_out_minutes_u8.)
- Natural record: One TranStats data year (cboYear=YYYY, cboPeriod=All, cboGeography=All) of the T_T100_SEGMENT_ALL_CARRIER table, PAYLOAD column. Rows are sorted deterministically by requested keys (YEAR, MONTH, UNIQUE_CARRIER, ORIGIN, DEST, AIRCRAFT_TYPE) because the form's output order is not guaranteed.
- Estimated samples: 36
- Estimated primary values: 13,000,000
- Estimated download bytes: 120,000,000
- Estimated primary bytes: 52,000,000
- Decode path: curl GET the form page and keep the cookie jar; extract __VIEWSTATE, __VIEWSTATEGENERATOR and __EVENTVALIDATION; curl POST the urlencoded form with PAYLOAD=on plus sort-key checkboxes, cboYear, cboPeriod=All, cboGeography=All, chkDownloadZip=on, btnDownload=Download. The response is an application/zip with T_T100_SEGMENT_ALL_CARRIER.csv. In Python use zipfile and csv; values are formatted like '49760.00', so assert a .00 suffix and convert with int() to uint32 via array('I').
- Novelty kind: new_quantity
- Measurement type: airline_segment_payload_capacity
- Instrument line: US DOT Form 41 Schedule T-100 carrier traffic and capacity reports (segment, monthly)
- Archive collection: bts_transtats
- Novelty evidence: novelty.py --terms T-100 T100 payload TranStats: the only TranStats recipes are bts_ontime_airport_month_taxi_out_minutes_u8 (PREZIP on-time files, a different table) and fhwa_hpms (a text mention). No T-100, payload or airline-capacity family exists locally or downstream. grep of attempts/pipeline for t100/db1b found nothing. There is no airline traffic or capacity measurement type in the vocabulary.
- Homogeneity: One quantity (available payload, pounds, integer), one reporting system (Form 41 T-100 segment), one unit. Samples are whole data years. PASSENGERS is excluded because it stays inside u16. FREIGHT (pounds; 54% zeros, max 40M) could be a second series but is optional; keep PAYLOAD as the single primary.
- Risks: Download goes through an ASP.NET form postback (viewstate plus cookies), not a static URL. The form layout or field names could change, and the server may rate-limit, so space requests. BTS revises recent years, so pin a sha256 per year. 1990s years have fewer carriers and rows. Values are products of per-aircraft payload and departures, which is a motif-rich lattice; Strict v2 could still match it to another heavy-tailed u32 count family such as FGIS lot weight or HMLR prices.
- Probe evidence: 2026-12-20: GET form page -> 200, 151,787 bytes, with checkbox fields PAYLOAD, SEATS, PASSENGERS, FREIGHT, MAIL, DEPARTURES_PERFORMED and years 1990-2026. POST for cboYear=2019 with PAYLOAD, PASSENGERS, FREIGHT, MONTH -> 200 application/zip, 2,417,067 bytes (T_T100_SEGMENT_ALL_CARRIER_20261220_134824.zip). The CSV had 487,923 rows. PAYLOAD: 0 non-integers, 775 zeros, max 44,286,000, 335,128 values (69%) above 65535, 258 above 2^24; top values 49760, 2400, 43400, 13500.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_103452_319528.jsonl`).
