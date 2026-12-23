# Mars Odyssey GRS HPGe raw EDR gamma spectrum counts uint8 development

## Outcome

Accepted `nasa_pds_odyssey_grs_edr_hpge_raw_gamma_spectrum_counts_u8`, built from the NASA PDS Geosciences Node collection ODY-M-GRS-2-EDR-V1.0 (`ody-m-grs-2-edr-v1/odge1_xxxx`).

- **What it is.** Raw, uncalibrated 16384-channel pulse-height spectra from the passively cooled high-purity germanium (HPGe) gamma sensor head on 2001 Mars Odyssey. One sample is one ~19.75 s accumulation in Mars mapping orbit.
- **Not the rejected CGS recipe.** It differs from `nasa_pds_odyssey_grs_cgs_gamma_spectra_f32`, which was rejected for byte-level breadth. That recipe used a different collection, `ody-m-grs-4-cgs-v1`, holding gain-, offset- and INL-corrected float32 spectra summed into two-hour products.
- **Not the MESSENGER recipe.** It differs from the accepted `nasa_pds_messenger_grs_hpge_gamma_spectra_u16`: a different mission, 3600 s accumulations, and a 16-bit family.
- **Novelty.** This is the first HPGe gamma-spectrum family at 8 bits (`new_content_same_modality`).

## Source and rights

- **Source.** `https://pds-geosciences.wustl.edu/ody/ody-m-grs-2-edr-v1/odge1_xxxx/<YYYY>/<YYYYMMDD>/gamma_spectra_<YYYYMMDD>.{lbl,dat}`, plus `label/gamma_spectra_cols.fmt`.
- **Pins.**
  - The FMT is pinned at 10,071 bytes, SHA-256 `2b092a09…bf34`.
  - The 70 labels are size- and SHA-256-pinned in `sources.tsv`.
  - Each `.dat` window must come back as HTTP 206 with the exact `Content-Range` total, which must equal FILE_RECORDS × 33,075. The UTC of every row must fall on the pinned day and strictly increase.
- **License.** NASA SMD Open Scientific Data Policy: "information produced from SMD-funded scientific research activities be made publicly available"; mission data are released unrestricted.
- **Access.** Anonymous HTTPS from the official PDS node. The bundle `aareadme.txt`, labels and FMT state no restriction. This is the same basis and host as the accepted MESSENGER GRS u16 and LRO LEND u8 recipes.
- **Safety.** No credentials and no personal data.

## Shape and conversion

- **Natural record.** One 33,075-byte row of a daily PDS3 fixed-length `GAMMA_SPECTRA` TIME_SERIES table (36 columns).
- **Field.** `RAW_SPECTRUM`: START_BYTE 308 (1-based), 16384 × `MSB_UNSIGNED_INTEGER` 2 bytes.
- **Sample.** Channels 0..16382 in stored order, zeros kept, each written as one byte with the value unchanged.
- **Width.** Storing as uint8 is lossless. The realized maximum is 48. The build fails on any value above 255, and verify requires every high byte to be zero. A u16 copy would be a hollow family.
- **Overflow bin.** Channel 16383 is the integral overflow bin, a different quantity. It holds 20-80 counts while channels 16381-16382 are always 0. It is dropped and recorded per sample as `overflow_ch16383` in the index.
- **Row filter.** `BAD_CODE == 0` and `FIRST_CHAN/LAST_CHAN == 0/16383`. 0 of 8,960 rows were dropped, and `days.jsonl` records the count per day.
- **Day selection.** For each month from 2002-07 to 2009-09, the day nearest the 15th whose three probe rows are unflagged.
  - 70 of 87 months are pinned, from 2002-07-15 to 2009-05-12.
  - 17 months are omitted with documented reasons (SPE, safe-mode resolution checks, the 2008-07..09 archive gap, BAD_VECTOR in 2009-06..09). None is substituted from another month.
- **Window.** 128 contiguous rows starting at `FILE_RECORDS//2 - 64`, about 42 min.
- **Coverage.** Gamma spectra exist only from 2001 to 2009-09 (2,651 days), so the selection spans the whole archived gamma era.

## Accepted output

- Days: 70 (2002:6, 2003:11, 2004:10, 2005:11, 2006:10, 2007:11, 2008:7, 2009:4)
- Primary samples: 8,960 (128 per day)
- Values per sample: 16,383
- Primary values and bytes: 146,791,680
- Downloaded bytes: 296,510,722
- Value shares: 0 = 88.1%, 1 = 7.84%, 2 = 1.57%, 3 = 0.67%; maximum 48
- Per-sample zero fraction: 0.850 / 0.881 / 0.921 (min / median / max)
- Per-sample count sum: 2,475 / 4,287 / 8,186 (min / median / max)
- Channel density: channels 0-4095 hold 34,106,073 counts and channels 12288-16382 hold 839,299
- Aggregate SHA-256 over the samples concatenated in sorted path order: `cfac8173a7a9095c784612a41aeb2c0ce2c9802593b8a8df7737792693ac5874`
- Strict v2: OK. best_bf 10.78, top op `zl.sparse_num`, gap_pct 1.49. The nearest family is `tr_ood:parsivel_raw_velocity_diameter_counts_u8` (fdist 0.2138, d_bf 2.25), which is not a clone.
- Fill warning: zero holds a 0.905 mode share. Zero is a real count in a 16k-channel spectrum with about 4k counts per accumulation, and the source has no fill value or sentinel.

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **verify.sh.** I re-ran it: verify ok, 8,960 samples, 70 days, totals matching the manifest. Build and verify read only local files and make no network calls.
- **FMT.** I read the pinned file myself. UTC is at START_BYTE 25, BAD_CODE at 274, FIRST/LAST_CHAN at 282/284, and RAW_SPECTRUM at 308 (16384 items × 2 bytes, MSB). These match the build constants.
- **Bytes.** I decoded 12 random samples straight from the downloaded windows with `struct '>16384H'` at offset 307; all match byte for byte. LAT/LON, BAD_CODE, the PHA/LLD/ULD counters and UTC are realistic.
- **Physics.**
  - The aggregate profile falls monotonically over the channels and has a clear 511 keV annihilation peak near channel 800 (about 0.64 keV/channel).
  - Count rate rises from 2002 to 2009, as expected from the GCR increase toward solar minimum.
  - The accumulation spacing has a median of 19.76 s, with only 3 of 8,890 intervals above 21 s.
- **Duplicates.** No duplicate sample SHA values. Consecutive spectra share only zeros, so they are not near-duplicates.
- **Provenance.** `discover.log` pins match `sources.tsv` 70/70. The inventory lists 2,651 gamma days, all in 2001-2009.
- **Novelty.**
  - `novelty.py --url` crashes on this checkout (Invalid IPv6 URL raised from another recipe), so I grepped the manifests for the host path; the only hit is this recipe.
  - `--terms`, `--type`/`--instrument`/`--archive` and `--vocabulary` find only the MESSENGER GRS u16 family (plus its downstream mirror) and the rejected Odyssey CGS f32.
- **Rights.** I opened the NASA SMD policy page and the bundle `aareadme.txt` myself.
- **Documentation nits (not blocking).**
  - The README says the gate passed "without a fill warning". That is true of `gate.py`, but Strict v2 does raise a fill warning, which is justified above.
  - The manifest's "probe max 15-55" wording predates the realized maximum of 48.
