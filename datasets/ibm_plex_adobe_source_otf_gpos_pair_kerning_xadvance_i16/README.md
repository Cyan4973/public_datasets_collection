# IBM Plex static OTF GPOS pair-kerning XAdvance (int16)

Designer kerning: the signed horizontal advance corrections in OpenType GPOS
pair-positioning lookups, decoded from the 48 static CFF `.otf` fonts of IBM
Plex Sans, Plex Sans Condensed and Plex Serif. Values are font units at
unitsPerEm 1000. Each sample is one font file.

> **Scope note on the id.** The candidate id mentions Adobe Source fonts, but
> the realized scope is **IBM Plex only**. The Source Sans 3 and Source
> Serif 4 kerning tables are about 78% zeros and hold interpolated arbitrary
> integers. Plex is a different regime, with 35–51% zeros, and its master
> instances sit mostly on a 5-unit lattice. Following the homogeneity policy
> (do not mix regimes to raise the count), Source was dropped and is not
> downloaded.

## Source

Three pinned IBM/plex GitHub release assets (OFL 1.1, `LICENSE.txt` bundled
in every zip and checked by download/verify):

| tag | asset | bytes | SHA-256 |
|---|---|---|---|
| `@ibm/plex-sans@1.3.6` | ibm-plex-sans.zip | 10,159,915 | a52bd405…5de1 |
| `@ibm/plex-sans-condensed@2.3.1` | ibm-plex-sans-condensed.zip | 9,612,300 | baefcf09…ed86 |
| `@ibm/plex-serif@2.0.0` | ibm-plex-serif.zip | 9,272,432 | c006b095…1f1e |

The digests are the ones GitHub publishes on
`releases/expanded_assets/<tag>`, and a probe download on 2026-12-23
confirmed them. Full values are in `scripts/resources.tsv`. Total download is
29,044,647 bytes.

Only `<family>/fonts/complete/otf/*.otf` is used: 16 fonts per family, 8
weights (Thin, ExtraLight, Light, Text, Regular, Medium, SemiBold, Bold), each
upright and italic. The fonts are deduplicated by SHA-256; all 48 are unique.
TTF, WOFF, WOFF2, EOT and split subsets are ignored. Out of scope:

- Plex Mono (monospace, no pair kerning)
- the Plex variable fonts
- the non-Latin Plex families (Arabic, Hebrew, Thai, Devanagari, JP, KR,
  SC/TC), which use other positioning

## Decode (`scripts/gpos_kern.py`, pure stdlib)

1. Read the sfnt directory. The flavour must be `OTTO` (CFF), and
   `head.unitsPerEm` must be 1000.
2. Walk the GPOS LookupList in stored order. Keep lookups of type 2, plus
   type 9 Extension lookups whose subtables wrap type 2. Walk their subtables
   in stored order.
3. Every PairPos subtable must have `valueFormat1 == 0x0004` (XAdvance only)
   and `valueFormat2 == 0`. Anything else, such as XPlacement, YAdvance,
   device tables or a second value record, makes the build fail. No
   subtable is skipped silently. ValueRecord sizes come from the popcount
   of both formats.
4. Format 1: PairSets are read in coverage order, and the PairValueRecords
   inside each in stored order. The parser checks that the pairSet count
   equals the coverage count and that secondGlyph values ascend.
5. Format 2: the full `class1Count x class2Count` matrix is read row-major,
   with zeros included and no deduplication. The parser checks that no
   ClassDef value reaches the class count.
6. Each XAdvance is read as a big-endian FWORD and written as little-endian
   int16 to `<FontName>.i16le.bin`.

In every Plex font, GPOS holds 3 PairPos lookups and 4 MarkBase lookups,
which are not emitted. Each PairPos lookup has 4 subtables in the order
Format 1, Format 1, Format 2, Format 2. The stream therefore interleaves
pair records and class matrices in lookup order. Per-subtable counts are in
`filtered/<id>/ingest_stats.json`. None of these fonts uses an Extension
lookup, but that path is implemented and covered by the self-test.

## Realized output

- 48 samples, 973,011 int16 values, 1,946,022 bytes.
- Per font: 18,498–21,110 values, about 4k from Format 1 and about 15–16k
  from Format 2.
- Value range -240..145 over all fonts; the most common value is 0, at
  35–51% per font.
- Master fonts (Thin, Regular, Bold and their italics): 80–99% of values are
  multiples of 5.
- Interpolated fonts (ExtraLight, Light, Text, Medium, SemiBold): 55–65% are
  multiples of 5, about the chance level given the zero share.
- Neighbouring interpolated weights share structure (the same class
  matrices) but few nonzero values. For example, Medium and SemiBold have
  only about 10% of aligned cells both equal and nonzero.

## Verification

`verify.sh` runs the parser self-test on a synthetic GPOS. The table includes
a SinglePos lookup (which must be ignored), PairPos Format 1, an Extension
wrapping PairPos Format 2, and PairPos Format 2 with coverage format 2. The
test also requires the parser to reject XPlacement, YAdvance, valueFormat2,
UPM 2048 and TrueType-flavoured fonts.

`verify.sh` then runs `scripts/verify_kern.py`, a separately written decoder.
It re-checks:

- the zip pins and the license text
- each sample against the decoder's output, byte for byte, plus its SHA-256
- the index fields, with min/max computed from the stored int16
- the stats file and the manifest totals

It rejects any sample that has fewer than 1,000 values, fewer than 20
distinct values, a constant value, or one value filling at least 80% of it.

## Scripts

`download.sh` uses curl, is resumable, and has stall limits instead of a
max-time. It validates size, SHA-256, zip integrity, the license text and
the 16 static OTFs per zip. `build.sh` and `verify.sh` work offline. All
scripts honour `DATA_DIR` and log under `$DATA_DIR/logs/<id>/`.
