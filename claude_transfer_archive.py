"""Pack and extract project snapshots on Windows and Ubuntu."""

import os
import re
import shutil
import stat
import zipfile
from pathlib import Path


PROJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")


def skip_entry(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))


def pack_project(folder, output):
    skipped = 0
    with zipfile.ZipFile(
        output, "w", zipfile.ZIP_DEFLATED, compresslevel=3, strict_timestamps=False
    ) as archive:
        def visit(directory):
            nonlocal skipped
            for entry in sorted(directory.iterdir(), key=lambda p: p.name):
                if skip_entry(entry):
                    skipped += 1
                    continue
                arcname = entry.relative_to(folder).as_posix()
                archive.write(entry, arcname)
                if entry.is_dir():
                    visit(entry)

        visit(folder)
    return skipped


def unpack_project(source, folder):
    case_names = {}
    seen = set()
    with zipfile.ZipFile(source) as archive:
        for entry in archive.infolist():
            name = entry.filename.rstrip("/") if entry.is_dir() else entry.filename
            parts = name.split("/")
            mode = entry.external_attr >> 16
            expected_type = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
            if (
                any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts)
                or stat.S_IFMT(mode) not in (0, expected_type)
                or name in seen
            ):
                raise ValueError(f"Unsafe or duplicate archive path: {entry.filename}")
            seen.add(name)
            if os.name == "nt":
                for index, part in enumerate(parts):
                    if os.path.isreserved(part) or any(
                        ord(char) < 32 or char in '<>"|?*' for char in part
                    ):
                        raise ValueError(f"Filename is not supported on Windows: {name}")
                    prefix = "/".join(parts[:index + 1])
                    key = prefix.casefold()
                    if case_names.setdefault(key, prefix) != prefix:
                        raise ValueError(f"Windows filename conflict: {name}")
            path = folder.joinpath(*parts)
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as infile, path.open("xb") as outfile:
                shutil.copyfileobj(infile, outfile, length=1024 * 1024)
            if os.name != "nt" and stat.S_IFMT(mode) == stat.S_IFREG:
                path.chmod(stat.S_IMODE(mode) & 0o777)
