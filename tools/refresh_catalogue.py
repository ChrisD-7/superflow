#!/usr/bin/env python3
"""Update the sizes and fingerprints in the model catalogue. For developers.

    python tools/refresh_catalogue.py            check the catalogue
    python tools/refresh_catalogue.py --write    update it

To add a model, add its entry to superflow/speech/catalogue.json with the "repo",
the exact "revision" and the names of its files, and run this with --write. It reads
descriptions from Hugging Face, and does not download any model.

Before you change a revision, read what changed in the repository. The fingerprints
only prove that users get the same files that you have looked at.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[1] / "superflow" / "speech" / "catalogue.json"
SAFE_ENDINGS = (".onnx", ".json", ".txt", ".bin")  # Of these, only CTranslate2 uses ".bin". It holds plain numbers.


def published_files(repo: str, revision: str) -> dict[str, dict]:
    """Return name, size and fingerprint of each file in one exact version of a repository."""
    address = f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true"
    with urllib.request.urlopen(address, timeout=30) as answer:
        found = json.load(answer)
    if found["sha"] != revision:
        raise SystemExit(f"{repo}: {revision} is not an exact version. Use {found['sha']}")
    files = {}
    for item in found["siblings"]:
        large = item.get("lfs")
        fingerprint = f"sha256:{large['sha256']}" if large else f"git:{item['blobId']}"
        files[item["rfilename"]] = {"size": item["size"], "fingerprint": fingerprint}
    return files


def main() -> int:
    """Compare every entry with Hugging Face, and update it if asked."""
    catalogue = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    changed = False
    for entry in [*catalogue["models"], catalogue["speech_detector"]]:
        published = published_files(entry["repo"], entry["revision"])
        for file in entry["files"]:
            if not file["name"].endswith(SAFE_ENDINGS):
                raise SystemExit(f"{entry['id']}: {file['name']} is not a safe kind of file")
            new = file | published[file["name"]]
            if new != file:
                changed = True
                print(f"{entry['id']}: {file['name']} is different")
                file.update(new)
        print(f"{entry['id']}: {sum(file['size'] for file in entry['files']) / 1e6:.0f} MB")
    if changed and "--write" in sys.argv:
        CATALOGUE.write_text(json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Updated {CATALOGUE}")
        return 0
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
