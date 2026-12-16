# DVSA/DfT Anonymised MOT Tests and Results (Great Britain, OGL v3.0): Per-Test Recorded Vehicle Odometer Reading (test_mileage), One Test Day per Sample from the Yearly test_result_YYYY.txt.gz Files, UInt32

- Candidate id: `dvsa_mot_test_odometer_mileage_u32`
- Width: uint32
- Quantity: Odometer reading recorded by the MOT tester at each periodic roadworthiness test (test_mileage field), as a native integer. The range is 0 to 999,999. In the first 3M rows of 2010, 51.3% of values exceed 65535 and only 0.13% are multiples of 1000, so the integers are dense and genuinely use 17-20 bits. Vehicle age and fleet mix give it a broad, skewed distribution.
- Source: https://www.data.gov.uk/dataset/e3939ef8-30c7-4ca8-9c7c-ad9475cc9b2f/anonymised_mot_test
- Resources: https://data.dft.gov.uk/anonymised-mot-test/test_data/test_result_2010.txt.gz, https://data.dft.gov.uk/anonymised-mot-test/test_data/test_result_2016.txt.gz, https://data.dft.gov.uk/anonymised-mot-test/test_data/mot-testing-data-user-guide-v5.1.odt
- License: Open Government Licence v3.0
- License evidence: https://www.data.gov.uk/dataset/e3939ef8-30c7-4ca8-9c7c-ad9475cc9b2f/anonymised_mot_test
- License quote: Licence: UK Open Government Licence (OGL) ... Open Government Licence v3.0, except where otherwise stated. © Crown copyright
- Natural record: One test day: rows in test_result_YYYY.txt.gz are ordered by test_date, and Jan 2010 had about 85k tests per day. Each sample is that day's test_mileage values in file order, giving about 300-365 samples per year.
- Estimated samples: 730
- Estimated primary values: 60,000,000
- Estimated download bytes: 1,600,000,000
- Estimated primary bytes: 240,000,000
- Decode path: curl the gzip text file, then gzip.open in Python with pipe-separated columns, using the header test_id|vehicle_id|test_date|test_class_id|test_type|test_result|test_mileage|postcode_area|make|model|colour|fuel_type|cylinder_capacity|first_use_date. Field index 6 is an integer, or empty, which means missing and is dropped and counted. Group rows by test_date (index 2) into one sample per day and pack with struct '<I'. Pure stdlib. Do NOT use the 2017+ zips: the 2023 zip member test_result.csv uses compression method 9 (Deflate64), which Python zipfile and zlib cannot decode.
- Novelty kind: new_modality
- Measurement type: vehicle_odometer_reading
- Instrument line: DVSA MOT periodic roadworthiness test (tester-recorded odometer)
- Archive collection: dvsa_anonymised_mot
- Novelty evidence: novelty.py --terms 'price paid' 'land registry' odometer mileage: no matches in any layer, local or downstream. --type vehicle_odometer_reading --archive dvsa_anonymised_mot: 0 and 0. A grep of datasets/, the registry and the ledger for dvsa/anonymised-mot found nothing. The vocabulary's vehicle_telemetry, vehicle_axle_load and traffic_counts are different processes. No odometer or lifetime-distance quantity exists.
- Homogeneity: One field, one inspection process and one year file, grouped only by test day. The recommendation is to take one or two whole years (e.g. 2010 and 2016) rather than mixing schema eras. Test classes (4 = cars/light vans, 7 = goods vehicles, 1/2 = motorcycles) share the same quantity. If the judge wants tighter homogeneity, the builder can keep test_class_id 4 only, which is the large majority.
- Risks: (1) data.dft.gov.uk ignores Range requests and answers HEAD with 405 and no Content-Length, so curl -C - cannot resume and download.sh must restart on failure. Sizes: test_result_2010.txt.gz = 1,018,342,757 bytes (observed); 2016 is at least 544 MB. (2) The pre-2017 schema has no unit field, so a minority of readings may be in km, and placeholders such as 0 and 999999 exist; document them and do not filter them away silently. (3) The 2017+ files sit on the DVSA S3 bucket (Range OK) but are Deflate64 zips, which need tooling, so stay on the 2005-2016 gz files. (4) The data is anonymised, and vehicle_id/postcode_area must not be emitted. (5) Values look dense: about 17 bits of entropy in 32, compressing maybe 1.5-2x. That is a distinct regime from smooth floats, but the gate result is unproven.
- Probe evidence: data.gov.uk CKAN package_search lists the yearly test_result_2005..2016.txt.gz and dft_test_result_2017..2023.zip, license_id uk-ogl. DVSA S3 HEAD: dft_test_result_2023.zip is 1,192,881,905 bytes (Accept-Ranges); its central directory shows a single member test_result.csv, method 9, 3,661,104,239 bytes uncompressed. The probe of test_result_2010.txt.gz could not be range-limited because the server ignores Range: the whole 1.02 GB file arrived in scratch, was used for stats and was then deleted. First 3M rows: 2,964,763 mileage values, 35,237 empty, 51.34% > 65535, max 999,999, 35 distinct dates, so the file is date-ordered.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_090322_592159.jsonl`).
