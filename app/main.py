from fastapi import FastAPI, HTTPException
from app.models import RepoRequest, RepoSummaryResponse
from app.github_utils import build_repo_context, GitHubRepoError
from app.summarizer import summarize_repo, LLMError

app = FastAPI(title="Nebius Assignment")


@app.post("/summarize", response_model=RepoSummaryResponse)
def summarize(request: RepoRequest) -> RepoSummaryResponse:
    url = str(request.github_url)

    try:
        repo_ctx = build_repo_context(url)
    except GitHubRepoError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)

    try:
        result = summarize_repo(repo_ctx.context_text)
    except LLMError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return RepoSummaryResponse(**result)