# CaFFe glacier calving-front zone label maps (uint8): development

## Outcome

Accepted `pangaea_caffe_glacier_calving_zone_labels_u8`. CaFFe is the calving-front benchmark by Gourmelon et al. (ESSD 14:4287, 2022), published on PANGAEA as doi:10.1594/PANGAEA.940950. The recipe collects its expert-delineated glacier zone label maps.

This is the first glacier or calving-front label material in the local corpus or downstream. It falls in the existing segmentation-label-map modality, so its novelty is new content in a known modality, not a new modality.

Each value is the class a glaciologist assigned to one SAR pixel:

| code | class |
|-----:|-------|
| 0 | no information |
| 64 | rock outcrop |
| 127 | glacier |
| 254 | ocean incl. ice mélange |

The glacier/ocean boundary is the calving front.

## Source and rights

- Source: PANGAEA 940950 `data_raw.zip`.
  - 2,858,650,015 bytes, Last-Modified 2022-02-10, ETag `62055b86-aa63899f`.
  - Central directory: 394,711 bytes at offset 2,858,255,282, 2,735 entries.
  - CD+EOCD tail sha256 `c15076f4387ebbf05b52b29fdf369ea8063968f0c63622236095ea8240ed007b`.
- License: CC BY 4.0.
  - The PANGAEA JSON-LD gives `license` = `https://creativecommons.org/licenses/by/4.0/`, `isAccessibleForFree` = true, `conditionsOfAccess` = `unrestricted`.
  - Its only distribution object is exactly `data_raw.zip`.
- Only the authors' zone label PNGs are fetched. The SAR amplitude PNGs (2.83 GB, copyright DLR/ESA/CSA/JAXA) are never downloaded.
- Download: the CD tail plus 86 member byte ranges, 3,745,304 bytes.
  - Each range must return HTTP 206 with an exact Content-Range.
  - Each member is checked against the local-header name, method and length, the CD's CRC32 and uncompressed size, and the pinned IHDR width and height.

## Shape and conversion

- Natural record: one complete scene zone map, `data_raw/zones/{train,test}/*_zones.png`.
  - Emitted as h×w uint8, row-major, one `.u8` file per map.
  - No crop, tile or remap.
- Decode (pure stdlib):
  1. Inflate the raw-deflate member and check its CRC32.
  2. Check the PNG chunk CRCs. Require 8-bit depth, colour type 0 and no interlace.
  3. Concatenate all IDAT chunks, inflate, and require exactly (w+1)·h bytes.
  4. Undo the scanline filters. All 5 types are self-tested on synthetic multi-IDAT PNGs; the source uses only Sub.
- The build fails on any value outside {0,64,127,254} and on constant maps.
- Selection: the 681 maps are sorted by basename and every 8th (index % 8 == 0) is kept.
  - All 681 maps total 3,547,933,532 px.
  - Stride 8 was chosen to land near 450 MB; stride 7 would be about 515 MB and stride 3 about 1.18 GB.
- Pixel spacing varies by mission (6–20 m), so blob scale differs between maps. The code legend and the annotation process are the same throughout.

## Accepted output

- Primary series: `caffe_zone_label_u8`, uint8, little-endian, native_numeric.
- Samples: 86 maps, 70 train and 16 test.
- Values and bytes: 452,701,914.
- Sample size: min 154,710 px (Mapple ERS 405×382), median 5,857,180 px, max 9,856,848 px (Crane TSX 3561×2768).
- Glaciers: JAC 20, DBE 17, SI 16, COL 9, Jorum 9, Crane 8, Mapple 7.
- Missions: TSX 45, ENVISAT 10, RSAT 8, TDX 6, S1 6, ERS 6, PALSAR 5.
- Aggregate histogram: 0 = 36,233,603 (8.0%), 64 = 68,536,938 (15.1%), 127 = 255,997,087 (56.5%), 254 = 91,934,286 (20.3%).
- Maps with one value at 80% or more: 0 (the highest dominant fraction is 0.782).
- Aggregate sha256: `7c8f4d6dbae2af5cdc4ae4d0d4fa852e10759a9064ae623cf5c4a30cac4cde54`.
- Strict v2: OK.
  - best_bf 1401.8, top op `zl.range_pack`, gap_pct -8.21.
  - Nearest family: `tr_ood:coco_panoptic_category_id_u8`, fdist 0.1617, best_bf 79.1, d_bf ln 2.87, c_top3 1.02. Not a clone.
  - The redundant, sibling, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself; it passed in 21.5 s. It re-applied the PNG forward filter to every row of all 86 maps and matched the source IDAT byte for byte.
- **Independent decode:**
  - A script of my own, not using the recipe modules, parsed the local header, inflated, and unfiltered generically.
  - Mapple_2007-02-05_ERS and DBE_1997-01-29_ERS match both the sample files and the index sha256.
  - ASCII thumbnails show coherent rock, glacier and ocean regions, a calving front, and no-information swath edges.
- **Byte statistics:**
  - All 86 sha256 values are unique.
  - Per-map zlib ratio runs from 37x (ERS, ENVISAT, S1) through 75–116x (TSX, TDX, RSAT) to 299x (JAC TSX).
  - Horizontal transitions run 1.4–21.7 per row. All 12 code-adjacency pairs occur.
- **Near-duplicates:**
  - Consecutive same-frame maps differ in 0.6–29% of pixels (JAC 1.4–6.7%).
  - Compressing a map after its predecessor saves essentially nothing with zlib.
  - These are repeat acquisitions with moving fronts, not copies.
- **Rights:** I fetched the PANGAEA JSON-LD myself and confirmed CC BY 4.0 on the exact `data_raw.zip`. A grep found no credentials in any script. `build.sh` reads only local `.data/downloads` files.
- **Novelty:**
  - `novelty.py --terms` (caffe, calving, glacier, 940950, terrasar) and `--type`/`--instrument`/`--archive` find no CaFFe, calving or glacier-label material locally or downstream.
  - `--url` crashes on an existing malformed recipe URL ('Invalid IPv6 URL'). A manual manifest grep shows the download.pangaea.de host only in the unrelated dataset 972062 (ApRES).
  - I relabelled novelty from the card's `new_modality` to `new_content_same_modality`, because segmentation label maps already exist at 8 bits.
- **Homogeneity:** I accept mixed pixel spacing. The legend, generation process and unit are identical, and resolution variation is normal within segmentation-label families.
