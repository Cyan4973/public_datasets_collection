# Movebank Data Repository (CC0): Red-Tailed Tropicbird Wildbyte Daily Diary Animal-Borne Tri-Axial Magnetometer Raw Field (X/Y/Z), Thermal-Soaring Study, per Deployment, Float32

- Candidate id: `movebank_tropicbird_dailydiary_magnetometer_f32`
- Width: float32
- Quantity: Raw tri-axial magnetic field (mag:magnetic-field-raw-x/y/z, tag units ~gauss, 6 significant digits) recorded at high rate (~13-38 Hz) by Wildbyte Daily Diary tags taped to free-flying Phaethon rubricauda. Heading, banking and wing-beat attitude changes of the bird modulate the Earth's field. Stored as float32 [n,3] per deployment.
- Source: https://datarepository.movebank.org/handle/10255/move.1605
- Resources: https://datarepository.movebank.org/server/api/core/items/21114ef4-73b2-4aaa-a38a-3db8b0f2c3d4?embed=bundles/bitstreams, https://datarepository.movebank.org/server/api/core/bitstreams/74858d78-ff20-400c-8701-efdaa4008030/content, https://datarepository.movebank.org/server/api/core/bitstreams/6a675896-88df-4bf3-a86c-ae711829fc43/content, https://datarepository.movebank.org/server/api/core/bitstreams/3c6c2e3e-ff47-4b5d-9c8b-cf310d67dfae/content, https://datarepository.movebank.org/server/api/core/bitstreams/85c970d0-1665-4f55-845e-e83978ccdae9/content
- License: CC0 1.0
- License evidence: https://datarepository.movebank.org/server/api/core/bitstreams/85c970d0-1665-4f55-845e-e83978ccdae9/content
- License quote: README.txt: 'This data file is licensed by the Creative Commons Zero (CC0 1.0) license. ... placing works in the public domain with as little legal restriction as possible.' DSpace item dc.rights = 'CC0 1.0 Universal'.
- Natural record: One Daily Diary deployment (individual-local-identifier / track-segment-id, e.g. Bird103 '103_1'): the full time-sorted magnetometer series of that deployment, as [n,3] float32.
- Estimated samples: 55
- Estimated primary values: 84,000,000
- Estimated download bytes: 626,300,000
- Estimated primary bytes: 336,000,000
- Decode path: curl the two mag zip bitstreams (323,076,139 B and 303,213,475 B; deflate method 8, one CSV member each, ~2.73 GB uncompressed per part). Python stdlib zipfile streams the CSV and csv.reader takes columns 3-5 (mag x/y/z) plus individual id and timestamp. Rows go to per-deployment temp files, are sorted by timestamp, and are written as struct '<fff'. The reference-data CSV pins deployments to tag-model 'Daily Diary'.
- Novelty kind: new_quantity
- Measurement type: animal_biologging_magnetometer
- Instrument line: wildbyte_daily_diary_tag
- Archive collection: movebank_data_repository
- Novelty evidence: novelty.py --url handle/10255/move.1605 only matches the archive path of the two accepted Movebank recipes. Those are a different study, quantity and width: greylag e-obs ACC u16 (move.996) and Lotek collar activity u8 (move.1095). --type animal_biologging_magnetometer: 0 members. Existing magnetometer families (EarthScope NIMS i32, USGS observatory f32, STEREO/GRACE-FO, MEG) are fixed or orbital geophysical sensors with slow drift, not body-mounted sensors rotating with animal attitude at tens of Hz. There is no animal-borne magnetometer at any width.
- Homogeneity: One study, one species, one tag model (55 Wildbyte Daily Diary deployments; the 56 TechnoSmArt GiPSy-5 GPS-only tags carry no magnetometer), one sensor, one unit and print precision. ACC and barometer files from the same study are deliberately excluded: they are other quantities, and ACC is already a local type.
- Risks: Download is ~626 MB of zips that expand to ~5.4 GB of CSV and must be streamed, not extracted. Rows must be grouped and time-sorted per deployment. The README says mag at 13 Hz, but timestamps step ~26 ms, so the builder should check for duplicated upsampled values and keep the native rows as published. Byte-gate risk is moderate: values are 6-significant-digit decimals stored in f32, possibly near IMU-like f32 families (uavsead actuator, LUMO acceleration). Rotation-driven ±1.7 oscillations with 3-axis coupling should differ from those. Both zip parts are needed to keep deployments whole.
- Probe evidence: DSpace item JSON (anonymous) lists the bitstreams with sizes. A 256 KB range GET of mag1of2 inflated to the CSV header 'event-id,visible,timestamp,mag:magnetic-field-raw-x,mag:magnetic-field-raw-y,mag:magnetic-field-raw-z,track-segment-id,...' with rows such as '2018-09-20 02:30:42.486,-1.61963,1.00854,-0.63501,"103_1","magnetometer","Phaethon rubricauda"'. The zip local header reports uncompressed 2,728,354,261 B. reference-data.csv: 111 rows, 55 'Wildbyte Technologies, Daily Diary, acc at40 Hz, mag at 13 Hz, bar at 4 Hz'. README CC0 text confirmed.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_185015_862859.jsonl`).
