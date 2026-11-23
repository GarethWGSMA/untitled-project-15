"""Platform API v3 — managed RAG models (api-key / "customer" mode).

USE THIS when the app must answer questions over a user-provided UNSTRUCTURED
corpus — PDFs, Word docs, manuals, scraped sites, a knowledge base. Do NOT
hand-roll chunking + embeddings + vector search: embeddings aren't exposed to
generated apps, and a from-scratch BM25 pipeline won't be reliable. Instead you
hand the documents to UT's MANAGED RAG, which indexes them and answers grounded
questions for you.

(For EXACT/structured lookups — a complete list, a table row, an id/field from
a rigidly-structured document — parse deterministically instead; managed RAG is
for fuzzy "ask questions about these documents" retrieval, not guaranteed-
complete extraction.)

Lifecycle — create is ASYNCHRONOUS (the corpus is indexed in the background):

    from app.ut_rag import create_rag_model, ask_rag_model

    # 1. Create a model from uploaded files (returns immediately with a job).
    job = await create_rag_model(
        "Company Policies",
        files=[("handbook.pdf", pdf_bytes, "application/pdf")],
    )
    # 2. Wait for indexing to finish (poll the training job).
    await job.wait()                      # raises on failure / timeout
    # 3. Ask questions — you chat by the MODEL NAME you chose at step 1.
    answer = await ask_rag_model("Company Policies", "What is the refund window?")

Auth & base URL are identical to `ut_api_v3` (Bearer ``UT_API_KEY`` against
``UNDERSTAND_API_URL/api/v3``); this module reuses that client's config and
error type. Querying a finished model goes through ``ut_api_v3.chat`` — a built
RAG model is just an assistant addressed by its ``model_name``.

NOTE on build LLM (``type_llm``): this is the BUILD/index-side model, not a chat
model. Valid values are the platform's build LLMs — ``"🇺🇸 OpenAI"`` (default),
``"🇫🇷 MistralAI"``, or ``"Understand AI"`` (the sovereign/air-gap LLM, which
additionally REQUIRES ``secret`` — pass ``UT_ENCRYPTION_SECRET`` or ``""``).
In an air-gap app use ``type_llm="Understand AI"``.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Iterable, Optional

import httpx

# Reuse the v3 client's config + error type so auth/base stay in one place.
from .ut_api_v3 import UtApiV3Error, _base_url, _headers, chat  # noqa: F401

log = logging.getLogger(__name__)

# A file to index, as (filename, raw_bytes, content_type).
RagFile = tuple[str, bytes, str]


# ---------------------------------------------------------------------------
# Required-field defaults.
#
# These are the platform's own DOCUMENTED example values (UT `ModelRequestSchema`
# example + the async-create enum lists), NOT invented — every one is a valid
# enum member. The create endpoint marks them ``Form(...)`` (required), so the
# helper always sends them; callers can override any via kwargs.
# ---------------------------------------------------------------------------
DEFAULT_BUILD_LLM = "🇺🇸 OpenAI"          # LLMEnum; "Understand AI" for air-gap
DEFAULT_LANGUAGE = "🇺🇸 English"          # ModelLanguageEnum (flag is part of it)
DEFAULT_PERSONALITY = "Professional"       # PersonalityTypeEnum
DEFAULT_TONE = "Formal"                    # ToneTypeEnum
DEFAULT_DETAIL_LEVEL = "Adaptive Detail Level"   # DetailLevelEnum
DEFAULT_RESPONSE_LANGUAGE = "User Chosen Language"  # ResponseLanguageEnum
DEFAULT_SEPARATOR = "Newline"              # SeparatorEnum (Comma/Space/Period/Newline/Double Newline)
DEFAULT_ACCEPT_LANGUAGE = "en-US"          # matches ut_api_v3's header


def _build_secret(type_llm: str, secret: Optional[str]) -> Optional[str]:
    """Resolve the `secret` form field. "Understand AI" REQUIRES it present
    (even as "" when encryption is off) — mirror the chat-side rule. Other
    build LLMs ignore it, so we omit it (None)."""
    if type_llm != "Understand AI":
        return None
    if secret is not None:
        return secret
    # Orchestrator writes the user's encryption secret here; "" when disabled.
    return os.environ.get("UT_ENCRYPTION_SECRET", "")


async def create_rag_model(
    model_name: str,
    *,
    files: Optional[Iterable[RagFile]] = None,
    url: Optional[str] = None,
    knowledge_base_id: Optional[str] = None,
    system_prompt: Optional[str] = None,
    type_files: str = "unstructured",
    type_llm: str = DEFAULT_BUILD_LLM,
    description: str = "",
    chunk_size: int = 1500,
    chunk_overlap: int = 300,
    secret: Optional[str] = None,
    # Required enum fields — sensible documented defaults, override as needed.
    language: str = DEFAULT_LANGUAGE,
    personality: str = DEFAULT_PERSONALITY,
    tone: str = DEFAULT_TONE,
    detail_level: str = DEFAULT_DETAIL_LEVEL,
    response_language: str = DEFAULT_RESPONSE_LANGUAGE,
    allow_public_info: str = "No",
    show_references: str = "Yes",
    separator: str = DEFAULT_SEPARATOR,
    acting_user_email: Optional[str] = None,
    accept_language: str = DEFAULT_ACCEPT_LANGUAGE,
) -> "RagModelJob":
    """Create (train) a managed RAG model and return a poll handle.

    Provide AT LEAST ONE data source: ``files`` (uploaded documents), ``url``
    (a site to crawl), or ``knowledge_base_id`` (an existing UT KB).

    Args:
        model_name: the name you'll later chat with. Must be unique for this
            api key's owner (the endpoint 400s on a duplicate name).
        system_prompt: THE knob that shapes the assistant — its role, rules,
            answer style, grounding instructions. This is the one behavioural
            parameter that matters; set it deliberately. (The personality / tone
            / detail_level enums are required by the endpoint but ignored, so
            their defaults are fine.)
        files: iterable of ``(filename, bytes, content_type)``. For documents
            keep ``type_files="unstructured"``; for tabular/CSV data pass
            ``type_files="structured"`` (note: structured is NOT supported with
            ``type_llm="Understand AI"``).
        type_llm: build LLM — ``"🇺🇸 OpenAI"`` (default), ``"🇫🇷 MistralAI"``,
            or ``"Understand AI"`` (air-gap; needs ``secret``).
        show_references: ``"Yes"`` so grounded answers cite their sources
            (recommended for a document-Q&A app); ``"No"`` to hide them.
        secret: only for ``type_llm="Understand AI"`` — your encryption secret
            (or ``""`` if encryption is off). Auto-read from
            ``UT_ENCRYPTION_SECRET`` when omitted.

    Returns:
        ``RagModelJob`` — call ``await job.wait()`` to block until indexing
        finishes, then ``ask_rag_model(model_name, ...)`` to query it.

    Raises:
        ValueError: no data source provided.
        UtApiV3Error: the create call failed (duplicate name, quota, etc).
    """
    files = list(files or [])
    if not files and not url and not knowledge_base_id:
        raise ValueError(
            "create_rag_model needs at least one data source: files=, url=, "
            "or knowledge_base_id="
        )

    # All required Form fields + the optionals we support. FastAPI reads these
    # as multipart form fields alongside the file parts.
    data: dict[str, str] = {
        "model_name": model_name,
        "type_files": type_files,
        "type_llm": type_llm,
        "language": language,
        "personality": personality,
        "tone": tone,
        "detail_level": detail_level,
        "allow_public_info": allow_public_info,
        "response_language": response_language,
        "show_references": show_references,
        "separator": separator,
        "description": description,
        "chunk_size": str(chunk_size),
        "chunk_overlap": str(chunk_overlap),
    }
    # The system prompt is the ONE parameter that actually shapes the
    # assistant's behaviour (the personality/tone/detail enums above are
    # required by the endpoint but effectively ignored). Sent as `custom_prompt`;
    # the server normalises any `{}` to `[]` for you.
    if system_prompt:
        data["custom_prompt"] = system_prompt
    if url:
        data["url"] = url
    if knowledge_base_id:
        data["knowledge_base_id"] = knowledge_base_id
    if acting_user_email:
        data["acting_user_email"] = acting_user_email
    resolved_secret = _build_secret(type_llm, secret)
    if resolved_secret is not None:
        data["secret"] = resolved_secret

    # Documents go in `user_files`; tabular data in `user_structured_files`.
    file_field = "user_structured_files" if type_files == "structured" else "user_files"
    file_parts = [(file_field, (fn, blob, ct)) for fn, blob, ct in files] or None

    endpoint = f"{_base_url()}/model/training"
    # Indexing is enqueued server-side, but the upload itself can be large.
    async with httpx.AsyncClient(timeout=300.0) as client:
        r = await client.post(
            endpoint, headers=_headers(accept_language), data=data, files=file_parts,
        )
    if r.status_code >= 400:
        raise UtApiV3Error(
            f"create_rag_model failed ({r.status_code})",
            status=r.status_code, body=r.text[:500],
        )
    body = r.json()
    job_id = body.get("job_id")
    if not job_id:
        raise UtApiV3Error(
            "create_rag_model returned 200 but no job_id to poll",
            body=str(body)[:500],
        )
    return RagModelJob(model_name=model_name, job_id=job_id, accept_language=accept_language)


class RagModelJob:
    """Handle for an async model-training job. Returned by ``create_rag_model``.

    Poll with ``status()`` or block with ``wait()``. Mirrors the ``WorkflowRun``
    pattern in ``ut_api_v3`` — unknown ``status_job`` values keep polling
    (safer than guessing a state is terminal)."""

    # Confirmed status_job values (upper-snake): PENDING (just started) and
    # IN_PROGRESS (building) are non-terminal; COMPLETED = success; FAILED =
    # failure. Compared case-insensitively; the extra synonyms are defensive,
    # and any UNKNOWN value keeps polling rather than guessing it's terminal.
    _TERMINAL_OK = {"completed", "success", "succeeded", "done", "ready", "finished"}
    _TERMINAL_ERR = {"failed", "error", "cancelled", "canceled"}

    def __init__(self, *, model_name: str, job_id: str, accept_language: str = DEFAULT_ACCEPT_LANGUAGE):
        self.model_name = model_name
        self.job_id = job_id
        self._accept_language = accept_language

    async def status(self) -> dict:
        """One poll — returns UT's ``JobStatusSchema`` ({job_id, status_job,
        history})."""
        url = f"{_base_url()}/workspace/models/lastModel/status/v2"
        # Status endpoint takes a form-encoded ``job_id`` (not JSON).
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                url, headers=_headers(self._accept_language), data={"job_id": self.job_id},
            )
        if r.status_code >= 400:
            raise UtApiV3Error(
                f"model job status failed ({r.status_code})",
                status=r.status_code, body=r.text[:500],
            )
        return r.json()

    async def wait(self, *, timeout: float = 1800.0, poll_every: float = 5.0) -> dict:
        """Block until indexing reaches a terminal state. Returns the final
        status payload; raises ``UtApiV3Error`` on failure or timeout.

        Indexing a large corpus can take minutes — the default timeout is
        generous (30 min). Forward progress to your UI from ``history`` if you
        want a live status feed (each entry is a human-readable step)."""
        deadline = asyncio.get_event_loop().time() + timeout
        last: dict = {}
        while asyncio.get_event_loop().time() < deadline:
            last = await self.status()
            state = (last.get("status_job") or "").strip().lower()
            if state in self._TERMINAL_OK:
                return last
            if state in self._TERMINAL_ERR:
                raise UtApiV3Error(
                    f"model training finished in state '{state}'",
                    body=str(last.get("history") or last)[:500],
                )
            await asyncio.sleep(poll_every)
        raise UtApiV3Error(
            f"model training timed out after {timeout:.0f}s "
            f"(last state: {last.get('status_job')!r})",
            body=str(last)[:500],
        )


async def ask_rag_model(
    model_name: str,
    prompt: str,
    *,
    history: list[dict] | None = None,
    language: str = "en-US",
    session_id: str | None = None,
    secret: str | None = None,
    file_ids: list[str] | None = None,
) -> dict:
    """Ask a finished RAG model a question. Thin wrapper over
    ``ut_api_v3.chat`` — a built RAG model is an assistant addressed by the
    ``model_name`` you created it with. Use
    ``ut_api_v3.extract_chat_text(result)`` to pull the answer text.

    Pass ``secret`` only if the model was built with ``type_llm="Understand
    AI"`` under encryption (same secret used at creation)."""
    return await chat(
        model=model_name,
        prompt=prompt,
        history=history,
        language=language,
        session_id=session_id,
        file_ids=file_ids,
        secret=secret,
    )


async def delete_rag_model(
    doc_id: str,
    *,
    acting_user_email: Optional[str] = None,
    accept_language: str = DEFAULT_ACCEPT_LANGUAGE,
) -> dict:
    """Delete a RAG model by its ``doc_id``.

    Get the ``doc_id`` from ``list_rag_models()`` — ``create_rag_model`` returns
    a *job_id*, and the ``doc_id`` is assigned once training finishes, so you
    look it up by ``model_name`` afterwards. Returns ``{"detail": ...}``.

    Raises ``UtApiV3Error`` (404 if the model doesn't exist, 403 if the api
    key's owner doesn't have permission)."""
    url = f"{_base_url()}/workspace/models/{doc_id}"
    # acting_user_email is a QUERY param on delete (not a form field).
    params = {"acting_user_email": acting_user_email} if acting_user_email else None
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.delete(url, headers=_headers(accept_language), params=params)
    if r.status_code >= 400:
        raise UtApiV3Error(
            f"delete_rag_model({doc_id}) failed ({r.status_code})",
            status=r.status_code, body=r.text[:500],
        )
    return r.json()
