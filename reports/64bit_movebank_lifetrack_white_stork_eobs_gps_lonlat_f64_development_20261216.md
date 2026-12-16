# Movebank LifeTrack White Stork e-obs GPS lon/lat float64 development

## Outcome

Accepted `movebank_lifetrack_white_stork_eobs_gps_lonlat_f64`. It holds the GPS fix positions of free-ranging white storks (*Ciconia ciconia*) tagged as nestlings in Bavaria between 2014 and 2023 with e-obs solar GPS-acceleration tags. Each deployment's track is emitted as two separate native float64 series, longitude and latitude.

This family differs from the accepted Movebank recipes. Those hold geolocator light levels (u8), wet counts (u8), collar activity (u8), e-obs accelerometer ADC codes (u16) and dive depth (i16). Each comes from different bitstreams and measures a different quantity. Within `trajectory_positions` at 64 bits, the corpus already holds vessel (`noaa_dcdb_csb_vessel_track_lonlat_f64`), bike-trip, vehicle, car-pose and camera-pose trajectories. These animal migration tracks are therefore new content in a known modality, not a new modality. Strict v2 measured them as novel (OK).

## Source and rights

- Source: Movebank Data Repository package 10255/move.1686: Fiedler W, Leppelsack E, Leppelsack H, Stahl T, Wieding O, Wikelski M. 2024. Data from: Study "LifeTrack White Stork Bavaria" (2014-2023). doi:10.5441/001/1.v1cs4nn0_2 (version 2), issued 2024-01-17.
- Resource: `LifeTrack White Stork Bavaria_2014-2023-gps.csv.zip` (bitstream f308f190-7496-413d-9771-2c79f5e5eb35).
  - Compressed size: 196,267,588 bytes.
  - Published MD5: `45adf2ec7b0d89e168ae39c02d8fd655`.
  - SHA-256: `887071231fc23cf5a138e17206f404bd44bc529ac5bf65d77be70a031d119305`.
  - Member CRC32 and size: 0x51B5E5E4, 1,319,748,482 bytes.
- License: CC0 1.0.
  - DSpace `dc.rights` is "CC0 1.0 Universal", with `dc.rights.uri` set to the CC0 deed.
  - README.txt, under Terms of Use, says: "This data file is licensed by the Creative Commons Zero (CC0 1.0) license."
  - check-meta re-checks both on every download and build.
- The five accelerometer zips (1.8 GB) are not downloaded.

## Shape and conversion

Each natural record is one deployment, keyed by (tag-local-identifier, individual-local-identifier). Two tags were reused on a second bird in a later year. A sample is the deployment's whole visible GPS track, sorted by (timestamp, event-id), with no sharding, resampling or gap filling.

The CSV is streamed from the zip and never extracted, and the pinned 31-column header is asserted. Rows are kept when all of the following hold:

- sensor `gps`, with the study and taxon checked on every row;
- `visible == true`;
- `eobs:status` is A or empty;
- both coordinates are non-empty;
- the position is not (0,0).

Each coordinate token must match the 1e-7 decimal lattice and print back to itself from the double. The 126 Java `Double.toString` exponent tokens for |x| < 1e-3 (longitudes next to Greenwich) are accepted only when their exact expansion has at most 7 decimals. Values are written as little-endian IEEE-754 doubles, with longitude and latitude in separate paired files.

Fix cadence follows the tag's solar-charge-adaptive schedule:

- 1 Hz bursts: 8 deployments, mostly 2020 tags, are dominated by them and hold 2.20M of the 5.09M fixes.
- 5-min fixes: most other deployments.
- 15-min fixes: the 2023 tags.
- Hourly fixes: a few low-battery deployments.

The cadence is documented in the manifest and in per-sample step quantiles in the index.

## Accepted output

- GPS rows parsed: 5,150,218. Kept: 5,089,383.
- Rows dropped:
  - `visible=false`: 36,778
  - empty coordinates: 23,784
  - non-A status: 273
  - null island, malformed rows, duplicate timestamps: 0
- Deployments: 67 seen, 66 included. Tag 3025 is excluded with 941 fixes.
- Primary series: `eobs_gps_location_long_f64`, `eobs_gps_location_lat_f64`.
- Samples: 66 per series, 132 in total.
- Values: 5,088,442 per series, 10,176,884 in total.
- Bytes: 40,707,536 per series, 81,415,072 in total.
- Fixes per deployment: min 1,145, median 17,462, max 804,170.
- 7-decimal token share per deployment: 0.891 to 0.923. No coarse or mixed lattice was found.

## Judge checks

- **Gate.** `tools/autocollect/gate.py` passed with no warnings.
- **Verify.** `verify.sh` re-run by the judge exits 0. Its independent parse (hand-parsed zip64 directory, raw zlib with CRC check, exact int/10^k conversion, Hinnant dates) matches build's row counters, and all 132 sample files are byte-identical.
- **Bytes.** Six deployments decoded with `struct`, covering the 1 Hz, 300 s, 900 s and 3600 s cadences.
  - Zero values off the 1e-7 lattice.
  - Ranges are realistic: nests near 10.6-11.6 E and 48.5-50 N, migrations to Iberia, the Sahel and East Africa (down to -8.3 S).
  - Zero-step share is at most 3%, and the per-sample mode share is at most 0.0028.
  - Longitude crosses Greenwich, so its top byte varies across 64/192/63/191.
- **Width.** Across 1.34M values from 22 files, only 17 survive a float32 round trip (0.0013%), so float64 is the honest width. This contrasts with the rejected GDP drifter recipe.
- **Stationary runs.** Runs within 100 m of the first or last fix total 0.56% of all fixes. Tracks begin at real nest sites: sibling chicks share a nest, and some nests are reused across years.
- **Cadence.** A full CSV scan shows the 1 Hz rows carry the same eobs:status A, type-of-fix 3 and decoder versions as the 5-min rows. Cadence also varies inside deployments (tag 3948 has 45.6% of steps at 60 s or less). This is one sensor process with a varying duty cycle, so the recipe is not split.
- **Empty-status rows.** The 48,775 kept empty-status rows (for example all of tag 3018) lie on the same lattice.
- **Rights.** CC0 was confirmed directly in the downloaded item.json and README.txt.
- **Novelty.** `novelty.py` (URL, terms, type, instrument, archive) finds no animal-GPS family locally, in the registry or downstream.
- **Strict v2.** Verdict OK.
  - Longitude: nearest fdist 0.162, d_bf 7.9%, gap -3.82%.
  - Latitude: nearest fdist 0.151, d_bf 9.6%, gap -8.18%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.
- **Cosmetic nits, not blocking.**
  - The manifest's missing_value_policy says exponent-form tokens are fatal, but they are accepted on the lattice, as deterministic_notes and the code say.
  - The safety notes say bird nicknames appear only in index metadata, but they also appear in sample file names.
  - The build log prints the upper-middle median (17,946).
