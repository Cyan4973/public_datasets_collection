# DWD CDC sub-daily wind force (Beaufort) uint8 development

## Outcome

Accepted `dwd_cdc_subdaily_wind_force_beaufort_u8`. It is built from the quality-controlled `historical/` annual version of DWD CDC's sub-daily `wind` product; all zips are dated 2026-06-11.

Each sample is one German climate station's **wind force on the Beaufort scale** (`FK_TER`, "Terminwerte der Windstaerke", unit Bft):

| Bft | meaning |
|---|---|
| 0 | calm |
| 1 | light air |
| 2 | light breeze |
| 3 | gentle breeze |
| 4 | moderate breeze |
| 5 | fresh breeze |
| 6 | strong breeze |
| 7 | near gale |
| 8 | gale |
| 9 | strong gale |
| 10 | storm |
| 11 | violent storm |
| 12 | hurricane force |

Values are taken at three climate terms per day and kept in native time order.

This is new content on the existing station-meteorology modality, read from a well-used portal:
- The accepted DWD CDC 8-bit siblings read other product directories: oktas, ww, cloud genus, sunshine, state of ground, snow depth, the WBI fire index, frost depth and soil moisture.
- None of them uses `subdaily/wind`.
- The only other 8-bit station wind family is `noaa_asos_1min_pg1_wind_speed_u8`, a 1-minute anemometer speed in knots. Strict v2 does not place it near this family.

## Source and rights

- **Source:** <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/subdaily/wind/historical/>
- **Listing of 2026-12-24:** 1,147 `terminwerte_FK_*_hist.zip`, 180,206,829 B.
  - All are pinned by name and exact size in `scripts/pinned_files.tsv`, and all are downloaded.
  - A listing drift stops `download.sh` unless `ALLOW_LISTING_DRIFT=1`.
  - `recent/` is not used.
- **Validation:** `download.sh` checks, for every zip:
  - the zip CRCs;
  - that there is one product member and one parameter-metadata member;
  - the product header;
  - the FK_TER unit (`Bft`);
  - the station id of every row;
  - the FK_TER alphabet (0..12 or -999).

  It then writes a sha256 inventory, because DWD publishes no checksums.
- **License:** CC BY 4.0, stated in the CDC `Terms_of_use.txt` (sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`, "Status: May 2024"). It is backed by dwd.de/copyright, which covers DWD's freely accessible location-referenced weather and climate information. Attribute Deutscher Wetterdienst.

## Shape and conversion

- **Natural record:** one station's `produkt_fk_termin_*.txt`, latin-1 and `;`-separated: `STATIONS_ID;MESS_DATUM;QN_4;DK_TER;FK_TER;eor`. One zip per station; stations are never merged.
- **Selection rule, applied to every station** (`scripts/fk.py`):
  - Keep rows with `MESS_DATUM >= 1936010100`. Before about 1905 whole station-years carry only even Beaufort numbers, a coarser historical scale.
  - The row's date must fall in exactly one FK_TER period of `Metadaten_Parameter_fk_termin_<id>.txt` whose Datenquelle is one of these two:
    - the DWD Klimaroutine following the BAK observer instructions (942 period lines; hours 07/14/21);
    - the post-2001-04-01 Klimaroutine generated from SYNOP reports (550 lines; hours 06/12/18 UTC).
  - Dropped and counted:
    - eMD periods (165 lines);
    - KLIDADIGI re-keyed periods (232 lines, mixed term hours);
    - Säkularstation periods (2 lines);
    - undocumented dates;
    - off-term rows;
    - `-999`.
- **Values:** FK_TER 0..12 is written unchanged as one uint8. There is no remap, scaling or fill. Any other value, a wrong station id or a non-increasing timestamp stops the build.
- **Station filter:** at least 1,000 kept values and at least 3 distinct values.
- **Not filtered:** QN_4 is the quality-control level, not a method, so it is not used for selection. DK_TER (direction) is not emitted because its rose resolution varies by station.

## Accepted output

- **Stations:** 1,147 scanned, **1,045** kept. The other 102 are thin; 93 of them have no rows left after selection.
- **Primary values:** **35,930,901** (35,930,901 bytes, uint8).
- **Values per sample:** min 1,005, median 28,471, max 98,605.
- **Row accounting** (47,573,188 product rows):

  | rows | count |
  |---|---|
  | kept, BAK | 27,905,377 |
  | kept, SYNOP-derived | 8,028,940 |
  | dropped: before 1936 | 3,667,757 |
  | dropped: eMD | 3,723,311 |
  | dropped: KLIDADIGI | 3,532,376 |
  | dropped: Säkularstation | 92,041 |
  | dropped: outside documented periods | 461,566 |
  | dropped: off-term | 586 |
  | dropped: missing (-999) | 161,234 |

- **Stations by era:** 932 have BAK rows and 546 have SYNOP-derived rows.
- **QN_4 of kept rows:**
  - BAK: QN5 15.48 M, QN10 12.18 M, QN1 0.24 M, QN3 3.5 k.
  - SYNOP-derived: QN10 4.02 M, QN9 2.77 M, QN3 1.04 M, QN1 0.19 M.
- **Histogram:**

  | Bft | count |
  |---|---|
  | 0 | 3,449,973 |
  | 1 | 10,072,241 |
  | 2 | 10,139,880 |
  | 3 | 7,053,032 |
  | 4 | 3,263,720 |
  | 5 | 1,290,236 |
  | 6 | 459,264 |
  | 7 | 140,023 |
  | 8 | 47,711 |
  | 9 | 10,996 |
  | 10 | 3,019 |
  | 11 | 587 |
  | 12 | 219 |

- **Value shares:** the most common value is 28.2% of the family. The highest share of a single value at one station is 84.2% (station 19580).
- **Strict v2 (driver):** verdict **OK**; best ratio 3.40 (top op `zl.sparse_num`); production gap +0.5%; mode share 0.341.
  - Nearest family: ATLAS `pixel_hits_u8`, fdist 0.132 / d_bf 0.18 / c_top3 0.19.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/dwd_cdc_subdaily_wind_force_beaufort_u8` gives PASS with no warnings.
- **verify.sh:** run by the judge; OK in 59 s. It is an independent csv-module re-derivation of all 1,045 samples, compared on bytes, sha256, index min/max/distinct counts and manifest totals.
- **Download provenance:** the log shows `zips_present=1147 zip_bytes=180206829` and `semantic_validation=ok`. `plan.tsv` equals the pin in name and size, and the inventory has 1,147 rows. No credential strings appear in any script.
- **Bytes against source:** the raw rows of station 01380 from 1941-01-01 have FK_TER `1,3,3,5,5,3,5,4,4,5,4,4`, identical to the sample's first 12 bytes. DK_TER is not leaked.
- **Plausibility:** across 10 random stations, Brocken (summit) averages 5.31 Bft, Ebrach 1.28, Mannheim 1.99. Entropy is 1.6-3.0 bits, lag-1 autocorrelation 0.26-0.73, and lag-3 (daily) autocorrelation 0.31-0.47.
- **Homogeneity, by the judge's own re-parse of all zips:**
  - The BAK odd-value share per decade is 0.514-0.540 from the 1930s to the 1990s and 0.498 in the 2000s. No coarse-scale era remains after 1936.
  - Station-years with at least 300 values and an odd share below 0.10: 17 of 33,240, at a handful of stations. 05498 in 1978-83 is the extreme. These are observer habits, not a scale regime.
  - The 2001 SYNOP-derived step shifts the mean from about 1.9-2.0 to 2.36-2.55 Bft, and calms fall to 0.5% in the 2020s. It is the same parameter, unit and lattice, the README documents it, and the accepted state-of-ground recipe applies the same rule.
  - Datenquelle classification left no "other" class.
- **Duplicates:** no duplicate sha256. A content-defined 48-gram scan found 22 station pairs with identical source-published runs of 200+ values, totalling 17,725 values (0.049%). This is negligible.
- **Rights:** the judge read the downloaded `Terms_of_use.txt` (hash matches) and dwd.de/copyright; both state CC BY 4.0.
- **Novelty:** `novelty.py --terms` matched only unrelated Beaufort Sea recipes. `--type/--instrument/--archive` returned 0/0/0. `novelty.py --url` crashed on an unrelated recipe's URL (tool bug), so the judge grepped manifests instead: no other recipe references `subdaily/wind` or FK_TER.
- **Correction to the builder's summary:** the builder reported ATLAS SCT (fdist 0.166 / d_bf 0.038 / c_top3 0.052) as outside the c_top3 threshold, but it is inside. Only fdist keeps SCT from clone status. The driver's measured verdict stands.
