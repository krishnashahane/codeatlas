import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath, PureWindowsPath

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from app.services.analyzer import SKIP_DIRS, SOURCE_EXTS


MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_EXTRACTED_BYTES = 250 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 50_000
ZIP_ENTRY_SIGNATURE = b"PK\x01\x02"
MAX_EXTRACTED_FILES = 5000
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_GITHUB_CLONE_SECONDS = 120
MAX_CLONE_BYTES = 500 * 1024 * 1024
CLONE_POLL_SECONDS = 1.0

GITHUB_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$"
)


class RepositoryError(ValueError):
    """A problem with the submitted repository that is safe to show to the user."""


def _safe_relative_path(root: Path, member_name: str) -> Path:
    """Resolve a ZIP path and reject POSIX and Windows traversal forms."""
    if (
        not member_name
        or "\x00" in member_name
        or "\\" in member_name
        or PurePosixPath(member_name).is_absolute()
        or PureWindowsPath(member_name).is_absolute()
        or PureWindowsPath(member_name).drive
        or ".." in PurePosixPath(member_name).parts
    ):
        raise RepositoryError("Archive contains an unsafe path.")

    root_resolved = root.resolve()
    candidate = (root_resolved / member_name).resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise RepositoryError("Archive contains an unsafe path.")
    return candidate


async def load_from_zip(upload_file: UploadFile) -> Path:
    """Stream an upload to disk, then extract it off the event loop."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="codeatlas_"))
    zip_path = tmp_dir / "repo.zip"
    repo_dir = tmp_dir / "repo"
    (tmp_dir / ".codeatlas-root").touch()

    try:
        size = 0
        with zip_path.open("wb") as out:
            while chunk := await upload_file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise RepositoryError("ZIP exceeds the 50 MB upload limit.")
                out.write(chunk)

        return await run_in_threadpool(_extract_zip_archive, zip_path, repo_dir)
    except BaseException:
        await run_in_threadpool(shutil.rmtree, tmp_dir, ignore_errors=True)
        raise
    finally:
        await upload_file.close()


def _is_ignored_entry(parts: tuple[str, ...]) -> bool:
    """Skip macOS metadata and the folders the analyzer never reads."""
    return (
        parts[0] == "__MACOSX"
        or parts[-1].startswith("._")
        or parts[-1] == ".DS_Store"
        or any(part in SKIP_DIRS for part in parts[1:-1])
    )


def _check_entry_count(zip_path: Path) -> None:
    """Count entries before parsing, because zipfile loads all of them into memory."""
    count = 0
    tail = b""
    with zip_path.open("rb") as archive:
        while chunk := archive.read(1024 * 1024):
            data = tail + chunk
            count += data.count(ZIP_ENTRY_SIGNATURE)
            if count > MAX_ARCHIVE_ENTRIES:
                raise RepositoryError("ZIP contains too many entries.")
            tail = data[-(len(ZIP_ENTRY_SIGNATURE) - 1):]


def _extract_zip_archive(zip_path: Path, repo_dir: Path) -> Path:
    """Validate every entry, but write only source files to disk."""
    try:
        _check_entry_count(zip_path)
        with zipfile.ZipFile(zip_path, "r") as archive:
            infos = archive.infolist()
            repo_dir.mkdir()
            extracted_bytes = 0
            extracted_files = 0
            seen_paths: set[str] = set()
            top_level: set[str] = set()
            has_root_file = False

            for info in infos:
                target = _safe_relative_path(repo_dir, info.filename)
                parts = PurePosixPath(info.filename).parts
                if not parts:
                    continue
                relative_key = "/".join(parts)
                if relative_key in seen_paths:
                    raise RepositoryError("ZIP contains duplicate paths.")
                seen_paths.add(relative_key)

                if info.flag_bits & 0x1:
                    raise RepositoryError("Encrypted ZIP entries are not supported.")

                mode = (info.external_attr >> 16) & 0o170000
                if mode not in {0, stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK}:
                    raise RepositoryError("ZIP contains an unsupported special file.")
                # Symbolic links are never created, so they cannot point outside.
                if mode == stat.S_IFLNK or _is_ignored_entry(parts):
                    continue

                top_level.add(parts[0])
                if info.is_dir():
                    continue
                has_root_file = has_root_file or len(parts) == 1
                if target.suffix.lower() not in SOURCE_EXTS:
                    continue

                extracted_files += 1
                if extracted_files > MAX_EXTRACTED_FILES:
                    raise RepositoryError("ZIP contains too many source files.")
                if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise RepositoryError("ZIP uses an unsupported compression method.")

                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source, target.open("xb") as dest:
                    # One byte over the limit is enough for the analyzer to skip
                    # the file and report the analysis as truncated.
                    content = source.read(MAX_FILE_BYTES + 1)
                    extracted_bytes += len(content)
                    if extracted_bytes > MAX_EXTRACTED_BYTES:
                        raise RepositoryError("ZIP exceeds the 250 MB extraction limit.")
                    dest.write(content)

        if len(top_level) == 1 and not has_root_file:
            wrapper = repo_dir / top_level.pop()
            if wrapper.is_dir():
                return wrapper
        return repo_dir
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError) as exc:
        raise RepositoryError("Uploaded file is not a valid supported ZIP archive.") from exc
    except (FileExistsError, NotADirectoryError, IsADirectoryError) as exc:
        raise RepositoryError("ZIP contains conflicting file paths.") from exc


def load_from_github(url: str) -> Path:
    """Clone a public GitHub repository with prompts and inherited Git config disabled."""
    clean_url = url.strip().rstrip("/")
    match = GITHUB_RE.fullmatch(clean_url)
    if not match:
        raise RepositoryError(
            "Only public https://github.com/OWNER/REPOSITORY URLs are supported."
        )

    owner, repo = match.groups()
    if owner in {".", ".."} or repo in {".", ".."}:
        raise RepositoryError("Invalid GitHub owner or repository name.")

    tmp_dir = Path(tempfile.mkdtemp(prefix="codeatlas_"))
    (tmp_dir / ".codeatlas-root").touch()
    repo_dir = tmp_dir / f"{owner}-{repo}"
    clone_url = f"https://github.com/{owner}/{repo}.git"

    env = os.environ.copy()
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_LFS_SKIP_SMUDGE": "1",
    })
    for key in (
        "GIT_ASKPASS", "SSH_ASKPASS", "GIT_DIR", "GIT_WORK_TREE",
        "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_TRACE",
        "GIT_TRACE_PACKET", "GIT_TRACE_PERFORMANCE", "GIT_CURL_VERBOSE",
    ):
        env.pop(key, None)

    try:
        _run_clone(
            [
                "git", "-c", "protocol.file.allow=never",
                "-c", "protocol.ext.allow=never",
                "clone", "--depth", "1", "--single-branch", "--no-tags",
                clone_url, str(repo_dir),
            ],
            env,
            repo_dir,
        )
        return repo_dir
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _run_clone(command: list[str], env: dict[str, str], repo_dir: Path) -> None:
    """Run git while enforcing a time limit and a disk-usage limit."""
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise RepositoryError("Git is not installed on the server.") from exc

    deadline = time.monotonic() + MAX_GITHUB_CLONE_SECONDS
    try:
        while True:
            try:
                return_code = process.wait(timeout=CLONE_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:
                    raise TimeoutError("GitHub repository clone timed out.") from None
                if _directory_exceeds(repo_dir, MAX_CLONE_BYTES):
                    raise RepositoryError(
                        "GitHub repository is larger than the 500 MB clone limit."
                    ) from None
    finally:
        if process.poll() is None:
            _kill_process_tree(process)

    if return_code != 0:
        raise RepositoryError(
            "GitHub repository could not be cloned. Check that it exists and is public."
        )


def _kill_process_tree(process: subprocess.Popen) -> None:
    """Stop git and the network helper processes it started."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()


def _directory_exceeds(directory: Path, limit: int) -> bool:
    total = 0
    for root, _dirs, files in os.walk(directory):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
            if total > limit:
                return True
    return False


def cleanup_repository(repo_path: Path) -> Path | None:
    """Return the temporary directory only when its ownership marker is present."""
    path = repo_path.resolve()
    for candidate in (path, *path.parents):
        if (candidate / ".codeatlas-root").is_file():
            return candidate
    return None
