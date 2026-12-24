# FIVES fundus green-channel uint8 development

## Outcome

Accepted `hf_tyluan_fives_topcon_fundus_green_channel_u8`. Each sample is the green colour plane of one colour retinal fundus photograph from the official FIVES test split (Jin et al. 2022, Sci Data 9:475). The photographs were taken with a Topcon TRC-NW8 tabletop fundus camera, 50° field of view, macula-centred, at the Ophthalmology Centre of the Second Affiliated Hospital of Zhejiang University, 2016–2021.

This is the corpus's first retinal fundus photography: nothing comparable exists locally, in the registry, or in the downstream corpus. The vocabulary already has 8-bit camera photograph planes (`natural_image_rgb`, `histology_rgb_image`), so the novelty is a new source and clinical modality, not a new byte-level modality.

The acceptance came after one repair cycle. The first build was clean but disclosed nothing about burned-in camera text. In 174 of 199 frames the top-left corner carries a white glyph fragment: the crop-truncated trailing character of the camera's Chinese overlay, apparently the patient-name field. The manifest also falsely said no patient metadata existed. The repair blanks a guarded fixed box and corrects the safety documentation.

## Source and rights

- **Source:** Hugging Face mirror `tyluan/FIVES`, revision `78b64b74f6ed9baa533fcacbbe99bb7dcd41d517`, file `data/test-00000-of-00001.parquet`.
- **Bytes:** 427,415,248
- **SHA-256:** `6d2cfff93b642b0cf2baa79e5bdd048e32277540a27633b6191de6dd989dba4f`, equal to the git-lfs oid.
- **Licence of record:** CC BY 4.0. The DataCite record for figshare `10.6084/m9.figshare.19688169.v1` lists rightsList "Creative Commons Attribution 4.0 International", SPDX `cc-by-4.0`. The mirror card at the pinned revision repeats `license: cc-by-4.0` and cites the deposit and the paper.
- **Why the mirror:** figshare returns 403 through this environment's proxy. The mirror repacks the deposit's PNG files into parquet (HF Image feature). A byte comparison against figshare was not possible; PNG is lossless.
- **Safety:** `contains_sensitive_data = true`. `contains_personal_data = false` holds only because of the redaction, and the manifest says so explicitly.

## Shape and conversion

- **Natural record:** one complete fundus photograph (2048x2048, 8-bit RGB PNG) per sample.
- **Parquet reading:** pure-stdlib reader (thrift footer, PLAIN BYTE_ARRAY pages, UNCOMPRESSED/SNAPPY).
- **PNG decoding:** strict decode (CRCs, IHDR 2048x2048 / depth 8 / colour type 2 / no interlace, filters 0–4). The stored green byte of every pixel is kept unchanged, row-major. Red and blue are sibling planes and are not emitted.
- **De-identification:** the box at rows 0–111 × cols 0–63 (7,168 px, 0.17%) is set in every frame to the frame's own aperture background.
  - The fill is the modal value of rows 112–175 × cols 0–63, smaller value on ties, fatal if above 4.
  - Guard, fatal: rows 112–175 × cols 0–63 and rows 0–111 × cols 56–63 must all be ≤ 8.
- **Upstream duplicate:** `test_48_A` is byte-identical to `test_32_A` and is pinned and dropped. Any other duplicate is fatal.
- **Degeneracy checks:** a constant plane, fewer than 32 distinct values, a modal value above 60%, or less than 40% non-zero pixels is fatal.
  - The floor was lowered from 64 to 32 because redaction removed the anti-aliased glyph levels from the darkest real frame, test_113_G.

## Accepted output

- Series `fives_test_fundus_green_u8`: 199 samples, `uint8`, shape `[2048, 2048]`.
- Primary values = bytes: 834,666,496. Every sample has 4,194,304 values, so median = min = max.
- Diagnosis groups: AMD 49, diabetic retinopathy 50, glaucoma 50, normal 50.
- Per-frame statistics:
  - zero fraction 0.16–23.6% (mean 9.76%)
  - distinct values 60–256
  - modal fraction at most 23.6%
  - mean 10.7–104.8
- Overlay redaction:
  - 604,711 changed pixels in total, 0–6,754 per frame, median 3,256
  - 12 frames unchanged
  - fill 0 in 158 frames, 1 in 41
- Aggregate SHA-256: `09803473dc68738560cefd9c41c8c02c7da319631d86243d6f20d759ee5bddfb`
- Strict v2 (driver): verdict OK.
  - best_bf 4.63, top op `zl.delta_int`, gap −1.24%
  - nearest family `cassini_issna_table8_full_dn_u8` at fdist 0.357 (d_bf 0.15)
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself, exit 0. Selftest covers 141 PNG round-trips, 12x2 malformed rejections, 3 parquet cases, 4 redaction cases and 6 guard rejections. The independent re-derivation of all 199 planes is byte-equal, and the pinned aggregate matches.
- **Redaction, read from the stored bytes:**
  - The box is uniform in all 199 frames, and the totals and fill histogram match the repair instructions exactly.
  - Nothing bright is left outside the box: rows 0–111 × cols 64–191 peak at 5, and rows 112–255 × cols 0–191 peak at 4.
  - The TR, BL and BR 160×160 corners peak at 5, 4 and 3.
  - An outline scan found only a faint camera spot (peak 15–23) near row 1980, col 235, which is not text.
- **Darkest frame:** test_113_G is a real underexposed photograph (smooth histogram up to 59, disc and vessels visible). The next-lowest distinct counts are 82, 82 and 91.
- **No JPEG blocking:** 8-pixel-phase difference means in the retinal field are flat across 8 frames spread across the set.
- **Rights:** I fetched the DataCite JSON (CC BY 4.0) and the HF README at the pinned revision. The scripts contain no credentials, and the index carries only dataset filenames.
- **Novelty:** checked with `novelty.py` (`--terms`, `--type`, `--instrument`, `--archive`, `--vocabulary`). `--url` crashes on an IPv6 urlparse bug in this checkout, so URL matching was covered by the terms.
