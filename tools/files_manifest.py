#!/usr/bin/env python3
"""Per-file manifest of a Mushaf data release: mushaf-vN.files.json.

The app updates the Mushaf by comparing this manifest with the files it already has and
fetching only what differs, as byte ranges out of the release's own zip. So the manifest says,
for every file in the zip, where its compressed bytes sit and what the file must hash to.

  files_manifest.py build   ZIP --version N --index quran-index.json --out mushaf-vN.files.json
  files_manifest.py sources MANIFEST            (the fonts' source hashes, as build_mushaf reads them)
  files_manifest.py compare A.zip B.zip [--list] [--max-changed N]
  files_manifest.py verify  --zip-url URL --manifest FILE [--all]

The manifest is computed from the finished zip, never beside it, and every entry is checked
(the raw bytes at its offset must inflate to exactly the file) before it is written.
"""
import argparse
import hashlib
import json
import re
import struct
import sys
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path

FORMAT = 1
MARKER = "manifest.json"  # the marker the zip itself carries; the app writes its own
SAFE_PATH = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.[A-Za-z0-9]+")


def fail(msg):
    sys.exit(f"files_manifest: {msg}")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_entries(zip_path: Path):
    """[(name, data, offset, csize, method)] for every file in the zip but the marker."""
    blob = zip_path.read_bytes()
    out = []
    seen = set()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or name == MARKER:
                continue
            if not SAFE_PATH.fullmatch(name) or name in seen:
                fail(f"unsafe or repeated name {name!r}")
            seen.add(name)
            if info.flag_bits & 0x1:
                fail(f"{name} is encrypted")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                fail(f"{name} uses compression {info.compress_type}")
            data = zf.read(info)
            (sig,) = struct.unpack_from("<I", blob, info.header_offset)
            if sig != 0x04034B50:
                fail(f"{name}: no local header at its offset")
            name_len, extra_len = struct.unpack_from("<HH", blob, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            raw = blob[start:start + info.compress_size]
            if len(raw) != info.compress_size:
                fail(f"{name}: its bytes run past the end of the zip")
            inflated = raw if info.compress_type == zipfile.ZIP_STORED else zlib.decompress(raw, -15)
            if inflated != data:
                fail(f"{name}: the bytes at its offset are not the file")
            out.append((name, data, start, info.compress_size, info.compress_type))
    return blob, out


def build(zip_path: Path, version: int, index_path: Path, sources=None) -> bytes:
    """[sources]: {path: SHA-256 of the file the font was made from}; kept so that the next
    release can tell which fonts have not changed at their source (the app ignores it)."""
    sources = sources or {}
    blob, entries = read_entries(zip_path)
    if not entries:
        fail("the zip holds no files")
    index = index_path.read_bytes()
    files = [
        {"path": n, "size": len(d), "sha256": sha256(d), "offset": off, "csize": cs, "method": m,
         **({"src": sources[n]} if n in sources else {})}
        for n, d, off, cs, m in sorted(entries, key=lambda e: e[0])
    ]
    manifest = {
        "format": FORMAT,
        "version": version,
        "zip": {"name": zip_path.name, "size": len(blob), "sha256": sha256(blob)},
        "index": {"size": len(index), "sha256": sha256(index)},
        "total": sum(f["size"] for f in files),
        "files": files,
    }
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")


def contents(zip_path: Path):
    _, entries = read_entries(zip_path)
    return {n: sha256(d) for n, d, *_ in entries}


def compare(a: Path, b: Path):
    """(added, removed, changed): what B has over A, A over B, and files whose bytes differ."""
    ca, cb = contents(a), contents(b)
    added = sorted(set(cb) - set(ca))
    removed = sorted(set(ca) - set(cb))
    changed = sorted(n for n in set(ca) & set(cb) if ca[n] != cb[n])
    return added, removed, changed


# GitHub answers a burst of requests with 429 and "Retry-After: 120" (measured: about 40 in a few
# seconds), so ranges are batched: neighbouring files, even with a little between them, come in
# one request. The app uses the same two numbers.
MAX_GAP = 512 * 1024
MAX_SPAN = 16 * 1024 * 1024


def plan_ranges(files):
    """Groups of files, each lying close enough in the zip to be read in one request."""
    groups, cur = [], []
    for f in sorted(files, key=lambda f: f["offset"]):
        if cur and f["offset"] - (cur[-1]["offset"] + cur[-1]["csize"]) <= MAX_GAP \
                and f["offset"] + f["csize"] - cur[0]["offset"] <= MAX_SPAN:
            cur.append(f)
        else:
            if cur:
                groups.append(cur)
            cur = [f]
    if cur:
        groups.append(cur)
    return groups


def fetch_range(url: str, start: int, length: int):
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{start + length - 1}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                if resp.status != 206:
                    fail(f"{url}: asked for a range, got HTTP {resp.status}")
                total = int(resp.headers["Content-Range"].rsplit("/", 1)[1])
                return resp.read(), total
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503) or attempt == 3:
                raise
            time.sleep(min(int(e.headers.get("Retry-After") or 10), 180))


def verify_remote(url: str, manifest_bytes: bytes, everything: bool):
    m = json.loads(manifest_bytes)
    files = m["files"]
    if everything:
        picks = files
    else:
        spots = sorted({0, len(files) // 4, len(files) // 2, 3 * len(files) // 4, len(files) - 1})
        picks = [files[i] for i in spots]
    for group in plan_ranges(picks):
        first = group[0]["offset"]
        last = group[-1]["offset"] + group[-1]["csize"]
        blob, total = fetch_range(url, first, last - first)
        if total != m["zip"]["size"]:
            fail(f"{url} is {total} bytes, the manifest says {m['zip']['size']}")
        for f in group:
            raw = blob[f["offset"] - first:f["offset"] - first + f["csize"]]
            data = raw if f["method"] == 0 else zlib.decompress(raw, -15)
            if len(data) != f["size"] or sha256(data) != f["sha256"]:
                fail(f"{f['path']}: the range read from {url} is not the file")
    return len(picks)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("zip", type=Path)
    b.add_argument("--version", type=int, required=True)
    b.add_argument("--index", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    so = sub.add_parser("sources")
    so.add_argument("manifest", type=Path)
    c = sub.add_parser("compare")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    c.add_argument("--list", action="store_true")
    c.add_argument("--max-changed", type=int, default=None)
    v = sub.add_parser("verify")
    v.add_argument("--zip-url", required=True)
    v.add_argument("--manifest", type=Path, required=True)
    v.add_argument("--all", action="store_true")
    args = ap.parse_args()

    if args.cmd == "build":
        data = build(args.zip, args.version, args.index)
        args.out.write_bytes(data)
        print(f"{args.out.name}: {len(data)} bytes, sha256 {sha256(data)}")
    elif args.cmd == "sources":
        files = json.loads(args.manifest.read_bytes())["files"]
        print(json.dumps({"fonts": {f["path"]: f["src"] for f in files if "src" in f}}, sort_keys=True, indent=1))
    elif args.cmd == "compare":
        added, removed, changed = compare(args.a, args.b)
        print(f"added {len(added)}, removed {len(removed)}, changed {len(changed)}")
        if args.list:
            for tag, names in (("added", added), ("removed", removed), ("changed", changed)):
                for n in names:
                    print(f"  {tag}: {n}")
        if args.max_changed is not None and len(changed) + len(added) > args.max_changed:
            sys.exit(3)
        if not (added or removed or changed):
            print("identical")
        elif args.max_changed is None:
            sys.exit(1)
    else:
        n = verify_remote(args.zip_url, args.manifest.read_bytes(), args.all)
        print(f"{n} files read back by range from {args.zip_url}: all match")


if __name__ == "__main__":
    main()
