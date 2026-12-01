#!/usr/bin/env bash
# Regenerate selection.tsv: the 90 *_metab_*.dat TWIX objects of OpenNeuro
# ds006812 (snapshot 1.0.1) pinned by S3 key, versionId, size and ETag, from
# an anonymous ListObjectVersions request on the public openneuro.org bucket.
# Metadata only (one ~0.5 MB XML listing); no .dat payload is fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d /tmp/ds006812_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

curl --fail --silent --show-error --location --max-time 300 \
  --output "$TMP/versions.xml" \
  "https://s3.amazonaws.com/openneuro.org?versions&prefix=ds006812/&max-keys=1000"

python3 -I - "$TMP/versions.xml" "$RECIPE_DIR/selection.tsv" <<'EOF'
import re, sys
xml = open(sys.argv[1]).read()
if re.search(r"<IsTruncated>true</IsTruncated>", xml):
    raise SystemExit("listing truncated; paginate")
rows = []
for v in re.findall(r"<Version>(.*?)</Version>", xml, re.S):
    key = re.search(r"<Key>(.*?)</Key>", v).group(1)
    if not (key.endswith(".dat") and "_metab_" in key):
        continue
    if re.search(r"<IsLatest>(.*?)</IsLatest>", v).group(1) != "true":
        continue
    vid = re.search(r"<VersionId>(.*?)</VersionId>", v).group(1)
    etag = re.search(r"<ETag>(.*?)</ETag>", v).group(1).replace("&quot;", "").strip('"')
    size = re.search(r"<Size>(\d+)</Size>", v).group(1)
    rows.append((key, vid, size, etag))
rows.sort()
if len(rows) != 90:
    raise SystemExit("expected 90 metabolite .dat objects, found %d" % len(rows))
with open(sys.argv[2], "w") as f:
    f.write("key\tversion_id\tsize\tetag\n")
    for r in rows:
        f.write("\t".join(r) + "\n")
print("selection.tsv: %d objects, %d bytes in full (only byte ranges are fetched)"
      % (len(rows), sum(int(r[2]) for r in rows)))
EOF
