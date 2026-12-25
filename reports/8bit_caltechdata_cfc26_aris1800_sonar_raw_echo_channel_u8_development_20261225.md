# CFC26 ARIS 1800 sonar raw echo-intensity uint8 development

## Outcome

Accepted `caltechdata_cfc26_aris1800_sonar_raw_echo_channel_u8` after one text-only repair cycle.

Each sample is one Sound Metrics ARIS 1800 acoustic-camera frame, in 96-beam mode, from the Caltech Fish Counting 2026 benchmark. The frame is stored in native polar geometry (H range samples × 96 beams) as native 8-bit echo codes. It is the second imaging-sonar frame family in the local corpus. The first, `canoe_oculus_m3000d_imaging_sonar_polar_u8`, comes from an Oculus multibeam and is not among this family's nearest Strict v2 neighbours. Novelty kind: `new_source`. A new instrument and archive in an existing modality.

The first judge round found the data sound but the documentation wrong on realized scope (hard rule 9). It claimed 6 Dungeness clips from Feb-Apr 2022, H 1160-1260, 5-7.5 Hz, and a modal code of 60-75. The repair corrected only the text. Output bytes are unchanged: 1405 samples, 166,270,272 B.

## Source and rights

- Source: CaltechDATA record `c4y7r-zrc03` (CFC26, version index 1, is_latest, published 2026-10-23). The objects are served from the Open Storage Network bucket `caltech1.osn.mghpcc.org/cfc26`, which the record advertises and its download links 302-redirect to.
- `frames_unwarped_3_channel_dungeness.tar`: fetched whole.
  - 182,169,600 B
  - MD5 = single-part ETag `2e80b83d6f0ed89e8fba518823f6d1c6`
  - SHA-256 `c534dceb…a670`
- `chemainus.tar`: 3,650,529,280 B, ETag `d2c20d11…-697`. 24 windows of 8 MiB, fetched with If-Match.
- `elwha.tar`: 25,534,484,480 B, ETag `30e11e49…-4871`. 72 windows of 8 MiB, fetched with If-Match.
- All 96 window SHA-256s are pinned in `scripts/windows.tsv`.
- `metadata.tar.gz`: 1,157,457 B, MD5 `e88c0b6b13e80d4603e86d2675b38b5c` (record checksum). One pydidson JSON per recording.
- Download total: 988,674,432 B.
- Licence: CC BY 4.0. Record `metadata.rights` = `cc-by-4.0`, and the dataset card says "CFC26 is released under the Creative Commons Attribution 4.0 International CC BY 4.0 License". The card also states "CFC26 contains no personally identifiable information." Attribution is required; the citation is in the manifest.

## Shape and conversion

- Natural record: one frame PNG member `<site>/<clip>/<clip>_<frame>.png`.
- Selection:
  - every frame with index % 3 == 0;
  - only sites whose clips are all `camera_type = ARIS1800_96` (Dungeness, Chemainus, Elwha);
  - PNG must be 96 wide with height = `unwarped_shape[0]`.
- Decoding: a strict pure-stdlib PNG decoder (8-bit RGB colour type 2, filters 0-4, CRCs, exact inflate length). The output is the R plane, row-major as stored, one raw uint8 file per frame.
- Why R is the raw frame:
  - It follows the CFC22 `convert.py` layout: R raw, G blurred and background-subtracted, B = |G[t+1] - G[t]|.
  - The build confirmed that layout on 90 clip/unit checks (all 100% within 1, mean G 113-130).
  - G and B are derived visualisation planes and are not emitted.
- Native grid: for every used stem the metadata has `unwarped_shape[0] == samplesperbeam` and `framesize == samplesperbeam × 96`, so there is no range resampling.

## Accepted output

- Samples: 1405 (Dungeness 270 / Chemainus 302 / Elwha 833)
- Clips: 100. Dungeness 5, which is the whole tar: 805 members, 2022-03-05 to 2022-04-14. Chemainus 20 sub-clips from 11 of 12 recordings, 17 and 19 Oct 2023. Elwha 75 clips from 70 of 208 hourly recordings, 2018-07-09 to 2018-07-30.
- Primary values = bytes: 166,270,272
- Sample size: min 112,512, median 119,520, max 120,960 values
- H: Dungeness 1172-1185, Chemainus 1236-1237, Elwha 1238-1260
- Skipped: 0 metadata mismatches, 0 degenerate, 0 duplicates
- Aggregate SHA-256 of the samples concatenated in index order: `5d4b6c0e441e49a2054702df60b17d29f819a04788f14c1afbae5bc21e47d97b`
- Strict v2: OK.
  - best_bf 1.229 (zl.range_pack), gap -0.2%.
  - Nearest: austin_wavetronix volume_u8, fdist 0.173, d_bf 0.13, c_top3 0.14.
  - Next: EM302 water column (0.277) and EMPIAR SBF-SEM (0.278).
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself; exit 0. The self-test passed (124 PNG and 366 tar cases). All 1405 samples byte-match the independent flat-buffer RGB decoder, and the manifest counts match.
- **Local-only build:** build.sh runs selftest, check-download and build on local files. The scripts contain no network code or credentials. `discover.py` is documentation only and is not called.
- **Repaired text:** I recomputed every repaired figure from the metadata JSONs of the 86 `metadata_stem`s in the index, and all match:
  - windowstart 1.42 / 0.68 / 0.67-0.68 m;
  - windowlength 20.16-20.23 / 11.78 / 14.36-14.62 m;
  - sample_length 1.71-1.72 / 0.95 / 1.16-1.18 cm;
  - framerate 5.26-5.27 / 3.0 / 7.51 Hz;
  - median modal code 68 / 33 / 119;
  - distinct codes 190-254 (medians 204 / 212 / 234);
  - Elwha saturation 0.56%;
  - beam table -13.749 to +13.876 degrees.
- **Bytes:**
  - Beam autocorrelation falls off with lag, the beam profile peaks at centre, and row means rise with range, so the 2-D polar structure is coherent.
  - Histograms are smooth with no interior gaps. The mild irregular ripples (about 1.2x) sit at the same codes on two different sonar units (serials 1619 and 2092). That fits fixed instrument quantisation, not a per-clip remap.
  - Consecutive kept frames share only about 2% identical pixels.
- **Rights:** I read `metadata.rights` and the dataset-card licence and PII statements in the downloaded record JSON.
- **Novelty:**
  - `novelty.py` URL and term searches hit nothing except this candidate. The full record URL crashed the tool with an IPv6 parse error, so I used the host/path form.
  - `--type imaging_sonar_frame` has the Oculus family only; instrument line and archive have no members.
- **Unresolved, not blocking:**
  - The metadata `frequencyhilow` flag is 1 for Chemainus and 0 for Dungeness/Elwha. It is undocumented in the manifest, and older Elwha headers carry garbage in several fields. Camera type, beam count and beam table are identical, so homogeneity holds.
  - Row orientation ("row 0 = window start") is taken from the documentation and was not checked independently.
  - That R is the unmodified native code rests on inference, and the recipe documents it as inferred.
