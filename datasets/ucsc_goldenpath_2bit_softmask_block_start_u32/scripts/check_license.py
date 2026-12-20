#!/usr/bin/env python3
"""Check the UCSC rights texts fetched by download.sh.

- genome.ucsc.edu/conditions.html: the free-use statement.
- genome.ucsc.edu/goldenPath/credits.html: per-assembly "Data use" phrase
  (pinned in assemblies.tsv) and the absence of the Toronto-statement /
  Baylor-restriction wording for the kept species' phrases.
- bigZips/README.txt of every assembly: the RepeatMasker + TRF soft-masking
  statement and a GenBank / free-use statement.
- Fatal guard: no kept README may contain 'reserve the right to publish' or
  'Toronto', and the 1,500 normalized characters of credits text following the
  pinned phrase may not contain 'Toronto', 'reserve the right' or
  'conditions of use' (all case-insensitive).
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from twobit import read_assemblies  # noqa: E402

MASK_PHRASE = ("RepeatMasker and Tandem Repeats Finder (with period of 12 or less) "
               "are shown in lower case")
MASK_PHRASE_OLD = ("Repeats from RepeatMasker and Tandem Repeats Finder (with period "
                   "of 12 or less) are shown in lower case")
GENBANK_PHRASE = "NCBI places no restrictions on the use or distribution of the GenBank data"
FREE_DIR_PHRASE = "All files in this directory are freely usable for any purpose"
CONDITIONS_PHRASE = ("The sequence and annotation data displayed in the Genome Browser "
                     "are freely available for any use")
# Reservation / Toronto-style wording that excludes an assembly (case-insensitive).
# This is how susScr11, rheMac10 and calJac4 were excluded; the guard makes the
# standard mechanical for every kept assembly.
README_FORBIDDEN = ["reserve the right to publish", "toronto"]
CREDITS_FORBIDDEN = ["toronto", "reserve the right", "conditions of use"]
CREDITS_WINDOW = 1500  # normalized characters following the pinned credits phrase


def norm_text(path, html=False):
    t = open(path, encoding="utf-8", errors="replace").read()
    if html:
        t = re.sub(r"<[^>]*>", " ", t)
    return re.sub(r"\s+", " ", t)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--assemblies", required=True)
    p.add_argument("--download-dir", required=True)
    a = p.parse_args()
    bad = []
    cond = norm_text(os.path.join(a.download_dir, "ucsc_conditions.html"), html=True)
    if CONDITIONS_PHRASE not in cond:
        bad.append("conditions.html lacks free-use statement")
    credits = norm_text(os.path.join(a.download_dir, "ucsc_credits.html"), html=True)
    for row in read_assemblies(a.assemblies):
        asm = row["assembly"]
        ph = row["credits_phrase"]
        if credits.count(ph) != 1:
            bad.append("%s: credits phrase not found exactly once: %s" % (asm, ph))
        else:
            i = credits.find(ph)
            window = credits[i:i + CREDITS_WINDOW].lower()
            for w in CREDITS_FORBIDDEN:
                if w in window:
                    bad.append("%s: credits text after the data-use phrase contains '%s'" % (asm, w))
        readme = norm_text(os.path.join(a.download_dir, asm, "README.txt"))
        for w in README_FORBIDDEN:
            if w in readme.lower():
                bad.append("%s: README contains reservation wording '%s'" % (asm, w))
        if MASK_PHRASE not in readme and MASK_PHRASE_OLD not in readme:
            bad.append("%s: README lacks RepeatMasker+TRF soft-mask statement" % asm)
        if "WindowMasker" in readme:
            bad.append("%s: README mentions WindowMasker masking" % asm)
        if GENBANK_PHRASE not in readme and FREE_DIR_PHRASE not in readme:
            bad.append("%s: README lacks GenBank/free-use statement" % asm)
        print("license_ok %s" % asm if not any(b.startswith(asm + ":") for b in bad)
              else "license_bad %s" % asm)
    if bad:
        for b in bad:
            sys.stderr.write("FATAL: %s\n" % b)
        sys.exit(1)
    print("license_text_ok=1")


if __name__ == "__main__":
    main()
