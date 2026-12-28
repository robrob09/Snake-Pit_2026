"""Update a previously verified corpus ZIP without rereading unchanged logs.

The caller supplies the SHA-256 of a previously verified archive. Existing
manifest rows must be unchanged. New HTML is checked against the manifest; all
ZIP entries are CRC-checked before the old archive is atomically replaced.
"""

import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile

from archive_parser_corpus import CORPUS, DESTINATION, TRANSIENT


def file_hash(path):
    digest = sha256()
    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Manifest failed SQLite integrity_check")
        return list(db.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id"))


def html_name(corpus_name, gid):
    return f"{corpus_name}/html/{gid // 1000}/{gid}.html.gz"


def list_files(corpus):
    html, extras = set(), {}
    for directory, subdirs, files in os.walk(corpus, followlinks=False):
        directory = Path(directory)
        if any((directory / name).is_symlink() for name in subdirs):
            raise ValueError(f"Symbolic link in {directory}")
        for filename in files:
            source = directory / filename
            if directory == corpus and filename in TRANSIENT or filename.endswith(".part"):
                continue
            name = (Path(corpus.name) / source.relative_to(corpus)).as_posix()
            if directory == corpus and filename == "manifest.sqlite3":
                continue
            if name.startswith(f"{corpus.name}/html/") and name.endswith(".html.gz"):
                html.add(name)
            else:
                if source.is_symlink():
                    raise ValueError(f"Symbolic link: {source}")
                extras[name] = source
    return html, extras


def write_entry(archive, name, source):
    if source.is_symlink():
        raise ValueError(f"Symbolic link: {source}")
    before = source.stat()
    info = zipfile.ZipInfo.from_file(source, name)
    info.compress_type = zipfile.ZIP_STORED if source.suffix == ".gz" else zipfile.ZIP_DEFLATED
    digest = sha256()
    with source.open("rb") as reader, archive.open(info, "w", force_zip64=True) as writer:
        while chunk := reader.read(1024 * 1024):
            digest.update(chunk)
            writer.write(chunk)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError(f"File changed during archive: {source}")
    return digest.hexdigest()


def archive_incremental(corpus, destination, base_sha256):
    corpus, destination = Path(corpus).resolve(), Path(destination).resolve()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", base_sha256):
        raise ValueError("Expected a 64-digit SHA-256 of the previously verified archive")
    base_sha256 = base_sha256.lower()
    partial = destination.with_name(destination.name + ".incremental.part")
    if partial.exists():
        raise FileExistsError(f"Partial archive already exists: {partial}")
    base_stat = destination.stat()
    if file_hash(destination) != base_sha256:
        raise ValueError("Existing archive does not match the previously verified SHA-256")
    manifest_name = f"{corpus.name}/manifest.sqlite3"
    temp_paths = []
    try:
        for label in ("current", "base"):
            with tempfile.NamedTemporaryFile(prefix=f"corpus-{label}-", suffix=".sqlite3", dir=destination.parent, delete=False) as file:
                path = Path(file.name).resolve()
                if path.parent != destination.parent:
                    raise RuntimeError("Unexpected temporary manifest location")
                temp_paths.append(path)
        current_snapshot, base_snapshot = temp_paths
        with closing(sqlite3.connect(corpus / "fetch.lock", timeout=0)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            with closing(sqlite3.connect((corpus / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(current_snapshot)) as dst:
                src.backup(dst)
            with zipfile.ZipFile(destination) as old:
                infos = old.infolist()
                if len({item.filename for item in infos}) != len(infos):
                    raise ValueError("Existing archive contains duplicate paths")
                base_snapshot.write_bytes(old.read(manifest_name))
                base_rows = read_manifest(base_snapshot)
                current_rows = read_manifest(current_snapshot)
                current = {gid: (checksum, day) for gid, checksum, day in current_rows}
                for gid, checksum, day in base_rows:
                    if current.get(gid) != (checksum, day):
                        raise ValueError(f"Previously archived game {gid} changed or disappeared; rebuild the archive")
                base_ids = {row[0] for row in base_rows}
                old_html = {item.filename for item in infos if not item.is_dir() and item.filename.startswith(f"{corpus.name}/html/")}
                if old_html != {html_name(corpus.name, gid) for gid in base_ids}:
                    raise ValueError("Existing archive HTML does not match its manifest")
                disk_html, extras = list_files(corpus)
                if disk_html != {html_name(corpus.name, gid) for gid, _, _ in current_rows}:
                    raise ValueError("Current HTML files do not match the saved manifest")
                old_extras = {item.filename for item in infos if not item.is_dir() and item.filename not in old_html and item.filename != manifest_name}
                changed_extras = {}
                extra_stats = {}
                for name, path in extras.items():
                    before = path.stat()
                    checksum = file_hash(path)
                    after = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise RuntimeError(f"File changed during archive: {path}")
                    extra_stats[name] = (after.st_size, after.st_mtime_ns)
                    if name not in old_extras or sha256(old.read(name)).hexdigest() != checksum:
                        changed_extras[name] = path
            added = [(gid, checksum) for gid, checksum, _ in current_rows if gid not in base_ids]
            for gid, checksum in added:
                source = corpus / "html" / str(gid // 1000) / f"{gid}.html.gz"
                if source.is_symlink() or sha256(gzip.decompress(source.read_bytes())).hexdigest() != checksum:
                    raise ValueError(f"New game {gid} does not match its manifest")
            print(f"Validated base archive and {len(added)} new games", flush=True)
            with destination.open("rb") as src, partial.open("xb") as dst:
                copied = sha256()
                while chunk := src.read(1024 * 1024):
                    copied.update(chunk)
                    dst.write(chunk)
                if copied.hexdigest() != base_sha256:
                    raise RuntimeError("Base archive changed during copy")
            removed = (old_extras - set(extras)) | set(changed_extras) | {manifest_name}
            written = {}
            with zipfile.ZipFile(partial, "a", allowZip64=True) as out:
                out.filelist = [item for item in out.filelist if item.filename not in removed]
                out.NameToInfo = {item.filename: item for item in out.filelist}
                written[manifest_name] = write_entry(out, manifest_name, current_snapshot)
                for name, path in changed_extras.items():
                    written[name] = write_entry(out, name, path)
                for gid, _ in added:
                    name = html_name(corpus.name, gid)
                    written[name] = write_entry(out, name, corpus / "html" / str(gid // 1000) / f"{gid}.html.gz")
            with zipfile.ZipFile(partial) as saved:
                infos = saved.infolist()
                if len({item.filename for item in infos}) != len(infos):
                    raise ValueError("Updated archive contains duplicate paths")
                actual_html = {item.filename for item in infos if not item.is_dir() and item.filename.startswith(f"{corpus.name}/html/")}
                if actual_html != disk_html or saved.testzip() is not None:
                    raise ValueError("Updated archive failed file-count or CRC verification")
                for name, digest in written.items():
                    if sha256(saved.read(name)).hexdigest() != digest:
                        raise ValueError(f"Updated archive content mismatch: {name}")
                for gid, checksum in added:
                    if sha256(gzip.decompress(saved.read(html_name(corpus.name, gid)))).hexdigest() != checksum:
                        raise ValueError(f"New archived game {gid} failed HTML verification")
            if read_manifest(current_snapshot) != current_rows:
                raise RuntimeError("Manifest snapshot changed during verification")
            for name, path in extras.items():
                stat = path.stat()
                if (stat.st_size, stat.st_mtime_ns) != extra_stats[name]:
                    raise RuntimeError(f"File changed during archive: {path}")
            current_stat = destination.stat()
            if (current_stat.st_size, current_stat.st_mtime_ns) != (base_stat.st_size, base_stat.st_mtime_ns):
                raise RuntimeError("Base archive changed during update; it was not replaced")
            os.replace(partial, destination)
            print(f"Updated archive: {len(current_rows)} games, SHA-256 {file_hash(destination)}", flush=True)
    finally:
        for path in temp_paths:
            if path.exists():
                path.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--destination", type=Path, default=DESTINATION)
    parser.add_argument("--base-sha256", required=True, help="SHA-256 of the previously verified ZIP")
    options = parser.parse_args()
    archive_incremental(options.corpus, options.destination, options.base_sha256)
