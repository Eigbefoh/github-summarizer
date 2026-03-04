from pydantic import BaseModel, AnyHttpUrl
from typing import List

class RepoRequest(BaseModel):
    github_url: AnyHttpUrl


class RepoSummaryResponse(BaseModel):
    # Human-readable project summary
    summary: str

    # A list because it forces structured output (better than a comma string)
    technologies: List[str]

    # A short human-readable description of repo structure
    structure: str
