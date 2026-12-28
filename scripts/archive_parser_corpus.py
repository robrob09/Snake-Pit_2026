"""Create and verify a consistent, replaceable parser-corpus archive."""

import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "AppData" / "parser-corpus"
DESTINATION = ROOT / "parser-corpus.zip"
TRANSIENT = {"fetch.lock", "fetch.lock-journal", "fetch.lock-wal", "fetch.lock-shm",
             "manifest.sqlite3-journal", "manifest.sqlite3-wal", "manifest.sqlite3-shm"}


def archive(corpus=CORPUS, destination=DESTINATION):
    corpus = corpus.resolve()
    destination = destination.resolve()
    partial = destination.with_name(destination.name + ".part")
    if partial.exists():
        raise FileExistsError(f"Partial archive already exists: {partial}")
    started = time.monotonic()
    with closing(sqlite3.connect(corpus / "fetch.lock", timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with tempfile.TemporaryDirectory(prefix="parser-corpus-", dir=destination.parent) as temp:
            snapshot = Path(temp) / "manifest.sqlite3"
            source_uri = (corpus / "manifest.sqlite3").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(source_uri, uri=True)) as src, closing(sqlite3.connect(snapshot)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Manifest snapshot failed SQLite integrity_check")

            hashes = {}
            count = 0
            with zipfile.ZipFile(partial, "x", allowZip64=True) as out:
                for directory, subdirs, files in os.walk(corpus, followlinks=False):
                    directory = Path(directory)
                    if any((directory / name).is_symlink() for name in subdirs):
                        raise ValueError(f"Symbolic link in {directory}")
                    out.write(directory, (Path(corpus.name) / directory.relative_to(corpus)).as_posix())
                    for filename in sorted(files):
                        source = directory / filename
                        if source.is_symlink():
                            raise ValueError(f"Symbolic link: {source}")
                        if directory == corpus and filename in TRANSIENT or filename.endswith(".part"):
                            continue
                        name = (Path(corpus.name) / source.relative_to(corpus)).as_posix()
                        source = snapshot if directory == corpus and filename == "manifest.sqlite3" else source
                        before = source.stat()
                        info = zipfile.ZipInfo.from_file(source, name)
                        info.compress_type = zipfile.ZIP_STORED if source.suffix == ".gz" else zipfile.ZIP_DEFLATED
                        digest = hashlib.sha256()
                        with source.open("rb") as reader, out.open(info, "w", force_zip64=True) as writer:
                            while chunk := reader.read(1024 * 1024):
                                digest.update(chunk)
                                writer.write(chunk)
                        after = source.stat()
                        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                            raise RuntimeError(f"File changed during archive: {source}")
                        hashes[name] = digest.digest()
                        count += 1
                        if count % 10000 == 0:
                            print(f"Archived {count} files in {time.monotonic() - started:.0f}s", flush=True)
            if f"{corpus.name}/manifest.sqlite3" not in hashes:
                raise ValueError("Corpus manifest is missing")

            print(f"Archive written: {count} files; verifying", flush=True)
            with zipfile.ZipFile(partial, "r") as saved:
                verified = 0
                for info in saved.infolist():
                    if info.is_dir():
                        continue
                    digest = hashlib.sha256()
                    with saved.open(info) as reader:
                        while chunk := reader.read(1024 * 1024):
                            digest.update(chunk)
                    if digest.digest() != hashes.pop(info.filename):
                        raise ValueError(f"Archive content mismatch: {info.filename}")
                    verified += 1
                    if verified % 10000 == 0:
                        print(f"Verified {verified} files in {time.monotonic() - started:.0f}s", flush=True)
            if hashes or verified != count:
                raise ValueError("Archive file count mismatch")
            os.replace(partial, destination)
            print(f"Complete: {destination}, {verified} files, {destination.stat().st_size} bytes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--destination", type=Path, default=DESTINATION)
    options = parser.parse_args()
    archive(options.corpus, options.destination)
