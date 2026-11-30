# Backblaze Drive Stats Daily SMART Snapshots: Native Integer HDD Internal Temperature (SMART 194 raw, °C) Across the Whole Data-Centre Fleet in Pod/Slot Order, Monthly Snapshot Days 2016-2025, UInt8

- Candidate id: `backblaze_drivestats_hdd_temperature_u8`
- Width: uint8
- Quantity: Hard-disk-drive internal temperature in degrees Celsius (SMART attribute 194 raw), one reading per operational drive per daily snapshot (observed 15-55 °C)
- Source: https://www.backblaze.com/cloud-storage/resources/hard-drive-test-data
- Resources: https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q1_2024.zip, https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q1_2016.zip, https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q3_2020.zip, https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/data_Q2_2025.zip
- License: Backblaze Drive Stats open data terms (attribution required; any use including commercial derivative works; no resale of the raw data)
- License evidence: https://www.backblaze.com/cloud-storage/resources/hard-drive-test-data
- License quote: The Drive Stats dataset is open source and available for you to download below, all we ask is is the following: Cite Backblaze as the source if you use the data, Accept that you are solely responsible for how you use the data, You may sell derivative works based on the data, but You can not sell the data itself to anyone; it is free.
- Natural record: One daily fleet snapshot CSV (data_QN_YYYY/YYYY-MM-DD.csv; one row per drive, rows grouped by datacenter/pod/slot), column smart_194_raw: 70k (2016) to about 300k (2024-25) temperatures per snapshot. Use one snapshot day per month to avoid near-duplicate consecutive days.
- Estimated samples: 120
- Estimated primary values: 21,000,000
- Estimated download bytes: 950,000,000
- Estimated primary bytes: 21,000,000
- Decode path: download.sh: per quarter zip, curl a range of the last 64 KB, then a stdlib Python parse of the EOCD and central directory (no zip64; 186 entries in Q1 2024) for the wanted day members' local-header offsets and sizes. curl -r each member (3-11 MB compressed) and verify CRC32 after inflate. build: stdlib zlib raw-deflate (wbits -15) and the csv module; locate smart_194_raw by header name. Drop blanks and values outside 1..100 (packed vendor raws), record the drop counts, and emit uint8 in file row order.
- Novelty kind: new_modality
- Measurement type: storage_drive_smart_telemetry
- Instrument line: backblaze_storage_pod_hdd_smart
- Archive collection: backblaze_drive_stats
- Novelty evidence: novelty.py --url https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data/ found no URL matches. Terms backblaze / 'hard drive' / SMART hit nothing relevant. --type storage_drive_smart_telemetry has 0 members. The nearest type, machine_condition_telemetry, holds only the UCI hydraulic rig f32 and MetroPT-3 digital states u8. This is the canonical predictive-maintenance fleet dataset, absent from the corpus.
- Homogeneity: One quantity (°C), one integer lattice, one collection process (Backblaze daily smartctl), one fleet. Rows with packed vendor raws (>100) are excluded, not rescaled. One snapshot per month keeps samples distinct as the fleet turns over from 2016 to 2025.
- Risks: (1) Custom license with a 'cannot sell the data itself' clause. It is permissive for use and derivatives (commercial derivative works explicitly allowed) but not a standard CC/ODC license. (2) Narrow-range noisy integers may land near a smooth u8 family (USCRN RH, Fitbit HR, ASOS temperature) in zlsim; spatial pod/slot ordering with step changes may separate it. (3) The zip-member range fetch needs a small stdlib central-directory parser. (4) Only 1 of about 190 columns is kept; member-level ranges hold download near 1 GB. (5) The 2013-2015 yearly zips use a different layout, so skip them.
- Probe evidence: HEAD: data_Q1_2024.zip 1,006,502,769 B, data_Q2_2025.zip 1,067,562,257 B, data_Q1_2016.zip 270,281,914 B, data_Q3_2020.zip 809,739,697 B, all Accept-Ranges: bytes; the landing page lists 45 zips. A range GET of the last 64 KB of Q1 2024 parsed the EOCD: 186 entries, central directory at 1,006,482,233, member 2024-01-13.csv 10,921,945 B compressed / 105,382,999 B raw. A range GET of the first 800 KB of one member inflated to 15.7k rows of a 193-column header (date, serial_number, model, ..., pod_id, pod_slot_num, smart_N_normalized/raw). smart_194_raw: 0 blanks, min 15, max 55, mode 26; rows ordered by pod_id.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_152831_358386.jsonl`).
