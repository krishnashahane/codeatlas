from pathlib import Path


def repo_relative_path(filepath: Path, repo_root: Path) -> str:
    """Return a POSIX-style path that is always valid UTF-8.

    File names may contain undecodable bytes, which cannot be sent as JSON.
    """
    relative = filepath.relative_to(repo_root).as_posix()
    return relative.encode("utf-8", "replace").decode("utf-8")
