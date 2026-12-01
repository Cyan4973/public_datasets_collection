# IMOS ATF acoustic-tag sensor ADC codes uint8 development

## Outcome

Accepted `imos_atf_acoustic_tag_pressure_adc_u8` from the static IMOS Animal Tracking Facility release, Australian Animal Acoustic Telemetry Database 2007-2017 (doi:10.4225/69/5979810a7dd6f; data paper Hoenner et al. 2018, *Scientific Data* 5:170206).

Animals carry Vemco/Innovasea 69 kHz coded acoustic transmitters, mostly reef and bull sharks on the Great Barrier Reef and the NSW coast, plus crocodiles and estuarine fish. Each sensor tag measures depth (pressure) or water temperature, quantises it on board to an 8-bit code, and sends that code in every ping. Fixed VR2W receivers log the pings. This is the first acoustic-telemetry, animal-depth or animal-temperature material in the corpus (`new_source`). The nearest existing animal-borne families are Movebank e-obs acceleration (u16) and Lotek collar activity (u8).

The first judge pass asked for one repair. The `Detection_QC` filter admitted QC 2 ("likely valid"), which let in four A69-1105 temperature deployments that were code collisions with other projects' tags (for example, Shoalhaven Australian Bass heard only in Sydney Harbour, with implied water below 5 °C). The repair keeps only `Detection_QC == 1` ("valid"), and those deployments now keep no rows.

## Source and rights

- Source: public anonymous S3 bucket `imos-data`, prefix `IMOS/AATAMS/acoustic_tagging/` (3,779 objects, 5.81 GB at pin time)
- Fetched: `AA_README.txt` (641 B, MD5 pinned), `TagMetadata.txt` (974,366 B, MD5 and SHA-256 pinned) and 316 per-tag detection CSVs (511,024,950 B, size and S3 ETag pinned in `scripts/files.tsv`)
- License: CC BY 4.0, plus the required IMOS acknowledgement (attribution only)

The DOI's AODN GeoNetwork record `0ede6b3d-8635-472f-b91c-56a758b4e091` states "Creative Commons Attribution 4.0 International License". It adds the otherConstraint "Any users of IMOS data are required to clearly acknowledge the source of the material derived from IMOS ...". It also links `data.aodn.org.au/?prefix=IMOS/AATAMS/acoustic_tagging/`, the exact object set fetched. `download.sh` re-checks those strings and the DOI on every run.

The release is labelled "superseded by ongoing collection". The static DOI release stays hosted unchanged. There are no protected or embargoed rows. Positions are never emitted.

## Shape and conversion

Each natural record is one transmitter deployment `(transmitter_id, tag_id, release_id)`. A sample is that transmitter's `sensor_value` codes (`sensor_unit == "ADC"`, integer 0..255), in source detection order, stored unchanged as uint8.

Selection comes from TagMetadata, with two series that are never mixed:

- `pressure_adc_u8`: PRESSURE, slope 0.3032 m/code (`0.303` rounding included); depth m = 0.3032 x code - 1.2129
- `temperature_adc_u8`: TEMPERATURE, slope 0.1569 °C/code; °C = 0.1569 x code + 0 or -5 (two sensor-range variants on one lattice)

Dual-sensor tags have one CSV per tag that interleaves both siblings' detections. Files are found by `(tag_id, release_id)` and rows are filtered on the selected transmitter: 26 pressure and 2 temperature deployments are read from a sibling's file.

Rows are dropped for:
- a non-ADC unit
- a non-integer or >255 value
- `Detection_QC != 1`
- an exact `(timestamp, value)` repeat (one ping logged twice)

Nothing is filled. Deployments with fewer than 1,000 kept values are dropped.

## Accepted output

| series | samples kept / selected | values (= bytes) | min / median / max values |
|---|---|---|---|
| `pressure_adc_u8` | 122 / 184 | 3,041,532 | 1,013 / 10,962.5 / 202,863 |
| `temperature_adc_u8` | 57 / 152 | 696,021 | 1,004 / 4,162 / 136,276 |

- Total primary: 179 samples, 3,737,553 bytes; overall median 7,987 values
- Drops: all for fewer than 1,000 kept values (pressure 62 = 12 empty + 50 short; temperature 95 = 46 empty + 49 short). The dropped deployments hold only 16,422 and 16,646 values.
- Rows dropped within kept samples: `Detection_QC != 1` 5,041 pressure and 15,683 temperature; exact repeats 741 pressure and 4,133 temperature
- Kept pressure: V16 71 / V16AP 51. Projects: Heron Island 54, Townsville Reefs 51, NSW DPI Coastal Sharks 14, Gulf St Vincent 2, One Tree Island 1.
- Kept temperature: intercept 0 for 43 and -5 for 14; V16 43 / V13 14. Projects: Wenlock River 23, NSW DPI CEFT 14, Scott Reef 11, NSW DPI Coastal Sharks 9.
- Breadth (driver zlsim): OK. Temperature is novel (nearest GoldenCheetah cadence u8, distance 0.0998). Pressure is redundant with NCEI ionosonde foF2 u8 (distance 0.0228, loss 0.25%) and is kept alongside the novel series per precedent.

## Judge checks

- `python3 tools/autocollect/gate.py staging/imos_atf_acoustic_tag_pressure_adc_u8`: PASS, no warnings.
- `bash staging/imos_atf_acoustic_tag_pressure_adc_u8/verify.sh`: "verify ok" in 8 s. Its independent split-based parser re-derives every byte and the manifest totals.
- Repair: `KEEP_QC = ("1",)` in the build and `f[16] != "1"` in verify. The self-test drops the QC=2 row (value 36) and asserts `rows_qc_rejected == 3`. The totals equal the first judge's simulation.
- Third-parser spot check (`csv.DictReader`, QC 1, de-duplication): 4 random samples match the stored bytes exactly. `ingest_stats.json` drop and counter claims recomputed and confirmed.
- Byte statistics:
  - Pressure: H0 6.70, delta H 5.18, p1/p50/p99 = 5/47/136; implied depth -1.2 to 52 m, plausible per species and site.
  - Temperature: H0 6.76, delta H 1.07, 85% zero deltas; implied 7.7-32 °C, plausible for the NSW estuaries and the tropical arrays.
  - No implausible (collision) tags remain. All 179 sha256 values are unique.
- Stuck sensors: bull sharks A69-9002-1465, -1481 and -1477 (NSW DPI) read code 0 for nearly every detection from late 2015/2016, and never before (per-month counts). That is a late-life sensor failure, about 5,700 values or 0.19% of pressure. These are genuine QC-valid broadcast codes, kept as natural records. The README describes only 1465. That minor documentation gap was not worth a repair. The highest mode share is 0.514, and the driver raised no fill warnings.
- Rights: opened the local GeoNetwork XML and AA_README myself (CC BY 4.0 string, acknowledgement constraint, acoustic_tagging link, DOI line). Scripts contain no credentials; the only "token" is the S3 listing continuation token in the documentation-only `discover.sh`.
- Novelty: `novelty.py --url` on the acoustic_tagging prefix and on the AATAMS/IMOS/acoustic-telemetry/Vemco/biologging/dive terms matches only this recipe. The type/instrument/archive check gives 0/0/0.
