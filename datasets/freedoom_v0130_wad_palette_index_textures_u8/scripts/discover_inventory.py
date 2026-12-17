#!/usr/bin/env python3
"""Regenerate the pinned per-lump provenance inventory for Freedoom v0.13.0.

This is a documentation/discovery tool; build.sh and verify.sh never run it.
It reads git metadata only (a blob-less clone is enough):

    git clone --filter=blob:none --no-checkout \
        https://github.com/freedoom/freedoom.git /tmp/autocollect/<id>/repo
    python3 -I scripts/discover_inventory.py --repo /tmp/autocollect/<id>/repo \
        > scripts/lump_inventory_v0.13.0.tsv

For every patches/*.png and flats/*.png file at tag v0.13.0 it records the
WAD lump name (deutex maps lump NAME <-> file name.png in lower case), the git
blob id at the tag, the symlink-era owner directory (pre-2015 layout, revealed
by the "de-symlinkify: <owner>" commits), the content commits in its lineage,
and every commit after the tag (up to the pinned scan head) that modified or
deleted the file. It then applies the pinned rights policy documented in
README.md and writes disposition keep/exclude with a reason.
"""
import argparse
import collections
import os
import re
import subprocess
import sys

TAG = "v0.13.0"
TAG_COMMIT = "cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae"
SCAN_HEAD = "cf61a5218bc958417d9a73151a2af5d4073ee62d"  # origin/master 2026-12-07

# Post-tag non-merge commits touching patches/ or flats/ (v0.13.0..SCAN_HEAD).
# Every one was read (message + PR thread where one exists); none states a
# rights motive. Re-running against a newer head fails until the new commits
# are reviewed and this number is updated.
REVIEWED_POST_TAG_COMMITS = 55

# Words that, in a post-tag commit message touching a kept lump, force a
# manual rights review (and exclusion until reviewed).
RIGHTS_RE = re.compile(
    r"(?i)non-?free|copyright|licen[cs]e|id software|stolen|ripped|plagiar|"
    r"infring|hexen|heretic|derivative|not original|taken from (doom|id)")

# Contributor flagged in the deferred Freedoom SFX attempt (the "recorded it
# myself" claims for DSPUNCH/DSSKEPCH failed). Same person: "Sodaholic" was
# renamed "Blastfrog". Precautionary exclusion of every lump whose lineage
# contains a substantive contribution from him (see README "Rights").
FLAGGED_AUTHORS = ("Sodaholic", "Blastfrog")
FLAGGED_RE = re.compile(r"(?i)sodaholic|blastfrog")
# One/two-pixel cleanup commits by the flagged contributor on other artists'
# work do not make him the author of the art.
TRIVIAL_FIX_RE = re.compile(r"(?i)fix two dark pixels|spurious red pixels")

# Lump-specific exclusions from the review of issues/PRs.
SPECIFIC_EXCLUSIONS = {
    "flats/flat8.png": (
        "review_doubt: PR #1167 (merged 2023-10-31) reviewer: 'the method for "
        "darkening the corners in the seams is way too close for comfort' to "
        "id's FLAT8; excluded as a precaution"),
    "flats/f_sky1.png": (
        "placeholder: F_SKY1 is the engine sky marker flat, never rendered"),
}

MECHANICAL_RE = re.compile(
    r"(?i)burn all gifs|compress|optimi[sz]|pngcrush|rename|lowercase|"
    r"de-?symlink|remove last of the symlinks|eliminate symlink|metadata|"
    r"palettiz")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True,
                          capture_output=True, text=True).stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    args = ap.parse_args()
    repo = args.repo

    if git(repo, "rev-parse", TAG + "^{commit}").strip() != TAG_COMMIT:
        sys.exit("tag commit mismatch")

    files = {}
    for line in git(repo, "ls-tree", "-r", TAG, "patches", "flats").splitlines():
        meta, path = line.split("\t")
        if path.endswith(".png"):
            files[path] = meta.split()[2]

    # Full lineage (pre-tag) keyed by (dir, basename-without-extension) so the
    # 2017 GIF->PNG conversion and the 2015 symlink layout are followed.
    lineage = collections.defaultdict(list)
    cur = None
    log = git(repo, "log", "--no-merges", "--no-renames", "--name-status",
              "--date=short", "--format=@@%h|%ad|%an|%s", TAG, "--",
              "patches", "flats")
    for line in log.splitlines():
        if line.startswith("@@"):
            cur = line[2:].split("|", 3)
            continue
        if not line.strip():
            continue
        status, *paths = line.split("\t")
        for p in paths:
            # Pre-2015 layout kept art in patches/<owner>/x.gif (symlinked
            # from patches/x.gif); key on the top directory and base name.
            d, b = p.split("/", 1)[0], os.path.basename(p)
            if d in ("patches", "flats"):
                lineage[(d, os.path.splitext(b)[0])].append((status, cur))

    post = collections.defaultdict(list)
    post_commits = set()
    cur = None
    log = git(repo, "log", "--no-merges", "--no-renames", "--name-status",
              "--date=short", "--format=@@%h|%ad|%an|%s",
              f"{TAG}..{SCAN_HEAD}", "--", "patches", "flats")
    for line in log.splitlines():
        if line.startswith("@@"):
            cur = line[2:].split("|", 3)
            post_commits.add(cur[0])
            continue
        if not line.strip():
            continue
        status, *paths = line.split("\t")
        for p in paths:
            if p in files and status[0] in "MD":
                post[p].append((status[0], cur))
    if len(post_commits) != REVIEWED_POST_TAG_COMMITS:
        sys.exit(f"post-tag commit count {len(post_commits)} != reviewed "
                 f"{REVIEWED_POST_TAG_COMMITS}; review the new commits first")

    cols = ["lump", "kind", "source_path", "tag_blob_sha1", "symlink_era_owner",
            "content_commits", "post_tag_changes", "post_tag_class",
            "disposition", "reason"]
    print("\t".join(cols))
    for path in sorted(files):
        d, b = os.path.split(path)
        base = os.path.splitext(b)[0]
        lump = base.upper()
        if not re.fullmatch(r"[A-Z0-9_]{1,8}", lump):
            sys.exit(f"unexpected lump name {lump!r} from {path}")
        owner = ""
        content = []
        flagged = []
        for status, c in lineage[(d, base)]:
            m = re.match(r"de-symlinkify: (\S+)", c[3])
            if m and not owner:
                owner = m.group(1)
            if m and m.group(1) == "sodaholic":
                flagged.append(c[0])
            if status[0] not in "AM":
                continue
            if not MECHANICAL_RE.search(c[3]):
                content.append(f"{c[0]}:{c[1]}:{c[2]}")
            if TRIVIAL_FIX_RE.search(c[3]):
                continue
            if c[2] in FLAGGED_AUTHORS or FLAGGED_RE.search(c[3]):
                flagged.append(c[0])
        changes = post.get(path, [])
        change_txt = ",".join(f"{s}:{c[0]}:{c[1]}" for s, c in changes)
        rights_hit = [c[0] for _, c in changes if RIGHTS_RE.search(c[3])]
        if rights_hit:
            pclass = "rights_review_required"
        elif changes:
            pclass = "artistic_or_technical_edit"
        else:
            pclass = "unchanged"
        if rights_hit:
            disp, reason = "exclude", "post_tag_rights_keyword:" + ",".join(rights_hit)
        elif path in SPECIFIC_EXCLUSIONS:
            disp, reason = "exclude", SPECIFIC_EXCLUSIONS[path]
        elif flagged:
            disp = "exclude"
            reason = ("provenance_caution: lineage contains Sodaholic/Blastfrog "
                      "contribution " + ",".join(dict.fromkeys(flagged)))
        else:
            disp, reason = "keep", "no_rights_doubt_found"
        print("\t".join([lump, "patch" if d == "patches" else "flat", path,
                         files[path], owner, ";".join(content[:6]), change_txt,
                         pclass, disp, reason]))


if __name__ == "__main__":
    main()
