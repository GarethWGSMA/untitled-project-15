# Project rules

Rules for anyone (person or AI agent) changing this project. This file is tracked in git, so it travels with every branch and clone. Read it before making a change.

## Rule 1: keep HOW_IT_WORKS.md in sync

Whenever a change alters how the merge solution **works**, update [HOW_IT_WORKS.md](frontend/HOW_IT_WORKS.md) in the **same change** (same commit or pull request).

This covers:

- section and title rules, ambiguity checks
- matching order, thresholds and fallbacks
- when the AI is called, what it is shown, how its answer is used, limits such as the 40-call cap and the 8-option rule
- how tracked changes, new paragraphs, tables and diagrams are placed
- review flags, labels and report fields

It does not cover styling-only changes, refactors with identical behaviour, or test-only changes. If unsure, update the file.

In the change summary, state in one line which sections of `HOW_IT_WORKS.md` were updated.

### Which code belongs to which part

All paths are under `backend/app/` unless noted.

| Part in HOW_IT_WORKS.md | Code | What to update |
|---|---|---|
| Part 1: CR section and title | `docx_merge.py`: `_front_page_end`, `_heading_like`, `cr_segments`, `_target_headings`, `_section_ambiguous`, `_title_same`, `rule_ref` / `section_rule` | Part 1 and the ambiguity table |
| Part 2: locating the paragraph | `docx_merge.py`: `_match`, `_match_in_section`, `_near_match`, `_section_window`, the main matching loop, `duplicate_candidates`. Thresholds: 80% fuzzy, 12 characters, 60% context, 50% new-text | Part 2 step table and limits |
| Part 3: AI | `docx_merge.py`: `_ai_pick`, `_ai_place_diagram`. `ai_judge.py`: prompt, model, parsing. `routes_merge.py`: cache, 40-call cap, connection check | Part 3 |
| Part 4: placing the change | `docx_merge.py`: `_map_edits`, `_locate`, `rebuild_paragraph`, `verify_draft`, conflict check, builders for new paragraphs, tables and diagrams, `add_history_table` | Part 4, including the history table |
| What a CR must look like | `docx_merge.py`: `read_cr_zip`, `_reconcile`, `_cr_items`, `_table_is_new`, `plan_column_inserts`, `plan_row_inserts`; `routes_merge.py` upload limits | "What a change request (CR) must look like" tables |
| Review output and flags | `frontend/src/App.tsx`: `SectionReview`, `AiCard`, `Change` fields, and report fields | "Why am I seeing this result?" tables, and the "where to look in the code" table if functions are renamed |

### Style of HOW_IT_WORKS.md

Plain English, tables for rules, function names only in the code table.

Order: how a CR must be formatted comes first, then a plain overview, then "Why am I seeing this result?". Technical detail (Parts 1 to 4, full rule tables, known limits, code locations) goes inside `<details><summary>Title</summary>` blocks with a blank line after `</summary>` and before `</details>`. Do not nest `<details>`. They collapse on GitHub, and the app (`HowItWorks.tsx`) renders them as collapsible rows.

## Rule 2: the app shows HOW_IT_WORKS.md directly, with no copy

The file lives at `frontend/HOW_IT_WORKS.md`. It has to be inside `frontend/` because the frontend container only mounts that folder. The app imports it as raw text (`import doc from '../HOW_IT_WORKS.md?raw'` in `frontend/src/HowItWorks.tsx`) and renders it in the "How it works" panel, so the page in the app cannot drift from the file in GitHub.

- Do not copy the text into the code, and do not move the file out of `frontend/`.
- If you rename or move it, update the import, the README link and this file together.
