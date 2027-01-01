import logging
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app import store
from app.models.schemas import GithubUrlRequest, UploadResponse
from app.services.analyzer import analyze
from app.services.repo_loader import (
    RepositoryError,
    cleanup_repository,
    load_from_github,
    load_from_zip,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _remove_workspace(repo_path: Path) -> None:
    owned_root = cleanup_repository(repo_path)
    if owned_root is not None:
        shutil.rmtree(owned_root, ignore_errors=True)


async def _load_and_analyze(
    file: UploadFile | None, github_url: str | None
) -> UploadResponse:
    repo_path = None
    try:
        if file is not None:
            repo_path = await load_from_zip(file)
        else:
            repo_path = await run_in_threadpool(load_from_github, github_url)
        result = await run_in_threadpool(analyze, repo_path)
        session_id = str(uuid.uuid4())
        await run_in_threadpool(store.save_session, session_id, result)
        return UploadResponse(session_id=session_id)
    except store.SessionCapacityError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except RepositoryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TimeoutError as exc:
        logger.warning("Repository analysis timed out: %s", exc)
        raise HTTPException(
            status_code=408, detail="Repository analysis timed out."
        ) from exc
    except Exception as exc:
        # Keep the details in the server log; never send them to the client.
        logger.exception("Repository analysis failed")
        raise HTTPException(
            status_code=500, detail="Repository analysis failed."
        ) from exc
    finally:
        if repo_path is not None:
            await run_in_threadpool(_remove_workspace, repo_path)


@router.post("/upload", response_model=UploadResponse)
async def upload_repo(
    file: UploadFile | None = File(None),
    github_url: str | None = None,
):
    if file is None and not github_url:
        raise HTTPException(status_code=400, detail="Provide a ZIP file or github_url")
    if file is not None and github_url:
        raise HTTPException(status_code=400, detail="Provide only one repository source")
    return await _load_and_analyze(file, github_url)


@router.post("/upload/github", response_model=UploadResponse)
async def upload_github(request: GithubUrlRequest):
    return await _load_and_analyze(None, str(request.github_url))
