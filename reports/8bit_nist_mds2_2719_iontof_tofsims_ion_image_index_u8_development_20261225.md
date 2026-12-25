# NIST mds2-2719 ToF-SIMS ion-image index uint8 development

## Outcome

Accepted `nist_mds2_2719_iontof_tofsims_ion_image_index_u8`. It collects every per-m/z time-of-flight secondary-ion mass spectrometry (ToF-SIMS) chemical image exported by IONTOF SurfaceLab for the five pharmaceutical sample scans of NIST data publication mds2-2719 (Forbes, Gillen, Souna, Lawrence, 2022). These are the scans used in *Pharmaceutical polymorph identification and multicomponent particle mapping with non-negative matrix factorization*.

The material is molecular secondary-ion imaging of organic crystals and particles. The local corpus already has SIMS-type ion imaging at 8 bits: `bia_sbiad873_combplex_mibitof_raw_ion_counts_u8`, which images metal-tagged tissue as unit-step raw counts. The novelty is therefore new content in a known modality, not a new modality. Strict v2 nevertheless measures it as STRONG and far from every existing family.

## Source and rights

- Source: NIST Public Data Repository record `ark:/88434/mds2-2719`, version 1.0.0 (modified 2022-07-18), DOI 10.18434/mds2-2719.
- Archive: `ToF-SIMS-NMFk NIST Data Publication.zip`, 5,734,378,271 B, sha256 `95ae4a4ad873e98e880fcfb8004faf0cf083f390834fe362d48028b683531432` (from the RMM record).
- Only five contiguous byte runs holding the channel TIFFs are range-fetched: 166,547,777 B. The ZIP64 EOCD offsets and the 205,575 B central directory are pinned, CD sha256 `a797bdc7bf9bf561c19ea052ca983213042f165a40490297df3fac5bbfeabae2`.
- License: the RMM record gives `license = https://www.nist.gov/open/license` and `accessLevel = public`, with NIST as publisher. Works of NIST employees fall under 17 U.S.C. §105, and the page allows derivatives and redistribution with attribution to NIST. Three of the four authors are NIST staff. readme.txt (sha256 `8d269ee1…174f`) points to the NIST copyright and licensing statements. This is the same basis as the accepted nist_mds2_3631, 4282 and 4283 recipes.

## Shape and conversion

Each zip member is an IONTOF SurfaceLab export with this layout:
- little-endian classic TIFF with a single IFD;
- 8-bit palette (Photometric 3, 768-entry ColorMap);
- PackBits compression, one row per strip.

The recipe inflates each member and checks its CRC-32 and size. Every strip must PackBits-decode to exactly one row. The stored indices are emitted row-major with the palette not applied.

The export convention is `index = floor(count·255/M + 0.5)`, where M is the image's maximum per-pixel count. The values are therefore display-normalised export indices kept exactly as published, not raw counts. Each index row records the inferred M.

One sample is one m/z channel image. Raster sizes depend only on the scan:

| folder | raster | channels kept |
|---|---|---|
| Acetaminophen_Particles | 512² | 266 |
| IJP_Acetaminophen_Array_1 | 768² | 115 |
| IJP_Acetaminophen_Array_2 | 768² | 237 |
| IJP_Acetaminophen_Array_3 | 768² | 356 |
| Migraine_Medicine_Particles | 256² | 279 (306 − 27 dropped) |

Excluded:
- the three `(0) - 0.0` total-ion images, a different quantity (sum over masses, 248 levels);
- the three top-level Mask copies;
- all raw `.itm`/`.ita` files and other non-TIFF members.

Degenerate rule, fixed before download and applied identically by build and verify:
- drop images with fewer than 3 levels or a modal value on more than 95% of pixels;
- drop byte-identical duplicates (none were found).

## Accepted output

- Channel members considered: 1,280
- Dropped: 27, all Migraine, all for mode share above 95%
- Primary samples: 1,253
- Primary values: 505,610,240
- Primary bytes: 505,610,240
- Sample sizes: 65,536 / 262,144 / 589,824 values; median 589,824
- Distinct levels per image: 3–30, median 9; inferred M 2–29
- Aggregate zero fraction 0.506; median mode share 0.62; 322 samples with mode share ≥ 0.8
- Aggregate decoded SHA-256, samples concatenated in index order: `eda71e01e874bfe79cdb7a965b6347be5edf67f120c67c5b89b0f58ba5730184`
- Strict v2: STRONG. best_bf 13.82 (top op `zl.divide_by_gcd`, from the per-image lattice), gap_pct −4.95. Nearest is `hf_pivtools_turbulent_channel_synthetic_particle_images_u8`: fdist 0.4287, d_bf 1.28, c_top3 0.51, not a clone. No redundant series and no sibling clones.
- Fill warning (sampled max mode share 0.936): accepted as natural. Particle scans are mostly bare substrate and weak channels are sparse; the share is capped by the 95% rule.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: verify ok, 1,253 samples, 505,610,240 bytes, 27 dropped of 1,280.
- verify.py imports only the standard library and none of the build code. build.sh and selftest.py make no network calls. download.latest.log shows the driver run validating the RMM license and all five runs.
- Lattice check on the bytes: no pixel is off the lattice `floor(k·255/M + 0.5)` in any sampled image. 1,195 of 1,253 images occupy all M+1 lattice points. Recovered count histograms are Poisson-like. The arrays have a hard count ceiling at M=20 (85 images), consistent with a per-pixel count limit.
- Spatial sanity: low-res renders show the printed 10×10 spot array and particle blobs. Neighbour-pixel equality exceeds chance.
- Near-duplicates: across channels of one scan, 32×32 block correlation reaches up to 0.999 because the layout is shared. Pixel-level recovered counts agree on only 11–23% of nonzero pixels, so the channels are independent images, not duplicate exports.
- Rights: I read the RMM JSON (license, accessLevel, authors, publisher) and fetched nist.gov/open/license. There are no credentials in the scripts and no personal data in the output.
- Novelty: `novelty.py` term search found only MIBI-TOF via 'secondary ion' and no downstream hits. `--type/--instrument/--archive` returned 0/0/0. `--url` crashes on an unrelated stored URL (a tool bug), so I grepped the source id across datasets/, attempts/ and the ledger instead: no prior use.
