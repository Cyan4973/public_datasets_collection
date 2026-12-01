# MSL SAM TLS Level-0 laser scans int16 development

## Outcome

I accepted `nasa_pds_msl_sam_tls_laser_scans_i16` after one repair cycle.

The recipe collects the raw Level-0 scans of the Tunable Laser Spectrometer (TLS) in the Sample Analysis at Mars (SAM) suite on the MSL Curiosity rover. Each value is a native signed 16-bit ADC count.

TLS is a tunable-diode-laser absorption spectrometer with two lasers:
- the 2.78 um laser, scanned over a CO2 window and an H2O window;
- the 3.27 um interband cascade laser, scanned over the CH4 R(3) window.

Each laser current sweep has 1,024 points and is digitized on six channels:
- direct absorption;
- low-gain wavelength-modulation 2f harmonic;
- high-gain wavelength-modulation 2f harmonic.

Each of these is recorded for both the Herriott multipass science cell and the sealed reference cell.

No tunable-laser or wavelength-modulation family exists in the local or downstream corpus at any width. The novelty label is `new_quantity` rather than `new_modality`, because absorption-spectrometer counts already exist (OOI ACS u16). zlsim measured the recipe STRONG: the nearest family for each series is 0.100-0.176 away.

Repair cycle 1 removed 119 upstream byte-identical duplicate tables. Those tables had produced 714 exact-duplicate samples, and some of them carried wrong sol/date metadata.

## Source and rights

- **Source:** NASA PDS Geosciences Node, PDS4 bundle `urn:nasa:pds:msl_sam`, collection `data_level0`, volume `mslsam_1xxx`.
- **Enumeration:** `collection_data_level0_inventory.csv` dated 2026-07-22, 550,316 bytes, sha256 `4572c61a…ac34ec`.
  - 7,241 Level-0 LIDVIDs, of which 4,793 are TLS science scans (`sm<eid>f<sol>rdr0__<adir|spyr|amet>_tls_<co2|h2o|ch4>_<nnn>`).
  - TLS housekeeping products (`*_hk__tlshkxx`) are excluded.
- **Pinned selection:** `sources.tsv` (sha256 `5f8f22d1…ad5bb98`) lists 4,793 products in 114 experiment directories, sols 27-4725.
  - Each product is a 288,025-byte `.tab` table plus its PDS4 `.xml` label.
  - Download total: 1,441,364,765 bytes.
- **Rights:** NASA Science Mission Directorate open scientific data policy ("information produced from SMD-funded scientific research activities be made publicly available"; "Mission data are released as soon as possible").
  - The products are served anonymously.
  - The volume `aareadme.txt`, `readme.txt` and `errata.txt` contain no licence or restriction text.
  - This is the same `LicenseRef-NASA-PDS` basis as the accepted `nasa_pds_msl_chemcam_libs_edr_spectra_u16` and `nasa_pds_m2020_sherloc_raman_spectra_u16`.

## Shape and conversion

- **Natural record:** one TLS Level-0 scan product, a PDS4 `Table_Delimited` CSV with a 281-byte quoted header and 1,024 CRLF records × 7 fields (`SCAN INDEX` plus six ADC channels).
- **Sample:** one 1,024-value little-endian int16 array per scan per emitted channel.
- **Conversion:** each decimal integer token is parsed exactly. There is no scaling, offset, cropping or averaging.
  - A token with a fraction or exponent, or a blank token, makes the product a content reject. It is never rounded.
  - `SCAN INDEX` must equal the row number. It is not emitted.
- **Series:** 16, one per scan window and channel.
  - CO2 and H2O: all 6 channels.
  - CH4: science direct, science low-gain 2f, science high-gain 2f and reference direct. The CH4 reference harmonics sit on a flat floor of about 156-176 counts with 6-12 distinct values, so they are excluded.
- **Validation:**
  - Fatal: label LID, version_id, file_name, header and table geometry, 1,024 records, the 7 field names exactly as upstream (including the label's `ABSOPRTION` spelling), and a header row equal to the label field list.
  - Content checks drop the product. More than 1% content rejects is fatal.
  - Channel-quality rule: a channel sample with fewer than 16 distinct values or a dominant value above 50% is dropped. No sample was dropped this way.
- **Duplicates:** each table's sha256 is computed in `sources.tsv` order, and a product whose bytes repeat an earlier product is dropped whole, keeping the first occurrence. The build is fatal unless exactly 119 duplicates are found.
  - eid25574 stores every CO2 scan twice: `_002 = _001` … `_120 = _119` (60 drops).
  - All 59 CO2 tables of eid25698 (labels: sol 3542) are byte copies of eid25692 (labels: sol 3508) (59 drops).
- **Clipping:** values of ±32,767 in the harmonic channels are real ADC saturation and are kept unchanged.

## Accepted output

| Window | Series | Samples per series | Bytes per series | Modes (scans) |
|---|---|---|---|---|
| CO2 (2.78 um) | 6 | 2,260 | 4,628,480 | adir 1,305, spyr 914, amet 41 |
| H2O (2.78 um) | 6 | 1,010 | 2,068,480 | spyr 958, adir 52 |
| CH4 (3.27 um) | 4 | 1,403 | 2,873,344 | amet 658, adir 386, spyr 359 |

**Products and samples**
- Products pinned: 4,793. Content rejects: 1 (`sm25800f4607rdr0__adir_tls_co2_001`, an averaged table with fractional values). Duplicate products dropped: 119. Channel samples dropped: 0.
- Unique scans emitted: 4,673, from 113 experiments. eid25698 is entirely duplicates.
- Primary samples: 25,232. Primary values: 25,837,568. Primary bytes: 51,675,136.
- Every sample has exactly 1,024 values (2,048 bytes).

**Realized ranges**
- CO2:
  - science direct -31,409..3,849;
  - reference direct -21,296..2,677;
  - reference low-gain -11,745..21,612;
  - reference high-gain -5,923..10,813.
- H2O:
  - science direct -29,112..3,979;
  - reference direct -16,418..2,395;
  - reference low-gain -20,802..32,767;
  - reference high-gain -10,502..18,862.
- CH4: science direct 12,106..21,660; reference direct 9,750..11,463.
- All science harmonic channels: -32,767..32,767.

**Clipping (fraction of points at ±32,767)**
- Science high-gain: CO2 9.26%, H2O 8.05%, CH4 2.11%.
- Science low-gain: 0.54-1.86%.
- H2O reference low-gain: 26 points over 25 samples.
- Every other channel: 0%.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nasa_pds_msl_sam_tls_laser_scans_i16` returned PASS with no warnings (25,837,568 values, 51,675,136 bytes, 25,232 samples, median 1,024, widths [16]).
- **Verify:** I ran `bash staging/nasa_pds_msl_sam_tls_laser_scans_i16/verify.sh` and it passed in 20.8 s. It uses an independent regex parser and struct re-encoding, byte-compares all samples, re-derives the 119-product duplicate list, and guards against duplicate sample bytes within a series.
- **Local build:** `build.sh` and `build_tls.py` contain no network calls. They read only `sources.tsv` and `.data/downloads/`.
- **Byte scan of all 25,232 samples** (stdlib `struct`/`hashlib`, scripts in `/tmp/autocollect/nasa_pds_msl_sam_tls_laser_scans_i16/scripts/`):
  - 0 duplicate sha256 groups, within or across series;
  - gcd of deltas 1 and low 2 bits uniform (0.23-0.29) in every sample;
  - index min/max equal the stored values;
  - per-series distinct-value and dominant-fraction distributions as listed above, with a maximum dominant fraction of 0.20.
- **Near-duplicates:**
  - 16-value window fingerprints at three offsets and a sliding shifted-window search: no collisions except all-32,767 clip runs (0 collisions among unclipped windows);
  - consecutive scans share at most 0.235 of their points.
- **Homogeneity:** a mode × 1000-sol era table of CO2/H2O/CH4 direct and CH4 reference direct medians and endpoints shows stable baselines across adir/spyr/amet and sols 27-4725.
- **Duplicate census:** recomputed independently from the downloaded tables: 4,674 unique tables with 119 extra copies (at most 2 per hash). It matches `build_summary.json` exactly: eid25574 60 and eid25698 → eid25692 59.
- **Scope:** emitted sols 27-4725 and 4,673 LIDVIDs, matching the description. The missing experiment is eid25698, which consists only of copies.
- **Novelty:**
  - `novelty.py --url … --terms 'tunable laser' 'SAM TLS' msl_sam Herriott TDLAS 'wavelength modulation'`: same host only, no registry or downstream hits.
  - `--type/--instrument/--archive`: 0 / 0 / 2 (unrelated MESSENGER recipes).
  - `--vocabulary`: no laser-absorption scan type.
- **Rights:** opened the NASA SMD policy page and fetched the volume `aareadme.txt`, `readme.txt` and `errata.txt` (no restriction text). I compared the licence block with the accepted ChemCam manifest. A grep of every script found no credentials.
