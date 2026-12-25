# NLM Visible Human Male, full-colour cryosection photographs, red plane, uint8

**Courtesy of the U.S. National Library of Medicine.**

This recipe collects whole axial cryosection photographs of the Visible Male from
the NLM Visible Human Project. In 1994 the frozen cadaver block was milled away
1 mm at a time on a cryomacrotome, and after each cut a CCD camera photographed
the exposed face at 2048 x 1216 pixels, 0.33 mm per pixel, 24-bit colour. Each
sample is the **red channel of one complete slice**: 1216 rows x 2048 columns of
native uint8 values, row-major, exactly as stored by NLM after lossless
decompression.

Data-currency notice (required by the NLM Terms for redistributors): this
collection is a pinned snapshot taken on 2026-12-25 and **may not reflect the
most current or accurate data available from NLM**. The authoritative copy is at
https://www.nlm.nih.gov/research/visible/getting_data.html. NLM does not
endorse this collection.

## Source and version

- Server: `https://data.lhncbc.nlm.nih.gov/public/Visible-Human/Male-Images/`, a
  Go-style HTML index. Directory listings need the explicit `index.html` suffix.
- `Fullcolor/README` gives the format: frame size 2048,1216; pixel size
  .33mm,.33mm,1mm; "RGB 24 BIT NON INTERLEAVED, COMPRESSED. Unix compressed";
  header size NONE; coordinate offset NONE,NONE, so frames are not cropped.
  `download.sh` content-checks these lines.
- `Fullcolor/fullbody/index.html` on 2026-12-25 listed exactly 1,878 files,
  `a_vm1001.raw.Z` .. `a_vm2878.raw.Z`, contiguous, 7,880,296,071 B in total,
  all dated 2024-08-28 (server migration). The NLM web page mentions 1,871
  sections. The count used here comes from the listing.
- Selection: every 15th file of the sorted listing, starting at a_vm1001. That
  gives 126 slices, a_vm1001, a_vm1016, ..., a_vm2876, spread evenly from the
  top of the head to the feet (skull and brain, neck, thorax, abdomen, pelvis,
  thighs, legs, feet). The selection totals 526,251,873 B. `scripts/slices.tsv`
  pins every file's size and sha256. 8 sha256 values were probed during
  authoring; the rest were recorded at the first download (2026-12-25) and
  copied into the table. `download.sh`
  re-parses the listing and fails if the population, the selection or any
  pinned size changes.
- Upstream blank placeholders: the listing contains 12 files of only 5,454 B,
  `a_vm2424` .. `a_vm2435`. Each one decodes to 7,471,104 zero bytes, so there is
  no photograph in them. This accounts for part of the gap between the 1,878
  files and NLM's "1,871 sections". The every-15th selection hits one of them,
  `a_vm2426`. It is downloaded and validated like the others, then **skipped**,
  not substituted, once build (Python decoder) and verify (`gzip -dc`) have each
  confirmed that every decoded byte is 0. `check-listing` fails if the
  placeholder set or its size ever changes. Realized scope: **125 slices**.
- Excluded: the region subdirectories (head/thorax/abdomen/pelvis/thighs/legs,
  which are overlap copies of the same slices), the 70mm film scans (different
  instrument and resolution), the PNG_format copies, radiology (CT/MRI) and all
  Female data (a different specimen, 0.33 mm spacing, 1995).

## License and sensitivity

`Male-Images/README` says: "Image data usage is approved in accordance with
the conditions as stated in the NLM Terms and Conditions at
https://www.nlm.nih.gov/databases/download/terms_and_conditions.html".
`getting_data.html` says: "As of July 2019, the NLM Data License has been
replaced by Terms and Conditions. No registration is required to access data
available from NLM's FTP servers." The older `Fullcolor/README` still refers
to "the written license agreement", which that 2019 change replaced.

The Terms (last reviewed May 21, 2019) say:

> No charges, usage fees or royalties are paid to NLM for this data. Users of the data agree to:
> acknowledge NLM as the source of the data by including the phrase "Courtesy of the U.S. National
> Library of Medicine" in a clear and conspicuous manner, not indicate or imply that NLM has endorsed
> its products/services/applications. Users who republish or redistribute the data (services,
> products or raw data) agree to: maintain the most current version of all distributed data, or make
> known in a clear and conspicuous manner that the products/services/applications do not reflect the
> most current/accurate data available from NLM.

The Terms contain no field-of-use restriction. The attribution and the
data-currency notice appear at the top of this README.

Sensitivity: the images show a single donated human cadaver. The material is
de-identified gross anatomy (axial cross-sections). NLM has distributed it
openly since 1994, and it is widely redistributed in education and research.
The recipe collects no donor records or metadata, only slice numbers. Treat
the material respectfully.

## Decode

- Each `.raw.Z` file must start with `1f 9d 90`: Unix `compress`, block mode,
  16-bit maximum code width.
- `scripts/unlzw.py` is a pure-stdlib LZW decoder that follows ncompress/gzip
  `unlzw` behaviour:
  - codes are packed LSB-first and start at 9 bits;
  - in block mode, CLEAR = 256 and the first free entry is 257;
  - the KwKwK case is handled;
  - codes are read in groups of 8, so a group of n-bit codes is n bytes. On
    every code-width change, whether from table growth or a CLEAR, the unread
    rest of the current group is discarded.
- Validation of the decoder:
  - `vhp.py selftest` runs on every build. It uses hand-built streams covering
    KwKwK, CLEAR group padding, 9 to 10 bit growth, and rejection of an invalid
    code.
  - During authoring, 48 synthetic streams were checked against `gzip -dc`.
    They used maxbits 10, 12 and 16, random and structured data, forced CLEAR
    codes, and a full 16-bit table.
  - The 8 probed real slices decode byte-identically to `gzip -dc`, at about
    0.6 to 0.9 s per file.
- Every decoded file must be exactly 7,471,104 = 3 x 2048 x 1216 bytes,
  stored as three planes with no header: R, then G, then B. The red plane is
  bytes [0, 2,490,368). Row r occupies bytes [2048r, 2048r + 2048). It is
  written unchanged as `samples/<id>/cryosection_red_plane_u8/a_vmNNNN.bin`.

Why red only: in a pre-build Strict v2 probe, 6 slices (a_vm1091, 1361, 1601,
1811, 2141, 2591) were run with R, G and B as three separate series. All three
planes came back **OK** (no corpus clone), but G and B were sibling clones of
each other (fdist 0.038, d_bf 2.9%). Red was distinct from both: own ratio
2.38 against 2.08 for G and 2.14 for B, and production gap -4.2%. Red's
nearest corpus families were tr_ood vg2_issn_saturn_raw_dn_u8 (fdist 0.139,
d_bf 14%) and modis_mod21a2_8day_emis29_u8 (fdist 0.155, d_bf 3.8%). G and B
were not clearly more distinct, so the recipe emits one plane, red, as the
screener asked. If the final gate ever flagged red, G would be the fallback;
its nearest neighbour sat at fdist 0.169.

Observed per-slice statistics on the probed slices: min 0, max 241-255,
238-245 distinct values, mode share 3-19% (the mode is 0 at the dark
surround, or the gel/background level 13-25), mean 20-68.

## Output

- 125 samples x 2,490,368 uint8 values = 311,296,000 bytes (126 selected minus
  the all-zero placeholder a_vm2426).
- `index/<id>/samples.jsonl` has one row per slice. Besides the standard
  fields it records `shape` [1216, 2048], `source_file`, `source_sha256`,
  `slice_number`, `sha256`, and min/max/distinct/mode/mean computed from the
  stored uint8 values.
- Degeneracy rule, applied in both build and verify: if one value covers at
  least 80% of a plane, or a plane has fewer than 64 distinct values, the run
  fails. Build also rejects a flat central region.

## Verify

`verify.sh` decodes every slice again with `gzip -dc`, an LZW implementation
independent of the build's Python decoder, and compares each sample byte for
byte with the red plane. It then checks:

- size and sha256 against the pin, the first-download record and the index;
- the planar layout: red differs from green, and neighbouring pixels in both
  directions are much closer than random pixel pairs;
- every index field, and min/max/distinct/mode share from the stored bytes;
- the degeneracy rule and that no two samples are identical;
- that the exact sample set and the manifest totals match.
