# BOP IPD validation polarization-camera AoLP/DoLP uint8 development

## Outcome

Accepted `bop_ipd_val_polarization_camera_aolp_dolp_u8`. It holds real 8-bit polarization-camera products from camera 1 of the Intrinsic IPD bin-picking rig, in the 15 validation scenes of the BOP Challenge Industrial Plenoptic Dataset. There are two primary series over the same captures:
- angle of linear polarization (AoLP): a wrapped circular code, 0..255 over 0..180 deg;
- degree of linear polarization (DoLP): 0..255 over 0..1.

This is the corpus's first optical polarization-imaging family at any width. The existing polarimetric families are radar, SAR and CMB, and the downstream "polar" families are radar and sonar polar-coordinate frames. It shares the archive with the accepted `bop_ipd_val_photoneo_structured_light_depth_u16`, but uses different members (`aolp_cam1/`, `dolp_cam1/`), a different sensor and a different quantity, with no shared bytes. Strict v2 measures it as OK.

## Source and rights

- Source: Hugging Face `bop-benchmark/ipd`, pinned revision `1fe57dbe4807598088c145a15c5bf94084e34191`, `ipd_val.zip`.
  - 6,071,197,868 B, ZIP64, 6,346 entries.
  - LFS sha256 `da5cfa79c67235994375baaebc83919dd6b2c5296d4b75712e53dc9954666884`.
- Access: anonymous HTTPS byte ranges for 103 members (44 AoLP PNGs, 44 DoLP PNGs, 15 `scene_camera_cam1.json`), 554,569,587 B transferred. The zip is never downloaded.
- Integrity checks on every range:
  - HTTP 206, an exact Content-Range total, and X-Linked-ETag equal to the pinned LFS sha256;
  - local header name, method and sizes, including the ZIP64 local extra;
  - inflated size and CRC32 against the pinned central directory (`scripts/members.tsv`, which `discover.sh` can re-derive);
  - PNG IHDR 3840x2160, 8-bit, gray, non-interlaced.
- License: CC BY 4.0.
  - The HF card front matter at the pinned revision reads `license: cc-by-4.0`.
  - The current upstream `intrinsic-ai/ipd` README says LICENSE.md covers code only and that "the dataset license is listed on the Hugging Face dataset page".
  - Disclosed in the manifest and README: the BOP datasets page lists CC BY-SA 4.0, and a pre-2026-10-14 upstream README carried an NC-SA statement that the authors have since replaced.
  - This is the same basis as the accepted IPD depth recipe.
- Citation: Kalra et al., CVPR 2024, pp. 22691-22701.

## Shape and conversion

- Natural record: one camera frame, i.e. one zip member `val/<scene>/{aolp,dolp}_cam1/<frame>.png`, decoded to a 2160x3840 row-major uint8 raster.
- Conversion: inflate IDAT and reverse the PNG row filters (all five types are implemented; every real row uses Sub). Codes are kept exactly as stored: no AoLP unwrap or re-centring, and DoLP 0 and 255 stay in place.
- Selection: frame positions 0, 2 and 4 of each scene's sorted cam1 frame list (0 and 2 in the 4-frame scene 000004). The same (scene, frame) pairs are used in both series.
  - Taking all 88 frames x 2 series would be 1.46 GB, over the cap.
  - cam2 and cam3 are excluded as sibling clones.
- Frame position 4 is a darker lighting condition of the same scene:
  - DoLP saturates to 255 in low-intensity background, up to 45% of a frame;
  - AoLP code 212 co-occurs with DoLP 255 (a producer default for degenerate pixels);
  - both stay below all fill thresholds and are native product values.

## Accepted output

- Primary samples: 88, two series of 44.
- Values per sample: 8,294,400 (3840x2160).
- Primary bytes: 729,907,200 (364,953,600 per series).
- `aolp_cam1_u8`:
  - 256 distinct codes, order-0 entropy 7.8698 bits;
  - mode 212 at 1.8486%;
  - code 0 at 0.4223%, code 255 at 0.4349%;
  - best_bf 1.221, gap -1.46%.
- `dolp_cam1_u8`:
  - 256 distinct codes, order-0 entropy 6.8387 bits;
  - mode 255 at 6.2996%, zero at 1.3702%;
  - best_bf 1.414, gap -1.06%.
- Strict v2: OK.
  - AoLP nearest is `tr_ood:carotid2_sbfsem_bse_u8` at fdist 0.190 (d_bf 0.5%, c_top3 0.8%). It is compression-equivalent and separated only by feature distance, so it is a marginal but genuine non-clone.
  - DoLP nearest is the local EM122 beam quality factor at fdist 0.210 (d_bf 23%).
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py` passes with no warnings. My own `verify.sh` run exits 0, with all 88 frames re-decoded byte-identically by the reference unfilter and the statistics, gates, sha256 uniqueness and manifest totals re-checked.
- I decoded two frames (aolp 000013/f2, dolp 000005/f4) with my own stdlib decoder; both are byte-identical to the stored samples.
- I viewed decimated thumbnails of scenes 000002 and 000010, frames 0, 2 and 4. They show a real lab cell (corrugated wall, cables, bin, ChArUco board) with sensor noise, so these are not renders.
- AoLP/DoLP physics: AoLP lag-1 circular |d| falls steadily from 27.7 at DoLP < 32 to 3.7 at DoLP >= 224.
- No integer-ratio interpolation phase pattern (column/row phase mod 2-8 is flat).
- Within-scene frames are not near-duplicates: about 1% equal pixels, AoLP mean circular difference about 50.
- Rights: I fetched the HF card at the pinned revision and the upstream README myself.
- No credentials in any script; build.sh and verify.sh make no network calls.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` found no comparable family. `--vocabulary` has no optical polarization imaging.
- Tool note: `novelty.py --url` crashed with `ValueError: Invalid IPv6 URL` while parsing some other recipe's URL. I grepped manifests for `bop-benchmark/ipd` instead (only the IPD depth recipe and this candidate). The crash should be fixed in the tool.
- Documentation nit, not blocking: `missing_value_policy` says every AoLP code is a valid angle. AoLP 212 is in practice also the producer's value at DoLP-saturated (degenerate) pixels.
