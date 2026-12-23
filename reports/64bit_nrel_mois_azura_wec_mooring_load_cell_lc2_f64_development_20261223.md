# NREL MOIS Azura WEC mooring load cell LC2 float64 development

## Outcome

Accepted `nrel_mois_azura_wec_mooring_load_cell_lc2_f64`. The recipe collects mooring-line tension from load cell LC2 (LCM Systems S/N 25688) on the half-scale Northwest Energy Innovations Azura wave energy converter (WEC) at the US Navy Wave Energy Test Site (WETS, 30 m berth, Kaneohe Bay, Oahu). The NREL Modular Ocean Instrumentation System (MOIS) logged it at 50 Hz as NI TDMS float64.

This is the first WEC mooring-tension family in the corpus and the first use of the DOE Marine Energy Data Lake MOIS tree. The closest existing material is unrelated:
- load-cell families at other widths and for other material: NHTSA barrier force (f32) and the PhysioNet HX711 finger load cell (i32);
- the rejected UNH TDP crossflow thrust (f64, idle load cells, a different MHKDR submission).

## Source and rights

- Source: the DOE Marine Energy Data Lake, AWS Open Data bucket `marine-energy-data`, prefix `mois/<year>/<month>/loadcell/`. It is fetched over anonymous HTTPS and is not requester-pays.
- Selection: 130 hourly files pinned in `sources.tsv` by key, size and S3 ETag (single-part upload, so ETag = MD5). SHA-256 is recorded at download.
- Download: 936,084,381 bytes.
- License: CC BY 4.0.
  - The JSON-LD of MHKDR submission 146 ("NREL MOIS Data for NWEI Azura") says `"license": "https://creativecommons.org/licenses/by/4.0/"`. The submission links "the Full MOIS Azura dataset including 2015, 2016, and 2018 data in AWS S3" (prefix `mois/`).
  - Documentation submission 52 (DOI 10.15473/1245827) has the same license.
  - The awslabs open-data-registry entry for the bucket says "Creative Commons Attribution 4.0 United States License" and lists `arn:aws:s3:::marine-energy-data/mois/`.

## Shape and conversion

**File layout.** Each natural record is one hourly LoadCell TDMS file. It has two TDMS 4713 segments:
- a metadata-only segment;
- a segment with interleaved raw data: 180,000 rows of five little-endian float64 values `[Timestamp, LC1, LC2, LC3, LC4]` (`NI_ArrayColumn` 0..4).

A pure-stdlib reader enforces this exact layout and the exact file size.

**Conversion.** One sample is the LC2 column, de-interleaved and written bit for bit: no rescaling, no offset removal, no resampling.

**Channels not emitted:**
- Timestamp: a regular 50 Hz axis.
- LC1 and LC3: stuck or at garbage offsets for much of the deployment.
- LC4: a statistically similar sibling line; LC2 is the one representative.

**Values.** Every value lies on one affine ADC lattice, `-0.028289670 + k * 0.088928741694` lbf. The units (lbf) are inferred from calibration sheet `LC2 #25688`, whose slope gives an ADC step within 0.2% of the observed step. The absolute zero carries an unknown tare offset: troughs go down to about -404 lbf. The README discloses this.

**Hour selection.** The pinned discover rule takes one hour per day, alternating 06 and 18 UTC with ±1 and ±2 h fallbacks. It screens each hour on three range-read windows. It excludes:
- the 2015-08-03 .. 2015-10-14 channel failure (off-lattice constants);
- calm 2015-11-17 .. 2016-01-09 hours dominated by the noise floor (the UNH precedent);
- the baseline drift from 2016-03-20 on;
- zero-filled and partial files.

The 161 passing days are thinned evenly to 130. The build re-applies a full-hour screen, and any failure is fatal: none occurred.

## Accepted output

- Primary series: `lc2_mooring_tension_lbf_f64`, float64 IEEE754, little-endian
- Samples: 130 (2015-06: 24, 07: 25, 08: 2, 10: 14, 11: 12; 2016-01: 17, 02: 21, 03: 15)
- Values per sample: 180,000 (3,600 s at 50 Hz)
- Primary values: 23,400,000
- Primary bytes: 187,200,000
- Hour means: 200.0 .. 626.7 lbf
- Per-hour sd: 137.3 .. 442.2 lbf
- Overall range: [-404.39, 3193.40] lbf
- Distinct values per hour: 8,484 .. 21,292
- Top-value share: at most 0.038%
- Lag-1 autocorrelation: 0.952 .. 0.997, with all 12 of 12 five-minute blocks at 0.85 or above in every sample
- Strict v2: OK
  - nearest family `empiar_relion_refine3d_particle_euler_angles_f64:angle_rot_f64`, fdist 0.277, d_bf 0.56, c_top3 0.85;
  - own best depth-3 ratio 5.53 via `zl.tokenize_numeric_sorted`;
  - production gap +0.69%;
  - no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself. It exits 0 in 38 s and reports 130 samples and 187,200,000 bytes. It is independent of the build module: it uses its own fixed-layout decoder and checks MD5/ETag, SHA-256, sample bytes against the TDMS column, every statistic, duplicates and the manifest counts.
- **build.sh:** reads only `.data/downloads`.
- **Bytes:**
  - I decoded 7 samples spread over the deployment with `struct`. All are finite, none is float32-exact, the exponents are 1028–1033, and all values sit on the single lattice. The lattice constants are identical in all 130 index rows.
  - The autocorrelation shows wave-period oscillation (negative at 2–3 s, positive again at 5–6 s), so this is real dynamic loading, not a noise floor.
  - I independently re-extracted LC2 from the raw TDMS for 2 files: byte-equal. The first timestamps match the file-name hour, and each record spans 3599.98 s.
- **Rights:** I opened MHKDR submissions 146 and 52 (CC BY 4.0 JSON-LD; 146 links the full 2015/2016/2018 `mois/` tree) and the AWS registry YAML (CC BY 4.0 for the bucket). There are no credentials in the scripts and no personal data.
- **Novelty:**
  - `novelty.py --url` crashes on a corpus URL ("Invalid IPv6 URL"), so I grepped `datasets/` and the staging manifests for `marine-energy-data`, `mhkdr.openei` and `azura`: no matches.
  - The `--terms` run finds only load-cell or mooring families at other widths or for other material.
  - The `--type`/`--instrument`/`--archive` runs return 0/0/0.
- **Minor discrepancies (non-blocking):** the builder's summary quoted per-hour lag-1 of 0.954–0.986 and 9,000–17,500 distinct values. The realized index gives 0.952–0.997 and 8,484–21,292. The manifest makes neither claim, and its stated hour-mean, sd and range figures match the index.
