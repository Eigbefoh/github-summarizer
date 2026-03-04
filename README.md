# GitHub Repository Summarizer

A FastAPI service that analyzes a public GitHub repository and returns a structured summary using an LLM.

The API fetches repository metadata and key files, builds a controlled context, and sends it to the Nebius Token Factory API to generate a summary.

---

## API

### POST /summarize

Analyzes a GitHub repository.

Request example:

{
  "github_url": "https://github.com/owner/repo"
}

Response example:

{
  "summary": "Short description of the repository",
  "technologies": ["Python", "FastAPI"],
  "structure": "Description of repository layout"
}

---

## Project Structure

app/
  main.py          FastAPI entrypoint  
  models.py        request/response schemas  
  github_utils.py  GitHub ingestion and repo processing  
  summarizer.py    LLM integration and prompt  

requirements.txt  
.env.example  
README.md  

---

## Setup

Install dependencies:

pip install -r requirements.txt

Create environment variables:

cp .env.example .env

Add your Nebius API key to `.env`.

Run the server:

uvicorn app.main:app --reload

Open API docs:

http://127.0.0.1:8000/docs

---

## How it Works

1. The API receives a GitHub repository URL.
2. The GitHub API is used to fetch repository metadata, README, and file tree.
3. Important files are selected and truncated to control context size.
4. Repo signals (languages, build systems, directories) are extracted.
5. The context is sent to an LLM via Nebius Token Factory.
6. The LLM returns a structured JSON summary.

---

## Environment Variables

See `.env.example`.

Required:

NEBIUS_API_KEY

Optional:

GITHUB_TOKEN (increases GitHub API rate limits)

---

## Limitations

Only public repositories are supported.
Large repositories may have truncated file trees.
Binary files are ignored.