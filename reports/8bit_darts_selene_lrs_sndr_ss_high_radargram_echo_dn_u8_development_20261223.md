# SELENE LRS SS-high Level-5 radargram 8-bit echo-power DN development

## Outcome

`darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8` is accepted. It takes SELENE/Kaguya Lunar Radar Sounder (LRS) "Sounder high-resolution subsurface cross section" version 2 products (`SDR_Bscan_high`, PDS3 `SLN-L-LRS-5-SNDR-SS-HIGH-V2.0`) from the ISAS/JAXA DARTS archive, and emits each product's native 8-bit log echo-power DN IMAGE object as one uint8 sample.

This is the first 8-bit radargram family in the corpus. Echo-power radargrams already exist locally at other widths: `nasa_pds_sharad_radargram_f32`, plus GPR i16 and i32 families. The novelty is therefore new content in a known modality, not a new modality.

It is distinct from:
- the accepted `darts_selene_lrs_wfc_ey_spectrum_codes_i8` (a natural plasma-wave spectrum product);
- the rejected L2 range-compressed waveform u16 attempt, whose retry condition invited a different LRS product level.

## Source and rights

- Source: `https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-5-sndr-ss-high-v2.0/`. The listing has 257 day directories, 20071120..20081108, with detached `.lbl`/`.img` pairs. Images were last modified 2016-07-05.
- Pinned objects: 31 label/image pairs in `sources.tsv`.
  - Labels: exact size and sha256.
  - Images: exact Content-Length (= FILE_RECORDS × RECORD_BYTES) and server ETag.
  - Image sha256 is recorded in `SHA256SUMS` after download, because the server ignores HTTP Range and pre-pinning would have meant fetching 447 MB while authoring.
- Downloaded: 447,096,000 image bytes + 83,795 label bytes.
- License: the DARTS dataset page names the ISAS/JAXA data policy (https://www.isas.jaxa.jp/en/researchers/data-policy/) as the license, with C-SODA/ISAS/JAXA as distributor. The policy:
  - allows free commercial and non-commercial use, copying, forwarding and modification;
  - requires the origin to be credited as ISAS/JAXA and modifications to be indicated;
  - follows the Government of Japan Standard Terms of Use 2.0 and is stated to be compatible with CC BY 4.0.
- Requested acknowledgement: the SELENE (KAGUYA) team and the SELENE Data Archive.

## Shape and conversion

Each natural record is one 10-minute LRS SDR-W B-scan product. The `.img` holds a 41-record HEADER container (12000 × 41-byte per-pulse entries: time, delay, start step, sub-spacecraft latitude/longitude, altitude), followed by the IMAGE object.

The recipe parses the PDS3 label, checks the regime keywords, and slices `[41 × 12000, EOF)`. It writes those bytes unchanged in stored row-major order: LINES range/delay lines × 12000 along-track pulses. The axis names in the scout card were inverted; the builder corrected them, and I confirmed the orientation on real bytes.

DN is the archive producer's log echo-power code: `dBW/m^2 = (255−DN)·(Pmax−Pmin)/255 + Pmin`. There is no dB conversion, transpose, crop or mask.

Regime selection:
- full frames only (LINE_SAMPLES = RECORD_BYTES = REPETITIONS = 12000);
- SDR-W, 8-bit LSB unsigned, 1 band;
- Pmin in [−206, −199] and Pmax in [−80, −70] dBW/m^2.

One product is taken per evenly spaced mission bucket (32 buckets). The last bucket has only fragments and contributes none. Pmax/Pmin, times and DN statistics are kept as index and `selection.tsv` metadata only.

DN 255: the archive's delay/altitude correction shifts each pulse's 1024-bin window inside LINES rows and fills the rest with 255, producing slanted wedges. The padding is kept as stored.

## Accepted output

- Series: `lrs_ss_high_echo_dn_u8` (uint8, primary, native_numeric)
- Samples: 31 (2007-11-20..2008-09-05, sub-spacecraft latitudes covering both poles)
- Primary values / bytes: 431,844,000
- Sample size: minimum 12,372,000, median 13,044,000, maximum 20,664,000 values
- Realized Pmin −206.0..−199.2 dBW/m^2 and Pmax −79.2..−71.6 dBW/m^2, i.e. 0.47–0.53 dB per DN
- DN 255 share: 11.79% overall (0.68%–40.53% per product). The global modal share is 0.1179, and all 256 values occur.
- Distinct DN per product: 228–247
- Aggregate of the 31 per-sample sha256 values (sha256 over the concatenated digests): `eebc64b107f334f3df598b43a2f0c736baebb51cc09e6d547dff8225036e05fa`
- Strict v2: STRONG. The nearest family is tr_ood `met_painting_rgb_plane_u8` (fdist 0.454, d_bf 0.213, c_top3 0.272). best_bf is 1.424, gap −0.11%, mode_share 0.23. There are no redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gives PASS with no warnings.
- **Verify:** `bash staging/<id>/verify.sh` gives OK. It has an independent label parser, re-slices and byte-compares all 31 samples, and checks SHA256SUMS, index fields, floors, global degeneracy and manifest totals.
- **Local-only build:** `build.sh` and `lrs_ss.py build` contain no network calls. Grep found no credentials in any script.
- **Padding structure:** checked over all 372,000 pulse columns. Every column has a contiguous window of exactly 1024 non-255 bins (four have 1023). The DN-255 count per product is exactly (LINES−1024)×12000 plus 1–2, and only 29 DN-255 pixels in the whole set fall inside valid windows. So DN 255 is essentially pure archive padding, and real echoes almost never reach it. The manifest's missing_value_policy calls 255 "the echo-power floor and also dummy pixels"; the bytes show it is almost entirely dummy. The README documents the wedge padding correctly.
- **Orientation:** the window start row moves smoothly along the pulse axis, which confirms range-line × pulse.
- **Physics:** a column profile shows a noise floor at DN about 100–105, a sharp surface echo at DN about 18, and decaying subsurface clutter back to DN about 110–120. Non-255 percentiles agree across products.
- **No duplicates:** all 31 sample sha256 values are distinct, and the samples come from different orbits.
- **Rights:** I opened the DARTS landing page (license = ISAS data policy URL) and the policy itself (commercial use, copying and modification allowed; CC BY 4.0-compatible).
- **Novelty:** `novelty.py --terms` and `--type radargram --instrument selene_kaguya_lrs_sounder --archive data.darts.isas.jaxa.jp/pub/pds3` show no same-instrument-line family, and the radargram type exists only at 16 and 32 bits. `novelty.py --url` crashed with "Invalid IPv6 URL" on another recipe's URL; that is a tool bug to fix separately. A manual term search found no other recipe using this product.
- **Labels:** novelty_kind is recorded as new_content_same_modality, not the card's new_quantity.
