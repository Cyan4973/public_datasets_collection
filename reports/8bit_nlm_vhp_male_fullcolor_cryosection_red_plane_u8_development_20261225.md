# NLM Visible Human Male full-colour cryosection red plane uint8 development

## Outcome

Accepted `nlm_vhp_male_fullcolor_cryosection_red_plane_u8`. It holds the red CCD channel of whole axial cryosection photographs of the NLM Visible Male (1994 cryomacrotome camera, 2048x1216, 0.33 mm pixels, 1 mm slices), one complete slice per sample, spread evenly from head to feet.

This is the first Visible Human or cryosection material in the local or downstream corpus. The novelty kind is `new_source` rather than a new modality, because 8-bit photographic planes already exist (cifar10, Met paintings, PathMNIST). Strict v2 verdict: OK.

## Source and rights

- Server: `https://data.lhncbc.nlm.nih.gov/public/Visible-Human/Male-Images/Fullcolor/fullbody/`. It is an anonymous HTTPS directory index; listings need the explicit `index.html` suffix.
- Population: 1,878 files `a_vm1001.raw.Z`..`a_vm2878.raw.Z`, 7,880,296,071 B, dated 2024-08-28 (server migration).
- Selection: every 15th file of the sorted listing, giving 126 files and 526,251,873 B. Each file's size and sha256 are pinned in `scripts/slices.tsv`.
- Upstream placeholders: 12 files `a_vm2424`..`a_vm2435` are 5,454 B and decode to all zeros. `check-listing` fails if this set changes.
- License: NLM Terms and Conditions, last reviewed May 21, 2019.
  - `Male-Images/README` points to them explicitly, and `download.sh` checks that pointer.
  - `getting_data.html` says they replaced the NLM Data License in July 2019 and that no registration is required.
  - The Terms impose no fees, require the attribution "Courtesy of the U.S. National Library of Medicine", forbid implying endorsement, and require redistributors to either keep the data current or state that it may not be current. They place no restriction on how the data is used.
  - The README carries both the attribution and the data-currency notice.
- Sensitivity: the material is de-identified gross anatomy of one donated cadaver, which NLM has distributed openly since 1994. No donor metadata is collected; the only in-frame text is the slice label and a Kodak gray scale card.

## Shape and conversion

- Natural record: one `a_vmNNNN.raw.Z`, i.e. one 1 mm axial slice photograph.
- Decode steps:
  1. Check the Unix `compress` header `1f 9d 90` (block mode, 16-bit maximum code width).
  2. LZW-decode with the pure-stdlib `scripts/unlzw.py`.
  3. Require exactly 7,471,104 = 3x2048x1216 bytes. The image is planar RGB24 with no header, as `Fullcolor/README` states: "RGB 24 BIT NON INTERLEAVED", "Header size: NONE".
- Output: bytes [0, 2,490,368), the red plane in 1216 rows x 2048 columns row-major, written unchanged as uint8.
- Not applied: colour conversion, cropping, windowing or rescaling.
- Green and blue are not emitted. A pre-build Strict v2 probe found them to be sibling clones of each other, and red to be distinct from both.
- The selected placeholder `a_vm2426` is downloaded and validated, then skipped (not substituted) after build (Python decoder) and verify (`gzip -dc`) each confirm that all decoded bytes are zero. This leaves one 30 mm gap (a_vm2411 to a_vm2441); every other gap is 15 mm.

## Accepted output

- Primary series: `cryosection_red_plane_u8`, uint8, little-endian (declared)
- Samples: 125 (126 selected minus 1 blank placeholder)
- Values per sample: 2,490,368 (shape [1216, 2048])
- Primary values and bytes: 311,296,000
- Slice range: a_vm1001 to a_vm2876
- Per-slice statistics: min 0, max 241–255, 231–247 distinct values, mode share 0.029–0.186, mean 19.7–74.4
- Aggregate decoded SHA-256 in index order: `1bea72f1cfb68076b55d5e492e3650183fbeff3f2c7b815e58fd0f73d34c5120`
- Strict v2: OK.
  - Own best ratio 2.456 (`zl.sparse_num`); production gap -5.65%.
  - Nearest family: tr_ood `vg2_issn_saturn_raw_dn_u8`, at fdist 0.1347, d_bf 0.110, c_top3 0.116, so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I re-ran `gate.py`: PASS with no warnings (125 samples, median 2,490,368 values).
- **Verify:** I ran `verify.sh` myself: exit 0, `verify_ok samples=125 bytes=311296000 decoder=gzip-dc`. Every sample was re-derived with `gzip -dc` (independent of the build decoder) and compared byte-for-byte, along with the sizes, sha256 against the pin, the download record and the index, the index statistics recomputed from stored bytes, uniqueness and the manifest totals.
- **Local-only build:** `build.sh` and the scripts contain no network calls.
- **Pins and listing:** all 126 `slices.tsv` rows carry a 64-hex sha256 and match the first-download record exactly. I re-ran `check-listing` against the local listing: `listing_ok files=1878 selected=126 selected_bytes=526251873`.
- **Bytes:**
  - Index statistics across all 125 rows are as listed above. Mode values are 0 (dark surround) in 55 slices, otherwise the gel level 12–25.
  - Sampled slices: H0 4.3–7.1 bits, delta entropy 2.4–3.8 bits, zlib 1.6–3.0x.
  - Neighbour differences are about 1–3.5 against about 14–55 for random pairs, which confirms the row-major layout.
  - I rendered a_vm1151 (skull base) and a_vm1601 (abdomen with forearms) to downsampled PNGs. Both show genuine anatomy in the gel block with the gray scale card and slice label.
- **Rights:** I fetched the Terms and Conditions page and `getting_data.html` myself, and read the downloaded `Male-Images/README` and `Fullcolor/README`. The Fullcolor README's "written license agreement" wording is the superseded pre-2019 regime.
- **Novelty:** `novelty.py --type/--instrument/--archive` returned 0/0/0. The term search found only this candidate and no downstream hits. The `--url` mode crashed inside `novelty.py` on an unrelated recipe URL (IPv6 parse error), so I covered it with a grep of `datasets/*/manifest.toml`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv`: no Visible Human, lhncbc or cryosection recipe.
