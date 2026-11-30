"""AI judge for the merge engine.

The rules engine writes the document. The judge is only asked to pick ONE option from a closed list that
the code built (candidate target paragraphs, or "none"). It never writes or suggests text; the engine
validates the answer against the allowed ids and still applies the edit with its own exact-text mapping
and verification.
"""
from __future__ import annotations

import json
import logging
import re

import httpx

from app import ut_api_v3

log = logging.getLogger(__name__)

MODEL = "GPT-4.1"
MAX_CALLS = 40  # per merge, so a bad input cannot run up a bill

_PROMPT = """You help merge tracked changes from a change request (CR) into a target specification.
The rules engine could not decide which target paragraph the CR's edit belongs to.
Choose exactly one option id from the list. Do NOT write, rewrite or suggest any document text.
Choose NONE unless one candidate is clearly the same paragraph that the CR edits (same clause, same meaning;
the wording may differ slightly because the CR was drafted against another version).

CR file: {cr}
CR section heading: {heading}
CR sentence the edit sits in:
\"\"\"{sentence}\"\"\"
Tracked changes in that sentence:
{changes}

Options:
{options}

Reply with JSON only, no markdown: {{"choice": "<one of {ids}>", "reasoning": "<one or two sentences>"}}"""


_PROMPT_DIAGRAM = """You help merge tracked changes from a change request (CR) into a target specification.
The CR adds a diagram and the rules engine could not work out where it belongs in the target.
You cannot see the diagram; use only the details below. Choose exactly one option id from the list.
Do NOT write or suggest any document text, and do not describe or redraw the diagram.
Choose NONE unless one target section is clearly where this diagram belongs.

CR file: {cr}
CR section heading near the diagram: {heading}
Text around the diagram in the CR (caption or neighbouring sentence):
\"\"\"{sentence}\"\"\"
Diagram details:
{changes}

Options (the diagram would be inserted at the end of that target section):
{options}

Reply with JSON only, no markdown: {{"choice": "<one of {ids}>", "reasoning": "<one or two sentences>"}}"""


def judge(case: dict) -> dict:
    """Return {"choice", "reasoning", "model"} or {"error": "..."}. Never raises."""
    options = case["options"]
    ids = [o["id"] for o in options] + ["NONE"]
    lines = [f'{o["id"]}: section “{o["section"]}” — “{o["sentence"]}”' for o in options]
    lines.append("NONE: none of the candidates is the right place" if case.get("kind") == "diagram_placement" else "NONE: none of the candidates is the paragraph this edit belongs to")
    prompt = (_PROMPT_DIAGRAM if case.get("kind") == "diagram_placement" else _PROMPT).format(
        cr=case["cr"], heading=case["cr_section"] or "(none)", sentence=case["cr_sentence"],
        changes="\n".join(f'- {c["kind"]}: “{c["text"]}”' for c in case["changes"]) or "- (none)",
        options="\n".join(lines), ids=" | ".join(ids),
    )
    try:
        body = ut_api_v3._build_chat_body(  # noqa: SLF001 - same package, wire format lives there
            model=MODEL, prompt=prompt, history=None, language="en-US", session_id=None,
            enable_thinking=False, enable_web_search=False, file_ids=None, secret=None,
        )
        r = httpx.post(f"{ut_api_v3._base_url()}/chat", headers=ut_api_v3._headers(), json=body, timeout=90.0)  # noqa: SLF001
        if r.status_code >= 400:
            return {"error": f"AI service returned {r.status_code}"}
        text = ut_api_v3.extract_chat_text(r.json())
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0)) if m else {}
        return {"choice": str(data.get("choice", "")).strip(), "reasoning": str(data.get("reasoning", "")).strip(), "model": MODEL,
                "raw": text[:2000]}
    except Exception as exc:  # noqa: BLE001
        log.warning("ai_judge failed: %s", exc)
        return {"error": f"AI call failed: {exc}"}


def check() -> dict:
    """Live connection test: one tiny GPT-4.1 call. Returns {ok, model, latency_ms, reply} or {ok False, model, error}. Never raises."""
    import time
    t0 = time.monotonic()
    try:
        if not ut_api_v3._api_key():  # noqa: SLF001
            return {"ok": False, "model": MODEL, "error": "UT_API_KEY is not set"}
        body = ut_api_v3._build_chat_body(  # noqa: SLF001
            model=MODEL, prompt='Reply with exactly this JSON and nothing else: {"status": "ok"}', history=None,
            language="en-US", session_id=None, enable_thinking=False, enable_web_search=False, file_ids=None, secret=None,
        )
        r = httpx.post(f"{ut_api_v3._base_url()}/chat", headers=ut_api_v3._headers(), json=body, timeout=45.0)  # noqa: SLF001
        ms = int((time.monotonic() - t0) * 1000)
        if r.status_code >= 400:
            return {"ok": False, "model": MODEL, "latency_ms": ms, "error": f"AI service returned {r.status_code}"}
        text = ut_api_v3.extract_chat_text(r.json()).strip()
        if not text:
            return {"ok": False, "model": MODEL, "latency_ms": ms, "error": "AI service returned an empty reply"}
        return {"ok": True, "model": MODEL, "latency_ms": ms, "reply": text[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "model": MODEL, "latency_ms": int((time.monotonic() - t0) * 1000), "error": f"AI call failed: {exc}"}
