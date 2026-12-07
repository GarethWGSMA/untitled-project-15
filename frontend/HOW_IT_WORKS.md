# How Change Merger AI works

This tool takes a draft document and a set of change requests (CRs), and adds each CR's tracked changes to a copy of the draft. This page starts with what you need to do to get a CR accepted. The technical detail is further down in collapsed sections, and most people never need to open them.

> **Kept up to date automatically.** Whenever the way the solution works changes, this page is updated in the same change.

---

## How your CR must be formatted

Follow these seven points and your CR will merge cleanly.

1. **Switch on Track Changes in Word before you edit**, and make sure your own name is set in Word. Changes made with Track Changes off are not seen.
2. **Select the latest version of a standard as the target.** The CR text is matched against the target's current wording.
3. **Put each change under the heading of its own section.** The section number and title must both be exactly as they are in the target, for example `5.2.1 Meeting documents`.
4. **Use Word Heading styles for headings.** A numbered title such as `5.2.1 Title` also works, but a Heading style is the most reliable.
5. **Make edits in normal paragraphs.** Change only the words that need changing. Small edits match more reliably than retyping a whole paragraph.
6. **Do not put CRs in a table.** Just give a section number, a heading and the paragraph.
7. **Keep the front page separate**, with a page or section break after it. Cover pages, forms and the CR's own contents list are ignored.

Put your CRs (`.docx` files) in one `.zip`. Up to 200 CRs per zip, 100 MB per upload.

### At a glance

| You can | You cannot |
|---|---|
| Insert and delete words in existing paragraphs | Rely on changes made with Track Changes off |
| Replace text (delete and insert together) | Change formatting only (font, size, style). It is reported, not applied |
| Delete whole paragraphs | Use comments. They are listed, not copied |
| Add new paragraphs and new numbered sections | Change headers, footers, footnotes or endnotes |
| Add new tables, new table rows, new columns | Use a heading whose number and title disagree with the target. A person must confirm it |
| Add a paragraph (such as a NOTE) inside a table cell | Put the section number and the change in separate table columns |
| Add diagrams and pictures | Edit tables with merged cells (rows and columns) |

<details>
<summary>Full rules: what a CR must have</summary>

| Requirement | Why |
|---|---|
| **A `.docx` file**, inside a **`.zip`**. | Only `.docx` files in the zip are read. Other file types, `~$` temporary files and `__MACOSX` folders are ignored. A zip may hold up to 200 CRs, and each upload is limited to 100 MB. |
| **Word Track Changes was switched on** when the edits were made. | Only tracked insertions and deletions (and tracked moves) are merged. Text changed with Track Changes off is not seen as a change. |
| **A real author name on every tracked change.** | The author and date are copied into the draft. A change with no author shows as "Unknown". |
| **The change sits under a heading that says which section it belongs to.** | The heading is how the tool finds the section (Part 1). A change before any heading has no section and relies on text matching alone. |
| **Headings use a Word Heading style**, or are written as a numbered title such as `5.2.1 Meeting documents`. | A Heading style is the most reliable. An unstyled numbered title works if it is short, has a multi-level number, no full stop at the end and no tab after the number. A single-level title such as `5 Title` is not recognised. |
| **The heading's number and title both agree with the target.** | If the number exists in the target with a different title, or only the title matches, the section is "ambiguous" and a person must decide. |
| **The text around the change is the target's current text.** | Matching works on the paragraph as it read before the change. If the target has moved on, the paragraph may not be found. |
| **Document body only.** | Only the main document is read. A front page is skipped (see Part 1). |
| **Normal paragraphs for edits.** | Edits inside body paragraphs and table cells of existing tables are matched by their text. |

</details>

<details>
<summary>Full rules: what a CR can include</summary>

| Included | How it is handled |
|---|---|
| Inserted and deleted text in existing paragraphs | Merged as tracked changes with the CR's author and date. |
| Replacements (a deletion next to an insertion) | Treated as one change. Both halves are placed, or neither. |
| Whole deleted paragraphs | The paragraph is marked as deleted. |
| New paragraphs and new numbered sections | Placed by section number, with the target's styles. |
| New tables (every row tracked as inserted) | Inserted as a tracked table in the target's table style. |
| New paragraphs typed inside a cell of an existing table (for example a NOTE) | Added inside the matching target cell, right after the paragraph that precedes it in the CR. See Part 4. |
| New rows added to an existing table | Added as real, tracked table rows. See Part 4. The CR's untouched rows must match rows in the target table, and the rows must have no merged cells. |
| A new column added to an existing table | Supported when the other columns match the target and the rows have no merged cells. |
| New diagrams and pictures | Copied unchanged with their supporting parts. If the rules cannot place a new diagram, the AI picks one of up to three target sections, and the diagram goes at the end of it. |
| Bold, italic and underline on inserted text | Kept where the CR itself has them. |
| Several CRs that edit the same paragraph | Merged together. Edits are applied in file name order and clashes are reported (see Part 4). |

</details>

<details>
<summary>Full rules: what a CR cannot include</summary>

| Not supported | What happens |
|---|---|
| Changes made with Track Changes **off** | Not seen. They are not merged. |
| **Formatting-only** tracked changes (font, size, style, table formatting) | Reported in the review as "Formatting change not applied". The draft keeps the target's formatting. |
| **Comments** | Listed in the report as not merged. They are not copied into the draft. |
| Changes in **headers, footers, footnotes or endnotes** | Not read. Only the main document body is merged. |
| Changes on the **front page** (cover, forms, the CR's own contents list) | Ignored on purpose. |
| A change with **no section heading** above it, whose text is not found in the target | Listed as not applied. |
| A heading whose **number and title disagree** with the target | Not placed. Shown as "Section ambiguous" for a person to confirm. |
| Text that is **not similar enough** to any target paragraph (below 80%) | Not placed. Listed as not applied, or sent to the AI as a last resort. |
| **Table layouts** where the section number and the change text sit in separate table columns | The section is not read from a table. Use headings in paragraphs. |
| A **column inserted into a table with merged cells** | Not supported. |
| Edits that rely on **auto-numbering or fields** | Matching compares text only, so numbers produced by Word, and field results, are not part of the text. |
| A **tracked change already in the target** that a new CR deletes again | Not layered correctly. |
| **Several CRs deleting the same text** | The earlier file wins. The later one is skipped and reported. |

</details>

---

## What the tool does, in plain words

1. It finds **which section** each change belongs to, from the CR's headings.
2. It finds **which paragraph** in the target the change is about.
3. If the rules cannot decide, it asks an **AI** to pick from a short list. The AI never writes document text. All inserted and deleted words come from the CR.
4. It adds the change to the draft as a **tracked change**, with the CR author's name and date.

If the tool is not sure, it does not guess. It leaves the change out and tells you why in the review. If no AI call was made, the review says "No AI used on this occasion". Nothing is stored on the server. The draft and the CSVs come back in the response.

```
CR file -> 1. section -> 2. paragraph -> (3. AI, only if 2 fails) -> 4. tracked change -> draft
```

---

## Why am I seeing this result?

| What you see | What it usually means |
|---|---|
| **Section ambiguous** | The CR's section number and title do not agree with the target. Check the heading, or place it by hand. |
| "Paragraph not found in target" | The target text has moved on since the CR was written. |
| "Text differs from target, edit skipped" | The paragraph was found but the words around the change are different. |
| **Possible duplicate** | Several identical paragraphs (such as "None") matched. The first was used. Check it. |
| **AI decision** card | The rules failed and the AI chose from a list. Confirm the choice. |
| "AI unavailable" | The AI service timed out. Use **Check AI connection**, then run again. |
| New row or NOTE added in a table | The CR's table matched a table in the target. |

<details>
<summary>More causes and what to do</summary>

| What you see | Likely cause | What to do |
|---|---|---|
| **Section ambiguous** badge, edit not placed | The CR's section number exists in the target with a different title, or the number is missing and only the title matches. Usually the section was renamed, or earlier insertions shifted the numbers. | Check the candidate headings and place the edit by hand, or correct the CR heading. |
| "Paragraph not found in target (no matching text or section)" | The text is not close enough to anything (below 80%), the deleted words are not in one paragraph of the section, and the AI was off, answered NONE, or was not asked. | Check whether the target has moved on since the CR was written. |
| "It resembles existing paragraph … but not closely enough to match safely" | A paragraph in the target is similar but the text differs too much to match safely. It is not added as new text. | Compare the two paragraphs. The target may have changed since the CR's base version. |
| "Text differs from target, edit skipped" | The paragraph was found but the CR's text around the change differs from the target, so the position cannot be mapped safely. | Same as above. |
| **Possible duplicate** | Several identical paragraphs matched, for example "None" or "Void". The first was used. | Check that the right copy was edited. |
| Change placed under a different clause than expected | The text matched a paragraph in another section because the CR's section was not found or was ambiguous, so the whole document was searched. See "… in the whole document". | Check the CR heading against the target heading. |
| Rule says "section context" | Text matching failed, so the edit was placed by the deleted words or by similarity inside the section. | Check the placement. It is less exact than a text match. |
| **AI decision** card, "AI chose A" | The rules failed and the AI picked from the list. | Confirm the chosen option in the review. |
| AI chose NONE or an invalid option | None of the options was clearly right. The edit is not placed. | Place it by hand. |
| "AI unavailable" | The AI service returned an error or timed out. | Use **Check AI connection**. Then run again. |
| No AI decision where you expected one | A rule placed the edit first, the section was ambiguous, the edit was inside a new-section block with nothing similar, or the 40-call cap was reached. | The AI is a last resort. This is by design. |
| An edit duplicated or skipped when two CRs touch the same paragraph | The conflict check: identical edits are applied once, overlapping deletions keep the earlier file, same-spot insertions are both applied and flagged. | Review the flagged changes. |
| New section placed in an unexpected position | New sections are placed by number under the deepest existing parent. An Annex heading can be counted as the next section number. | Check "Added sections" in the full detail. |
| Inserted text looks different in Word (colours) | Word shows tracked changes in the reviewer's colour. The tool keeps the target's formatting for inserted text. | Turn colours off in Word's Track Changes options. |
| A table, diagram or field is not changed as expected | Matching uses paragraph text only. Tables are handled separately, and a new CR column is supported only when the other columns match the target table and the rows have no merged cells. | Check the Diagrams and Added sections cards. |

</details>

<details>
<summary>What the review shows for each change</summary>

Every change in **Review by section** shows:

- **CR section … found by …:** the Part 1 rule (`Heading style` or `Numbered heading text (no Heading style)`).
- **Target section … located by …:** the Part 2 rule, with the target heading where the edit landed.
- A red **Possible duplicate** line, a **Section ambiguous** card, or an **AI decision** card when they apply.

</details>

<details>
<summary>Known limits</summary>

- Matching compares text. Auto-numbering, fields and table-cell structure are not part of the text.
- Single-level headings (`5 Title`) are not detected by the unstyled-heading rule.
- The whole paragraph is rebuilt, so run-level details such as run splits, proofing marks and some internal revision ids can change even where the text did not.
- Re-anchoring by context can pick the wrong occurrence when a phrase repeats in one paragraph.
- A tracked change already in the target is kept as an opaque element. A new CR deletion over that text is not layered correctly on top of it.
- Close look-alike paragraphs that tie are not flagged as duplicates. Only exact duplicates are.

</details>

---

## Technical detail (optional)

Open a section only if you need to know exactly how a result was reached.

| Part | What it covers |
|---|---|
| Part 1 | How the CR's section and title are read, and the number-and-title check |
| Part 2 | The order of searches used to find the paragraph in the target |
| Part 3 | When the AI is called, what it sees, and how its answer is used |
| Part 4 | How the tracked change is written into the draft, including tables |

<details>
<summary>Part 1: Finding the CR's section and title</summary>

The tool reads the CR paragraph by paragraph and keeps track of the section it is currently in.

1. **The front page is skipped.** The body starts at the first Heading-styled paragraph whose text also exists in the target. If there is none, it starts at the first tracked-inserted heading, and after that at the first page or section break. Cover text, forms and the CR's own contents list are not read as changes.
2. **Rule 1: Heading style.** A paragraph with a Word Heading style sets the current section. The rule recorded is `Heading style`.
3. **Rule 2: numbered heading text.** A paragraph with no Heading style also sets the section if it looks like a numbered heading: a short title with a multi-level number such as `5.2.1 Title`, with no full stop at the end and no tab after the number. The rule recorded is `Numbered heading text (no Heading style)`. A real Heading style always wins. Single-level numbers such as `5 Title` are not picked up by this rule.
4. **Numbered body clauses are not headings.** A line like `7.3.7<tab>Text`, or one whose number is followed by a tab, is treated as a clause, not a section. The tool also checks how the target writes its own clauses.
5. **Edits before any heading** have no section. The review shows "no heading found before this change".

### The number-and-title check (section ambiguous)

When the tool needs the section to place an edit (parts 2 and 3), it checks the CR's section against the target's headings:

| What it finds | Result |
|---|---|
| The number exists in the target and the title agrees (the same, or at least 85% similar) | Trusted. The section is used. |
| The number exists but the title is different (renamed, or renumbered by earlier insertions) | **Section ambiguous.** |
| The number is not in the target but a heading with the same title is | **Section ambiguous** ("title-only match"). |
| Neither the number nor the title is found | Not flagged. The search falls back to the whole document. |
| The CR heading has no number | Not checked. There is nothing to compare. |

For an ambiguous section the tool **does not guess**: the edit is not placed and the AI is not asked. It appears in **Review by section** with a red "Section ambiguous" badge, the CR's sentence and the candidate target headings ("by number" and "by title"), so a person can confirm the section.

Target section numbers are worked out by counting Heading 1 to 9 paragraphs in the target, in order. If an earlier CR or the target itself has numbering that Word generates differently, the numbers can differ from what you see in Word. That is a common cause of "number and title disagree".

</details>

<details>
<summary>Part 2: Locating the paragraph in the target</summary>

For each CR paragraph that contains a change, the tool takes the paragraph's text **as it read before the change** and tries these steps in order. It stops at the first step that finds a paragraph.

| Step | What it does | Rule shown in the review |
|---|---|---|
| 0 | **Split paragraph.** If the CR splits one target paragraph in two, the position of the earlier part is used and the other steps are skipped. | paragraph position (split paragraph) |
| 1 | **Exact text match inside the CR's section.** Whitespace is collapsed. If the same text appears more than once, the first hit after the last matched position wins. | exact text match in the CR's section |
| 2 | **Close match inside the CR's section.** Text of 12 or more characters, at least 80% similar. The best score wins. | close text match (at least 80% similar) in the CR's section |
| 3 | **Exact, then close match in the whole document.** Used only when steps 1 and 2 found nothing, or the section was not usable. | … in the whole document |
| 4 | **Section check.** If the section is ambiguous (see Part 1), the edit is queued for a person and the next steps are skipped. | section ambiguous |
| 5 | **Section context.** In the CR's section, take the one paragraph that contains **all the deleted words**. Failing that, the most similar paragraph above 60%. | section context |
| 6 | **"Is it really new text?" check.** Only inside a new-section block. If something in the target is at least 50% similar, the edit is not treated as new text. | (none) |
| 7 | **AI judge** (Part 3). | AI-assisted choice among candidates |
| 8 | **Give up.** The edit is listed as not applied, with a reason. | (none) |

Points that explain many results:

- **Section first.** The tool looks in the CR's own section before the rest of the document, so an identical or similar paragraph in another section does not win.
- **Cursor.** The cursor is the last matched position. It only breaks ties between identical paragraphs and adds a +0.02 bonus to fuzzy matches after it. It does not restrict anything.
- **Possible duplicate.** If an edit's exact text matches two or more identical paragraphs (inside the section if the match was made there), the first one is used and the change is flagged **"Possible duplicate: N identical paragraphs matched, the first was used."** Boilerplate such as "None" or "Void" often causes this. Close look-alikes that tie are not flagged.
- **Matching uses paragraph text only.** Auto-numbering, fields and table-cell structure are not part of the text, so they can cause misses.
- **Edits at or above about 80% similarity are placed by the rules.** The AI is not used for them.

</details>

<details>
<summary>Part 3: When the AI is called</summary>

The AI is a last resort. An edit reaches it only when **all** of these are true:

1. Steps 0 to 5 above all found nothing.
2. The CR's section is **not** ambiguous. Ambiguous sections go to a person, not the AI.
3. The edit is not inside a new-section block, or it is but looks at least 50% similar to an existing paragraph.
4. The AI is available and fewer than 40 AI calls have been made in this merge.

### What the AI is shown

The code builds a closed list of options:

- **Section found, 8 or fewer paragraphs in it:** every paragraph of that section, in document order. (The labels A to H limit this to 8.)
- **Otherwise:** the 3 most similar paragraphs (at least 30% similar). They come from the CR's section if it was found, or from the whole document if not.

Each option gets a letter and shows its section heading and full text. A **NONE** option is always added. The AI also receives the CR file name, the CR's section heading, the sentence the edit sits in, and the tracked insertions and deletions.

The prompt tells it to choose exactly one id, to choose NONE unless one candidate is clearly the same paragraph, and never to write or suggest document text. It replies with JSON: a choice and one or two sentences of reasoning. The model is **GPT-4.1** through the Understand Tech API (`UT_API_KEY`).

### What the code does with the answer

| Answer | Result |
|---|---|
| A valid letter | That paragraph becomes the match. The CR's own tracked text is applied there, with the same checks as any other match. Recorded as "AI-assisted choice among candidates". |
| NONE | Not placed. Listed as not applied. |
| A letter that was not offered | Rejected. Not placed. |
| An error, timeout or HTTP failure | Not placed. The review says the AI was unavailable. |

Every AI decision is recorded with the question, the options, the choice, the reasoning, the model and the outcome. They appear inside **Review by section**, under the clause the CR named, with the options the AI could choose from and the chosen one highlighted. **Download AI decisions (CSV)** is in the same card.

### Other things to know

- **Diagrams.** A new diagram that the rules cannot place triggers a separate question. The AI picks one of up to 3 target sections and the diagram goes at the end of it. The AI cannot see the image. It gets only the diagram type, the alt text and nearby text. The diagram itself is copied unchanged from the CR.
- **Cache.** Review and Apply ask the same questions, so good answers are cached in memory (up to 200). The second run does not call the AI again. Errors are not cached. The cache is lost when the server restarts.
- **The 40-call cap** limits cost. Edits after the cap are not placed.
- **Not deterministic.** The same question could get a different answer on another day. A person should confirm AI choices in the review.
- **Check the connection.** The **Check AI connection** button on the home page makes a live GPT-4.1 call and shows the latency or the error.

</details>

<details>
<summary>Part 4: Placing the tracked change in the target</summary>

Once the paragraph is known, the tool does not edit the target straight away. It works in two passes, so two CRs that edit the same paragraph never overwrite each other.

### Pass 1: turn CR changes into edits on the target text

1. **Read the CR paragraph as segments:** plain, deleted or inserted. Each tracked piece becomes an edit with a start and end position, the inserted or deleted text, the author, the date and a group number. Neighbouring changes, such as delete "m" and insert "M", share a group because they are one replacement.
2. **Map the positions onto the target text.**
   - If the CR's original paragraph text equals the target's, the positions are used as they are.
   - If it differs slightly, the two texts are compared and an edit is accepted only when the text it deletes is identical at the mapped position.
   - Otherwise the edit is re-anchored by context: the deleted text is searched for in the target and each hit is scored by how many characters to its left and right match the CR (at least 4). A pure insertion is searched within 40 characters of the expected spot. These edits are labelled "re-anchored by the text around it".
   - If an edit still cannot be placed, it is skipped and listed as unapplied. **A group is all or nothing**: if one half of a replacement cannot be placed, the other half is dropped too, so you never get a new "M" next to the old "m".
   - Text the CR author removed **without** tracking, right next to a tracked change, is also struck in the target as part of the same replacement.
3. **Conflict check against other CRs.** Before an edit is accepted it is compared with edits already accepted for the same paragraph:
   - An identical edit is applied once.
   - An overlapping deletion is skipped. The earlier file wins.
   - Two insertions at the same spot are both applied, in file name order, and flagged.
   - An insertion already in the target from the same author with the same text is skipped as already present.
4. **Whole-paragraph deletions.** If every character is deleted and the CR also deletes the paragraph mark, the paragraph is marked for deletion as a whole.
5. **Result check.** When only one CR edited the paragraph, the tool simulates the result and compares it with the CR's own final wording. It drops an added leading or trailing space that the target already has, adds leftover characters next to a change as extra deletions, and reports differences it cannot repair. When several CRs edited one paragraph this check is skipped, because their combined wording cannot be compared with one CR.

### Pass 2: rewrite the paragraph

For each target paragraph with accepted edits:

- The paragraph is flattened into characters, each with its own run formatting. Non-text items such as diagrams, fields and bookmarks are kept as opaque units.
- Each character is tagged `plain`, `del` (inside a deleted range) or `ins` (inserted text at its position).
- The paragraph is written back: plain groups become ordinary runs, `ins` groups become Word `w:ins` elements and `del` groups become `w:del` elements. Each tracked element gets a new unique id and carries the **CR's author and date**, so Word's review pane shows the original author, not the tool.
- **Formatting comes from the target's neighbouring text, not from the CR.** Only bold, italic and underline are kept from the CR run, and only where the CR run itself has them.
- An inserted diagram is copied with its supporting parts and relationship ids. A deleted diagram is wrapped in `w:del` so it appears struck.

### New paragraphs, sections, tables, columns and diagrams

These do not go through the paragraph rewrite. They are built separately and inserted after an anchor paragraph in the target, marked as tracked insertions, with styles taken from the target. A new section is placed by its number: before the first later sibling, or at the end of its parent, whichever applies. A column inserted by the CR into an existing table is added to the matching target table cell by cell.

### New rows in an existing table

When a CR table has tracked-inserted rows but also rows that already exist (a new requirement at the bottom of a requirements table, for example), the tool adds real rows to the target's table instead of loose paragraphs. A row counts as new if Word marked the row as inserted, **or** if every word in it is a tracked insertion even though the row has no marker (Word often writes new rows this way).

1. The CR table's untouched rows are matched to the target tables' rows, by the whole row's text, or by the first cell (such as a requirement ID). At least 60% of them must match, and the cell counts must agree.
2. A run of new rows goes **after the nearest matched row above it**. If the new rows open the table, they go before the first matched row below.
3. Each new row copies the layout of the matched target row (cell widths, borders, shading). The cell text comes from the CR, in the target's paragraph style, as a tracked insertion with the CR's author and date.
4. If the table has merged cells, or no rows match, the row is not recognised as part of that table and the old behaviour applies: its text is placed as new paragraphs.

The review lists these as "New table row".

### New paragraphs inside an existing table cell

A CR may add a paragraph, such as a NOTE, as the last paragraph of a cell in a table the target already has. The tool finds the paragraph just above it in the CR (it exists in the target), and inserts the new paragraph **inside that same target cell, straight after it**, as a tracked insertion in the cell's paragraph style. Previously new text was always placed after the whole table. If the paragraph above cannot be matched in the target, the old rules apply (Part 2 and the section rules).

### After placement

The tool verifies the draft: nothing existing was lost, inserted text is verbatim from the CRs, and the formatting of inserted text matches the target. Then it writes the new document part into the file, patches the relationships, content types and numbering, and adds every CR author to the people list so Word can show them.

</details>

<details>
<summary>Where to look in the code</summary>

| Topic | Where |
|---|---|
| Front page, headings, section rules | `_front_page_end`, `_heading_like`, `_target_headings` in `backend/app/docx_merge.py` |
| Section check | `_section_ambiguous`, `_section_window` |
| Paragraph search | `_match`, `_match_in_section`, `_near_match` |
| AI step | `_ai_pick` (options) in `docx_merge.py`; prompts and the HTTP call in `backend/app/ai_judge.py`; cache in `backend/app/routes_merge.py` |
| Placing changes | `_map_edits`, `_locate`, `rebuild_paragraph`, `verify_draft` |

</details>
