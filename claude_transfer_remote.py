"""Transferred as an SSH command. Shared archive helpers precede this code."""

import base64
import json
import sys
import tempfile


def run_remote(root, args, input_stream, output_stream):
    operation, *options = args
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError("Cloud transfer directory must be a real directory.")

    if operation == "list":
        projects = []
        for path in sorted(root.iterdir(), reverse=True):
            name_file = path / "name"
            project = path / "project"
            if (
                PROJECT_ID.fullmatch(path.name)
                and not path.is_symlink()
                and project.is_dir()
                and not project.is_symlink()
                and name_file.is_file()
                and not name_file.is_symlink()
            ):
                projects.append({"id": path.name, "name": name_file.read_text(encoding="utf-8")})
        output_stream.write(json.dumps(projects, ensure_ascii=True).encode("ascii"))
        return

    project_id = options[0]
    if not PROJECT_ID.fullmatch(project_id):
        raise ValueError("Invalid cloud project identifier.")
    entry = root / project_id

    if operation == "upload":
        name = base64.urlsafe_b64decode(options[1]).decode("utf-8")
        if entry.exists() or entry.is_symlink():
            raise FileExistsError("Cloud project ID already exists.")
        with tempfile.TemporaryDirectory(prefix=".upload-", dir=root) as temp:
            staging = Path(temp)
            incoming = staging / "incoming.zip"
            with incoming.open("xb") as archive:
                shutil.copyfileobj(input_stream, archive, length=1024 * 1024)
            result = staging / "result"
            contents = result / "project"
            contents.mkdir(parents=True)
            unpack_project(incoming, contents)
            (result / "name").write_text(name, encoding="utf-8")
            result.rename(entry)
        return

    if operation == "download":
        contents = entry / "project"
        if entry.is_symlink() or contents.is_symlink() or not contents.is_dir():
            raise FileNotFoundError("Can't find the selected cloud project.")
        with tempfile.TemporaryFile(dir=root) as archive:
            skipped = pack_project(contents, archive)
            archive.seek(0)
            shutil.copyfileobj(archive, output_stream, length=1024 * 1024)
        if skipped:
            print(f"CLAUDE_TRANSFER_SKIPPED={skipped}", file=sys.stderr)
        return

    raise ValueError(f"Unknown transfer operation: {operation}")


if __name__ == "__main__":
    try:
        run_remote(
            Path.home() / "ClaudeTransfers", sys.argv[1:], sys.stdin.buffer, sys.stdout.buffer
        )
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(str(error))
