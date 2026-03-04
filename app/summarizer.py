from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


class LLMError(Exception):
    pass


def _get_client() -> OpenAI:
    api_key = os.getenv("NEBIUS_API_KEY")  # must exist
    base_url = os.getenv("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1/")

    if not api_key:
        raise LLMError("Missing NEBIUS_API_KEY in environment.")

    # Best practice: keep network config in one place.
    return OpenAI(api_key=api_key, base_url=base_url)


def _strip_code_fences(text: str) -> str:
    # Best practice: models often wrap JSON in ```json ... ```
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE | re.MULTILINE)


def _extract_json_object(text: str) -> Dict[str, Any]:
    """
    Best practice: be defensive.
    1) try direct json.loads
    2) strip code fences
    3) grab the first {...} block and parse that
    """
    raw = text.strip()
    try:
        return json.loads(raw)
    except Exception:
        pass

    raw = _strip_code_fences(raw)
    try:
        return json.loads(raw)
    except Exception:
        pass

    # Find first JSON object in the string
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise LLMError("Model did not return a JSON object.")

    candidate = raw[start : end + 1]
    try:
        return json.loads(candidate)
    except Exception as e:
        raise LLMError(f"Model returned non-parseable JSON. Error: {e}")


def _normalize_response(obj: Dict[str, Any]) -> Dict[str, Any]:
    """
    Force the exact API shape:
    {
      "summary": str,
      "technologies": list[str],
      "structure": str
    }
    """
    summary = obj.get("summary", "")
    technologies = obj.get("technologies", [])
    structure = obj.get("structure", "")

    if not isinstance(summary, str):
        summary = str(summary)

    if isinstance(technologies, str):
        # e.g. "Python, Docker" -> ["Python", "Docker"]
        technologies = [t.strip() for t in technologies.split(",") if t.strip()]
    elif not isinstance(technologies, list):
        technologies = [str(technologies)]

    # keep it tidy
    technologies = [str(t).strip() for t in technologies if str(t).strip()][:20]

    # Some models return structure as an object (dict). Convert to compact string.
    if isinstance(structure, dict) or isinstance(structure, list):
        structure = json.dumps(structure, ensure_ascii=False)
    elif not isinstance(structure, str):
        structure = str(structure)

    return {"summary": summary.strip(), "technologies": technologies, "structure": structure.strip()}


def summarize_repo(context_text: str) -> Dict[str, Any]:
    """
    Phase 3.2 prompt engineering:
    - enforce strict JSON output
    - keep it short + structured
    """
    model = os.getenv("NEBIUS_MODEL", "zai-org/GLM-4.7-FP8")
    client = _get_client()

    system_prompt = (
    "You are a senior software engineer reviewing a GitHub repository.\n"
    "Return ONLY valid JSON. No markdown. No commentary. No extra keys.\n"
    'Schema (exact): {"summary": string, "technologies": string[], "structure": string}\n'
    "\n"
    "Grounding rules (critical):\n"
    "- Base your answer primarily on the 'Repo signals' block.\n"
    "- Use file names, directory names, and code snippets as supporting evidence.\n"
    "- If a technology is NOT supported by Repo signals OR visible files, DO NOT include it.\n"
    "- Do NOT invent tools, frameworks, or directories.\n"
    "\n"
    "summary rules:\n"
    "- 1–3 sentences only.\n"
    "- Clearly describe what the project does.\n"
    "- Avoid marketing language.\n"
    "- Prefer neutral, technical wording.\n"
    "\n"
    "technologies rules:\n"
    "- Maximum 10 items.\n"
    "- Prefer top-level stack components: languages, frameworks, runtimes, build systems, infrastructure.\n"
    "- Examples of valid items: Python, FastAPI, TensorFlow, PyTorch, Docker, Bazel, Go.\n"
    "- Exclude generic platform words such as: GitHub, PyPI, Repository, Open Source, CI/CD.\n"
    "- Exclude minor utilities like linters/formatters unless central to the repo.\n"
    "- If uncertain, include fewer technologies rather than guessing.\n"
    "\n"
    "structure rules:\n"
    "- 1–3 sentences.\n"
    "- Describe repository layout using directories actually observed in Repo signals.\n"
    "- Common examples: src/, app/, lib/, tests/, docs/, .github/workflows.\n"
    "- Mention dependency or build files if present (pyproject.toml, setup.py, package.json, go.mod, Cargo.toml, etc.).\n"
    "- Do not reference directories that do not appear in Repo signals.\n"
    "\n"
    "Output must be strict JSON and parseable by a JSON parser.\n"
)


    user_prompt = (
        "Analyze this GitHub repository context and produce the JSON response.\n\n"
        f"=== REPO CONTEXT START ===\n{context_text}\n=== REPO CONTEXT END ===\n"
    )

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,  # Best practice: reduce randomness for schema compliance
        )
    except Exception as e:
        raise LLMError(f"LLM call failed: {e}")

    content = (resp.choices[0].message.content or "").strip()
    obj = _extract_json_object(content)
    return _normalize_response(obj)