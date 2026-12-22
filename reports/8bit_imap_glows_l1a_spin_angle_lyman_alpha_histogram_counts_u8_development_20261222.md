# IMAP GLOWS L1A spin-angle Lyman-alpha histogram counts uint8 development

## Outcome

Accepted `imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8`. It holds the onboard-accumulated Lyman-alpha (121.6 nm) photon counts of the GLOWS spinning photometer on NASA's IMAP: 3600 spin-angle bins of 0.1 deg per block, each summed over 8 spins. They are kept as native 8-bit bin counts, one spacecraft pointing per sample.

This family is distinct from the accepted `imap_glows_l1a_de_photon_subsecond_ticks_u32`. That recipe decodes the separate `de` product (per-photon 2 MHz sub-second clock ticks, a timing quantity). This recipe decodes the `hist` product: onboard spin-phase-binned brightness profiles of the interplanetary hydrogen glow. They are different SDC files, a different quantity and a different width. It is the first 8-bit IMAP family.

## Source and rights

- Source: IMAP Science Data Center, `https://api.imap-mission.com/query?instrument=glows&data_level=l1a&descriptor=hist`. On 2026-12-22 it listed 619 released files for 255 pointings. Each file is downloaded through `/download/<file_path>`, which redirects (302) to a presigned S3 URL.
- Pinned set: 66 files, the highest v001 minor version per pointing, every 3rd of the 198 science-HV pointings 128..326 (2026-01-17..2026-07-30), selected without looking at content. They total 174,247,854 bytes. Size, S3 MD5 ETag and Last-Modified are pinned in `sources.tsv` (SHA-256 `1fa7cd78...`).
- License: CC0-1.0 under the NASA Science Data license for NASA-led missions. The page reads: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." IMAP is a NASA STP mission. The in-file `Rules_of_use` and `Acknowledgement` are pinned, and the latter is an attribution courtesy. A SPASE IMAP record lists CC0-1.0. The basis is the same as for the three accepted IMAP recipes.

## Shape and conversion

- Natural record: one L1A `hist` CDF per pointing (about 1 day, about 720 blocks).
- Sample: the kept blocks in stored order, each block's 3600 bins in stored order.
- Conversion: `histogram` (CDF_UINT2 [3600], VALIDMIN 0, VALIDMAX 255, FILLVAL 65535) is written as uint8 with values unchanged. A kept value above 255 is fatal.
- Native width: the bin counters are 8-bit. VALIDMAX is 255, and in blocks carrying onboard flag bit 4 (`is_overexposed`) the bright-star bins wrap modulo 256, e.g. `24 253 240 21 0 31 241` in pointing 138.
- Block policy, in this order:
  - drop ground-generated blocks;
  - drop blocks whose bin count is not 3600;
  - drop blocks whose spin count is not 8;
  - drop blocks with any onboard flag bit other than 5 or 6. Overexposed blocks fall here.
  - drop blocks whose bin sum differs from number_of_events. This never fires: number_of_events equals the bin sum in every block.
  - drop blocks whose HV is more than 8 encoded units from the pointing's modal HV.
- Pointing policy: the modal HV must be at least 1600, at least 200 blocks must be kept, and at most 0.1% of the kept bins may be zero.
- Commissioning pointings 47..126 (HV 1349/1426, about 3x lower counts) are excluded.

## Accepted output

- Pinned pointings: 66. Samples: 64. Pointings 138 and 174 are dropped because every block is overexposed.
- Kept blocks: 45,239. Dropped blocks in kept pointings: 480 `onboard_flag` (470 in pointing 141, which keeps 253) and 129 `hv_off_mode` (125 in pointing 301 at the old 1617 HV setting).
- Primary values = bytes: 162,860,400.
- Sample size: minimum 910,800, median 2,595,600, maximum 2,613,600 values.
- Value range: 9..255, no zeros. 46 bins hold exactly 255, all genuine counts. Per-sample mean 66.5-88.8, per-sample max 139..255.
- Modal HV: 1617 in 55 samples, 1693-1694 in 9. The count levels are unchanged between the two settings.
- Aggregate decoded SHA-256 (samples in index order): `0d2140a8076e4c5732592ecdfed9fa64831e9b839f894674c63038f5b89d8fa2`.
- Strict v2: OK. Best ratio 1.391 (`zl.range_pack`), gap_pct -2.31. Nearest is `tr_ood:mxene_aerogel_microct_slice_u8` at fdist 0.174 and d_bf 0.103. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run myself, exit 0. The selftest passed, and the independent MiniCDF re-derivation matched all 64 samples byte for byte, along with the 2 pointing drops.
- `download.sh` is unchanged since its run. `glows_hist.py` was edited afterwards for the overexposure policy, so I re-ran its current `validate` and `md5` on all 66 files: every MD5 matches, 64 return 0, and 138 and 174 return 2. download.sh keeps files that return 2, so a re-run would succeed on identical bytes.
- Bytes:
  - all 64 SHA-256 digests are distinct;
  - pooled mode share is 1.66%;
  - H0 is 5.5-7.0 bits;
  - the variance around each pointing's mean 3600-bin profile, divided by the profile, is 0.97-1.01, i.e. Poisson photon counts;
  - 0 kept values fall more than 6 sigma below a bright (above 120) profile, so no wrap leaks into the output;
  - the kept 255s sit in runs of about 200-250 where the profile is about 232.
- Raw CDFs: the flag-16/80 blocks of pointings 138, 141, 174 and 295 show the modulo-256 wraps. `number_of_events` always equals the bin sum, so the event-sum rule is only a consistency check.
- Rights: I opened the downloaded license page and the SPASE record and confirmed the CC0 text. The download log shows `query ok` with every pinned file listed as released. No credentials in any script.
- Novelty: the terms, type, instrument and archive queries, plus a grep of all manifests for the `api.imap-mission.com` host, find only the 3 accepted IMAP recipes (16 and 32 bits, other products). The `novelty.py --url` mode crashes on a stored recipe URL (Invalid IPv6 URL), a tool bug and not a property of this candidate.
- Caveat noted: pointing 141 is a censored subset. Only the blocks whose bright bins stayed at or below 255 survive. The kept values are still true counts.
