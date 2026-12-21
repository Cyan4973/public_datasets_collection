# Digitraffic TMS raw per-vehicle time-gap uint32 development

## Outcome

Accepted `digitraffic_tms_lamraw_vehicle_time_gap_ms_u32`. It holds the per-vehicle same-lane time gaps (integer ms) recorded by Fintraffic's road traffic measurement stations (TMS, Finnish "LAM"), with one uint32 sequence per station-day raw result file.

The family differs from the accepted `digitraffic_rata_train_gps_speed_u8`, which uses a different service (rail GPS dumps on rata.digitraffic.fi) and a different quantity. It also differs from the rejected `digitraffic_tms_lamraw_vehicle_speed_u8`, which used field 12 (speed, 7 bits) of the same file type, was a byte clone of a PacBio pulse-width family, and is not in the corpus. This recipe emits field 15, a heavy-tailed gap process spanning 0..2^26 ms.

## Source and rights

- Source: `https://tie.digitraffic.fi/api/tms/v1/history/raw/lamraw_<tms>_24_<doy>.csv`
- Selection: 240 files, 60 stations x 4 Wednesdays of 2024 (doy 73, 164, 255, 346)
- Download size: 463,923,565 bytes
- Pinning: size, single-part S3 ETag (MD5) and Last-Modified of every file, in `sources.tsv`
- License: CC BY 4.0. https://www.digitraffic.fi/en/terms-of-service/ says "Fintraffic's open data is licensed under the Creative Commons 4.0 By license". This is the same evidence as the accepted rata recipe.
- Credit line: "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY", with a modification notice in the manifest and README.

The stations were chosen deterministically by `scripts/select_sources.py`. A station had to have all four files, none of them modified more than 30 days after measurement, and its smallest file had to be at least 600,000 bytes. Loggers within 250 m of a better-ranked station were removed, which left 201 eligible stations. The 60 kept stations are evenly spaced over the size ranking, from Ring I Helsinki (~125k vehicles/day) to regional roads (~11k vehicles/day).

## Shape and conversion

Each natural record is one station-day CSV (semicolon-separated, 16 fields, no header). A sample holds field 15 ("time interval (technical)") of every valid vehicle, in file (passing) order, with lanes and directions interleaved as recorded. Values are written unchanged as uint32 little-endian.

Field 15 is not documented beyond its label. It was identified empirically: it equals the same-lane timestamp difference minus the vehicle's own occupancy time (length/speed) for 99.999% of kept rows, while raw headway matches 0%. It is therefore the rear-to-front gap.

Rows that are dropped:

- Faulty rows (provider flag): 56,709.
- Per-lane first-vehicle sentinels, which carry Unix epoch ms (2^32 or more) and are checked against the file's day window: 1,061.
- The 99999 undefined-gap code: 44,255. 99.968% of these rows have a negative computed gap.

Structural violations are fatal: a wrong field count, a station/year/day mismatch, a time that is invalid or goes backwards, or a lane, direction or class out of range.

## Accepted output

- Source rows: 8,304,225
- Primary samples: 240 (60 stations x 4 dates)
- Primary values: 8,202,200
- Primary bytes: 32,808,800
- Minimum sample: 9,932 values (lamraw_165_24_164, a logger outage until about 18:20, kept as recorded)
- Median sample: 27,534 values
- Maximum sample: 126,219 values
- Values above 65,535: 1.99% overall; per sample 0.36%..9.56% (median 2.19%), and every sample has some
- Maximum value: 66,071,852 ms
- Bit lengths 10-14 hold 86% of values
- Aggregate decoded SHA-256 (index order): `53a237f93588a2bb23bdded218dafb85f6af548721a9b44ce13e2a55187b060f`
- Strict v2: OK. Nearest family is `boem_ogora_completion_monthly_gas_volume_u32` (fdist 0.29, d_bf 16%, c_top3 19%), with best_bf 2.20 and gap_pct +0.34.

## Judge checks

- `gate.py`: PASS, no warnings. The gate reports a median of 27,450 because it averages the two middle counts, (27,366 + 27,534) / 2; verify takes the upper one.
- I re-ran `verify.sh` myself: ok, relation_share 0.99999, negative_share 0.99968, 240 distinct hashes.
- `build.sh` reads only local downloads. The download log records check-download ok for 240 files and 463,923,565 bytes.
- An independent split-based parser (`/tmp/autocollect/<id>/rederive.py`) reproduced lamraw_146_24_164, lamraw_1437_24_346 and lamraw_1239_24_73 exactly.
- `relation.py`, written independently, ran on 4 files (busy, quiet, near-unused-lane and 99999-heavy). The relation matched on 99.991-100% of rows, every kept value had a same-lane predecessor, and raw headway matched 0%. Of the 99999 rows, 99.4-100% had a negative computed gap.
- The provider documents field 7 as "1/100 s", but the data holds ms (max 990/999); the relation result confirms the ms reading.
- Bytes: struct decode of 9 samples. Values sit on a 1 ms lattice (uniform mod-10 residues) with a heavy tail. Byte 2 is nonzero in 0.45-9.5% of values; byte 3 is used only by the outage-day gaps. The largest mode share is 0.39% and the fewest distinct values is 5,795. 99999 is the only spike code.
- Rights: I opened the Digitraffic terms page myself; it gives CC BY 4.0 for Fintraffic open data with no exceptions. The scripts hold no credentials and the data contains nothing personal.
- Novelty: `novelty.py --url` crashed on an unrelated corpus URL (tool bug). Terms and breadth keys show no tie.digitraffic.fi recipe, no per-vehicle gap or headway family, and no downstream match. The related 32-bit duration families were in the Strict v2 pool, and none is a clone.
