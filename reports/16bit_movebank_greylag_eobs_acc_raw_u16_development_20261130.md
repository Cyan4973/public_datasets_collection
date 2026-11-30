# Movebank greylag goose e-obs raw accelerometer uint16: development report

## Outcome

Accepted `movebank_greylag_eobs_acc_raw_u16`. It holds the raw tri-axial accelerometer ADC codes of harness-mounted e-obs tags on hand-raised juvenile greylag geese (*Anser anser*), recorded while the geese flew behind a microlight aircraft in 2015.

This is new content in a modality the corpus already has. 16-bit tri-axial accelerometry is present in `zenodo_newcastle_geneactiv_wrist_accel_i16`, `bosch_cnc_milling_ciss_vibration_i16` and `zenodo_accelerometer_pcm16`. This family is the first animal-borne biologging source. Its codes are unsigned offset-binary 12-bit values: X and Y centre near 2048, and Z is offset about 500 codes by gravity. It is sampled at 12 Hz with flapping-flight wingbeats near Nyquist. The card's `new_modality` label was corrected to `new_content_same_modality`. Measured breadth is OK; the nearest family is `tumvie_prophesee_gen4_events_xy_u16` at distance 0.0864.

## Source and rights

- Package: Movebank Data Repository doi:10.5441/001/1.1n4d187p, "MPIAB training flights of juvenile greylag geese" (Movebank study 83912796), by Gatt, Quetting, Cheng and Wikelski (2019).
- License: CC0 1.0.
  - DSpace `dc.rights` = "CC0 1.0 Universal", and `dc.rights.uri` is the CC0 URI.
  - The package README.txt Terms of Use say "This data file is licensed by the Creative Commons Zero (CC0 1.0) license".
- `acc.csv`: 188,445,394 B, MD5 `351c0e9b3ab652ff5cef2b8afad86bc9`, SHA-256 `4e9389a08e9334d67971064b60c652db418f48809b9ad90f182b8980f13a8491`.
- `reference-data.csv` (39,945 B) and `README.txt` (17,543 B) are pinned the same way, by size, MD5 and SHA-256.
- `gps.csv` (bird locations) is never fetched. Access is anonymous HTTPS with no credentials.

## Shape and conversion

- **Sample:** each sample is one goose training-flight tag deployment from the reference CSV. An ACC row is assigned to a deployment when individual, tag and the deploy-on/off window all match. Windows of one tag never overlap; this is checked.
- **Values:** each row's 36 published codes (12 per axis, XYZ alternating, 12.0 Hz) are concatenated in (start-timestamp, event-id) order. They are written unchanged as little-endian uint16, with no calibration, offset removal, re-signing or Y-axis flip. All tags are >= 3381, so one axis convention applies.
- **Same-second pairs:** 179 pairs in kept deployments are distinct consecutive event-ids, and both bursts are kept. There are no byte-identical repeats.
- **Excluded deployments:** 7 calibration sessions and 3 deployments with the tag mounted on the microlight aircraft.
- **Excluded bursts:** 8,578 well-formed bursts at other rates, a different regime: 6,825 at 316.23 Hz, 1,686 at 100 Hz and 67 at 10 Hz. 4,790 of the 316.23 Hz bursts sit in kept deployments, mainly 16-17 July. The 12 Hz stream in those deployments is nearly unbroken, so the high-rate bursts ran alongside it rather than replacing it.
- **Gaps:** gaps between bursts are not filled. Across all samples there are 1,812 burst steps other than 1 s, and the count per sample is recorded in the index.

## Accepted output

- Reference deployments: 147 = 125 emitted + 7 calibration + 3 aircraft + 12 with zero 12 Hz bursts (tag failures).
- Rows: 422,161 = 413,583 valid at 12 Hz + 8,578 at other rates + 0 structurally invalid.
- Of the 12 Hz rows, 4,491 belong to aircraft deployments, leaving 409,092 emitted bursts.
- Coverage: 7 geese, 17 tags, 2015-07-16 to 2015-09-22.
- Primary samples: 125.
- Primary values: 14,727,312.
- Primary bytes: 29,454,624.
- Values per sample: minimum 19,944, median 117,468, maximum 320,292.
- Code range: 0..4024. Lowest distinct-code count in a sample: 712. Highest mode share: 0.0173.
- Aggregate SHA-256: `792142b37ca6301511d41f1123a764dbbbd93519f62e996739871f4957dc374c`.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** `verify.sh` re-run: OK, 0 invalid rows. It uses an independent split-based parser and re-derives every byte.
- **Build inputs:** `build.sh` reads only `.data/downloads`.
- **Byte check:** decoded 6 samples with `struct`. Per-axis means are X≈2010-2050, Y≈2010-2160 and Z≈1500-1580, with SD 19-258 and saturation near 0 and 4020. This fits unsigned 12-bit accelerometry with a gravity offset.
- **Independent rebuild:** rebuilt d050 (tag 4090, 2015-08-03) from the raw CSV in my own code; it matches the 237,816 values on disk exactly. Its 510 two-second steps are seconds missing in the source.
- **Duplicates and flat data:** among all 409,092 bursts there are 0 duplicates, within or across samples, and only 2 near-flat bursts.
- **Tag batches:** the 33xx and 40xx batches have matching axis means and spread, so the family has one scale.
- **Rights:** opened the downloaded README.txt and item JSON; both state CC0 1.0 for the data files. A credential grep of the scripts was clean, and the data contain no personal fields.
- **Novelty:** `novelty.py` URL, terms, type and archive searches found no Movebank or biologging family, locally or downstream. The `inertial_vibration` vocabulary shows existing 16-bit accelerometers, so the label is `new_content_same_modality`.
- **Minor wording slip:** the README "Material" paragraph says "Eight" geese, but the reference data has 7 geese plus the "Ultralight" aircraft entry. The realized-scope section and the manifest correctly say 7.
