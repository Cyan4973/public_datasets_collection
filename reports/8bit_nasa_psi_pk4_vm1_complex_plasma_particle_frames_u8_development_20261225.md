# PK-4 VM1 complex-plasma particle frames uint8 development

## Outcome

Accepted `nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8` after one repair cycle.

The family holds native 8-bit frames from the VM1 particle-observation camera of PK-4 (Plasmakristall-4), the ESA/Roscosmos complex-plasma facility in the ISS Columbus module. A laser sheet lights micrometre plastic microparticles that are levitated and drift in a DC neon/argon discharge in microgravity. This is the first complex-plasma material in the corpus and the first recipe from the NASA PSI bucket. The modality (8-bit scientific camera frames) already exists, so the novelty is `new_source`.

Repair 1 fixed three defects found at the first judging:
1. A 24-byte in-band acquisition record sat inside every frame's top image row. It is now cropped.
2. 44 kept frames showed a recurring glare/reflection scene and no particle cloud. They are now excluded.
3. A near-duplicate guard was added.

## Source and rights

- Source: the public anonymous AWS Open Data bucket `s3://nasa-psi` (us-west-2), prefix `pk4/`, on-board recordings `pk4/pk4_cNN_*/CNN_RN_BRD_L0/Disk1/{Video,video}/VM1{_,-}AVI*.avi`.
- Selection: all 171 VM1 clips in the 1600x480 ROI mode (14 ms/frame, campaigns C03–C08, 2016–2019). They total 4,264,586,359,808 bytes and are pinned by key, size and ETag in `scripts/selection.tsv`. Every range GET sends `If-Match`.
- Licence: AWS Open Data Registry `nasa-psi.yaml`, ManagedBy NASA: "License: There are no restrictions on the use of this data." The resource ARN is the whole bucket `arn:aws:s3:::nasa-psi`.
- Caveat (documented in the manifest): the registry's resource description names only the DSI/OASIS data. `pk4/` has no licence or terms file of its own. `pk4/To_NASA_team/` holds only campaign reports, a summary, a demo video and flow charts.
- Citation: Pustylnik et al., Rev. Sci. Instrum. 87, 093505 (2016).

## Shape and conversion

- Natural record: one camera frame, i.e. one OpenDML `00db` chunk of 1600x480 8-bit grey codes (BI_RGB, identity 256-entry palette).
- Fetching: `download.sh` range-GETs the 64 KB header, the needed `ix00` standard-index chunks (traversing the super-index across the RIFF-AVIX segments) and 8 evenly spaced probe frames per clip, at positions `(2p+1)*N//16`.
- Crop: the first 24 bytes of stored row 479 (the top image row) are three little-endian uint64 values written by the acquisition software:
  - a timer frequency of 1,496,27x,000;
  - a performance counter;
  - a counter.

  That row is dropped, so each sample is `payload[0:766400]` (stored rows 0–478, 1600x479). Build and verify both check that word0 lies in [1.49e9, 1.50e9].
- Fixed screen, applied before the cap:
  - (a) at least 1,000 pixels ≥40;
  - (b) the largest 4-connected region of pixels ≥128 has at most 1,000 pixels;
  - (c) at least 30 regions of pixels ≥40, each of at least 3 pixels.

  Then at most 2 frames per clip are kept: the first and the last passing probe.
- Output: bytes are copied unchanged, in stored (bottom-up DIB) row order.

## Accepted output

- Probes: 1,368. 880 fail (a). Of the 488 that pass (a), 2 fail only (b), 2 fail only (c) and 49 fail both, leaving 435 passing.
- Primary samples: 189 from 102 of 171 clips. Per campaign: C03 42, C04 42, C05 37, C06 16, C07 22, C08 30.
- Primary values and bytes: 144,849,600 (766,400 per sample).
- Per frame (min / median / max):
  - pixels ≥40: 1,001 / 3,795 / 31,680;
  - distinct codes: 67 / 237 / 256;
  - mode share: 0.19 / 0.77 / 0.88.
- Closest pair, by mean absolute difference on every 97th pixel: 0.594.
- Aggregate SHA-256 over the samples, sorted by path: `23d6ab1dcb5386064e53a93a1cb9551cf50add3769125802bb2712a3424c585a`
- Download: 1,087,046,384 bytes of range fetches.
- Strict v2: OK.
  - Own compression: best_bf 6.98, top op `zl.range_pack`; gap_pct −9.18.
  - Nearest neighbour: `modis_mod21a2_8day_emis32_u8` at fdist 0.356 (d_bf 0.62, c_top3 0.55), not a clone.
  - No redundant series, no sibling clones, no interleave warnings.
  - The fill warning (mode share 0.87) comes from the genuine dark-noise floor (code 10).

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself. It passes in 51.7 s with 189 samples, 144,849,600 bytes and closest-pair MAD 0.594. verify_frames.py imports nothing from the build code.
- Build is local only: grep finds no network imports or calls in `build_frames.py`, `verify_frames.py`, `build.sh` or `verify.sh`. No script holds credentials.
- Bytes (stdlib Python over all 189 samples):
  - every sample is 766,400 bytes;
  - the last kept row holds normal pixels, so the record zeros are gone;
  - 0 of 8,316 border positions are fixed across frames, and column and row means are smooth (10.3–11.5), so no other embedded metadata is present;
  - aggregate shares: code 10 64.3%, ≥40 0.83%, 255 0.020%, only 346 zeros in total;
  - per run, 88–98% of pixels sit below 20, and mode share varies continuously from 0.19 to 0.88 (same-sensor gain/noise variation).
- Visual check: I rendered three 15-frame contact sheets (evenly spread, the 15 with the fewest particle regions, the 15 with the largest regions ≥128). All show genuine microparticle clouds, crystals, streaming flows or striation waves. No glare scene remains, and no kept frame comes from the short glare clips (kept clips run 8,260–196,577 frames).
- Screen gap: in `screen.tsv`, every probe excluded by (b)/(c) has ≤38 particle regions and largest regions of 1,546–10,495 pixels (or is one of the 2 diffuse unsaturated glows). The smallest region count is 57 among passing probes and 78 among kept frames.
- Rights: I fetched `nasa-psi.yaml` and confirmed the bucket-wide statement and ARN. I listed `pk4/` and `pk4/To_NASA_team/`: no restrictive terms file.
- Novelty:
  - `novelty.py --terms` matches only this candidate;
  - `--type`, `--instrument` and `--archive` return 0/0/0;
  - `--url` crashes on a known tool bug, and a manual grep of `datasets/*/manifest.toml` and `attempts/dataset_status.tsv` finds no nasa-psi host or term;
  - the vocabulary shows existing 8-bit camera-frame families, hence `new_source`.
