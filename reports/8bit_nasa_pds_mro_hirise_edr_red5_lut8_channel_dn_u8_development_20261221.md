# MRO HiRISE RED5 channel-0 EDR 8-bit LUT DN development

## Outcome

`nasa_pds_mro_hirise_edr_red5_lut8_channel_dn_u8` is accepted. It is the first HiRISE (MRO) imaging family in the corpus. Its samples are the native 8-bit data numbers of the instrument's raw Experimental Data Records: TDI pushbroom strips of the Martian surface, 2x2 binned, mapped on board from 14 bits to 8 bits through each observation's stored lookup table.

The recipe is a new source and instrument in a modality the corpus already has (8-bit raw space frames such as Cassini ISS LUT8, Voyager ISS and JunoCam). On the bytes it sits far from those families: Voyager ISS has fdist 0.40, and Cassini and Landsat MSS are not among the 10 nearest. Strict v2 measured it OK at production parity (gap +0.18%).

## Source and rights

- **Source:** University of Arizona HiRISE PDS node, `https://hirise-pds.lpl.arizona.edu/PDS/EDR/ESP/`, data set `MRO-M-HIRISE-2-EDR-V1.0`.
- **Files:** 49 `<obs>_RED5_0.IMG` EDRs, 751,784,264 bytes in total.
  - The node publishes no checksums. Each file is pinned by exact size and by the SHA-256 of its 32,768-byte attached PDS3 label; `download_plan.tsv` records the full-file SHA-256.
- **Evidence file:** volume `AAREADME.TXT`, pinned by size 14,861 and MD5 `7c40143b8f9c5ea2391d6bb8ccb3ee00`. It contains no copyright or restriction text.
- **Rights:** NASA SMD Scientific Information Policy (public NASA PDS mission data). The HiRISE Image Usage Policy (`https://uahirise.org/media/usage.php`) states that "All of the images produced by HiRISE and accessible on this site are within the public domain" with "no copyright restriction". It requests the credit "NASA/JPL/University of Arizona". The FAQ states "Anyone can download and process HiRISE data."

## Shape and conversion

Each natural record is one EDR channel product: the full `IMAGE` object of RED5 channel 0, `LINES x 512` uint8, row-major as stored. The scripts parse the attached label, seek to `^IMAGE - 1`, and keep bytes `[18, 530)` of each 546-byte record. They drop:

- the 18-byte prefix (line ID with sync pattern, plus 12 buffer pixels);
- the 16-byte suffix (dark-reference pixels);
- the 62-line calibration image, the LUT, the engineering tables and the GAP_TABLE.

Files are selected by label, never by file name: target MARS, filter RED, channel 0, binning 2, LUT type STORED, lamps off, SAMPLE_BITS 8, 512 samples per line, 2,000 to 50,000 lines. DN 255, the PDS MISSING_CONSTANT, is preserved in place. It does not occur in practice: GAP_TABLE ROWS is 0 in all 49 files, and no stored LUT outputs 255. LUT number (16-20, 24-26) and TDI (32/64/128) vary per observation by commanding, and both are recorded per sample.

## Accepted output

- Pinned source EDRs: 49, one per selected ESP orbit directory. Directory j=0 was bin-1 only.
- Excluded by the missing-fraction or distinct-value rule: 0
- Primary samples: 49
- Primary values and bytes: 700,928,000
- Sample size: minimum 6,400,000, median 12,800,000, maximum 25,600,000 values
- Coverage:
  - orbits 13,665 to 93,841, START_TIME 2009-06-26 to 2026-08-03, latitude codes -87 to +85;
  - TDI 64 (27 files), 128 (15), 32 (7);
  - LUT numbers 17 (21 files), 16 (10), 25 (8), 24 (3), 26 (3), 18 (2), 19 (1), 20 (1).
- DN range 54 to 236; 183 levels in aggregate; top aggregate DN share 1.73%.
- Per sample: 19 to 172 distinct values (median 85), mode share 0.016 to 0.244.
- Aggregate decoded SHA-256: `fb1fa924016b23347ebb47ea0bda6e4d451d483e645605b3a143dc646679a367`
- Strict v2 (best_bf 3.33, top operation `zl.delta_int`, gap +0.18%):
  - nearest families: fomo navtech polar radar (fdist 0.236, d_bf 0.079, c_top3 0.118); downstream pv_cell_el_nir (fdist 0.280, d_bf 0.005, gap -13.99%);
  - no clones, siblings, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS with no warnings.
- **Verify:** `bash staging/<id>/verify.sh` succeeded (49 samples, 0 excluded, 183 levels, missing share 0). build.sh and build.py read only local downloads and sources.tsv.
- **Bytes:** a standalone script under `/tmp/autocollect/<id>/` re-parsed 7 IMGs spread over the mission.
  - Emitted samples equal the re-sliced IMAGE bytes exactly.
  - The 19-bit line sync pattern is valid on every record, so records are aligned.
  - Horizontal and vertical neighbour differences are comparable, so no lines are duplicated.
  - Edge columns carry image content.
  - Stored LUTs are monotone with maximum output 254, and every image DN is a LUT output.
- **Index scan:** I read all 49 index rows. No sample is degenerate, and all are SHA-distinct, each a different observation and scene.
- **Rights:** I opened the HiRISE FAQ and Image Usage Policy (public domain, no copyright restriction) and the pinned AAREADME. No credentials appear in any script. The PI name lives only in the label, which is never emitted.
- **Novelty:** `novelty.py --terms` matches no HiRISE family locally, in the registry or downstream. `--url` crashes on a malformed corpus URL (a tool bug), so I also grepped datasets/, attempts/dataset_status.tsv and pipeline/candidates.tsv by hand. `--type/--instrument/--archive` shows 0 same-instrument and 0 same-archive families; the 16 same-type raw_space_frame families are other instruments. The closest Mars imagery family is the processed, map-projected THEMIS IR mosaic.
- **Strict v2:** I read the driver's report in `.data/pipeline/logs/<id>/zlsim_gate.*.json`. No neighbour meets all four clone criteria.
- **Documentation gap:** the manifest's rights note quotes the NASA SMD policy and the FAQ but not the stronger public-domain sentence of the Image Usage Policy. Rights are still positively covered; future edits could add that quote.
