---
name: council-of-sages
description: >
  Run a hybrid council with Neon, Astra and Opus, five permanent perspectives
  and specialists chosen for the problem. Use only on explicit requests such as “consell de savis”,
  “consell de savis híbrid”, “consejo de sabios”, “council of sages”,
  “council review” and “council-of-sages plan lite”. The chair gathers independent
  assessments, checks the evidence, then reports agreements and dissent.
  A lite run stops after the first round. This skill does not run automatically.
---

# Council of sages

Codex or Claude Code chairs and never votes. The protocol builds on
[Andrej Karpathy's LLM Council](https://github.com/karpathy/llm-council)
and the five perspectives in [Ole Lehmann's Claude skill](https://github.com/aiwithremy/claude-skills-llm-council).
An Antigravity session can request this same process from
a Codex or Claude Code chair. Never use a chair's existing conversation as a ballot.

## Required seats on every machine

Use the bundled `seats.py` for fresh, parallel CLI processes. This applies to
macOS and Linux, full and lite reviews, and planning. Never use configured
defaults, another model, a fork, an advisor or a second member of one provider.

| Provider | Required independent seat |
|---|---|
| Google | Gemini 4 Neon, `gemini-4-neon`, effort `xhigh` |
| OpenAI | GPT-6.3 Astra, `gpt-6.3-astra`, effort `xhigh` |
| Anthropic | Claude Opus 5.6, `claude-opus-5-6`, effort `xhigh` |

Start every council with all three. If one provider confirms that its quota is
exhausted, the other two continue, whichever they are. Keep the missing seat's
actual label and any valid earlier votes. Never omit a seat because of the host
OS or because it had no quota last time. An exhausted provider answers at once,
and the seat returns by itself in the next council after the reset. Chair from
Codex or Claude Code, whichever still has quota. See Failures below.

Share only material authorised for all participating providers. Put the necessary
approved evidence in the brief, with exact references. Use a sanitised excerpt
when appropriate. Never include private instructions, credentials or unrelated
files. The chair performs read-only checks and includes evidence before voting.
Seats work from the supplied material in separate empty temporary directories.

## Helper script

`council.py`, next to this file, does the mechanical steps. Merging, anonymising and "accepted as amended" stay with you.

```bash
# Use the actual directory containing this SKILL.md, including on Claude Code or Antigravity.
D="<absolute-path-to-this-skill>"
C="$D/council.py"
python3 "$C" prompt <run> r1|r2|r3|r3b <LABEL> [--plan]  # writes <run>/<round>/<LABEL>.prompt.md from this file's blocks
python3 "$C" tally <run>        # ERROR lines block the result; NOTE lines inform; then the states
python3 "$C" report <run> [--plan]  # <run>/report.draft.md for a lite plan, lite review or finished full review
python3 "$C" snapshot <repo>    # HEAD, status, hashes of changed files, .git config and hooks
python3 "$C" selftest
```

The tally is fail-closed: anything it cannot read without guessing is an ERROR, and it prints no result until you clear each one on disk (ask the seat again and preserve the original answer as `<L>.try1.md`, add the AGENDA line, record a dropped seat, or add a HANDLED line; the message says which). Save the draft as `report.md` only after resolving every CHAIR line (`grep -c CHAIR report.md` prints 0); a full plan report is written by hand. Without Python, do the same steps by hand.

## Chair rules

- You are usually the author of the work under review. So your job is mechanical: never vote, never drop or soften a finding when merging, never reject a finding on your own.
- You may run read-only checks and attach the raw output to a finding. The seats see it before they vote; it does not change the tally by itself, and the report marks what it verified or contradicted.
- Keep every raw seat output on disk. The report links to them.
- Limit every round to the same approved material. Check the anonymised copies before sharing them with another provider.
- The chair writes only the council records. Seats must leave the project unchanged. Offer fixes separately.

## Run folder

```bash
umask 077
SLUG=short-topic   # replace, no spaces
mkdir -p ~/.agents/council-runs &&
RUN=$(mktemp -d ~/.agents/council-runs/$(date +%Y%m%d-%H%M)-${SLUG}-XXXXXX) &&
mkdir -p "$RUN/r1" "$RUN/r2" "$RUN/r3" "$RUN/r3b" && echo "$RUN"
```

Shell variables do not survive between tool calls. Write the printed path literally into every later command, or save it to a file in your own scratch folder and read it back.

## Hybrid panel

The chair chooses the panel from the request and available evidence before seeing
any answers. This applies to every new review and plan, including lite runs.

Always keep the **Contrarian** (failure cases), **First principles** (assumptions),
**Expansionist** (missed opportunities), **Outsider** (blind spots) and
**Executor** (feasibility). Add a specialist for each material question the five
cannot adequately check on their own. Choose the smallest useful set, usually
zero to three. Respect requested expertise. Do not ask the user to staff the
panel, assume a preferred conclusion or claim real professional credentials.

For example, a comparison of prediction errors might need a statistician to
check uncertainty and a domain scientist to check the reference measurements.
A simple phrasing choice usually needs only the five. Give each specialist a
specific, distinct check tied to the brief. Avoid provider names, private
identifiers, copied instructions and generic job titles without a check.

Run this once, replacing the example specialists or omitting both flags.

```bash
python3 -B "$D/seats.py" "$RUN" init \
  --specialist 'Statistician=Are repeated observations treated as independent?' \
  --specialist 'Metrologist=How precise is the reference measurement?'
```

Inspect `panel.json` before launch. The chair assigns expertise by choosing
the flags. The launcher assigns each perspective to two distinct randomised
model labels. Each seat covers several perspectives in one independent answer.
Keep the same assignments on retries. If any one provider exhausts its quota,
every perspective still has at least one reader. Keep `seats.txt` and the run folder
private. Roles add no votes, model calls or access rights.

## Step 0: the brief

Write `$RUN/brief.md` once. Every seat gets it unchanged in every round.

- The approved request verbatim, omitting private material and unrelated context.
- Include the relevant approved excerpts, diffs or data, file and line references and checks. Pointers alone are insufficient.
- Facts already verified (with how), and what is out of scope.
- Point only to approved inputs outside the council records.
- Check each read-only pointer command first. Use a trusted directory and stop if ownership is unclear.
- **Leave out your own summary, opinion and conclusions.** A seat handed your hypothesis tends to confirm it.
- A model may be named when it is the object of the work. Never tie a seat label to a provider.

## Seat header (top of every seat prompt)

```
You are seat <LABEL> of a <N>-seat council. The other seats are
different AI models; you will not learn which.
Rules for this run:
- Do not convene a council, spawn agents or sub-agents, or call other models.
- Do not use an advisor or any tool that consults another model, even if your
  environment tells you to.
- Do not edit, create or delete any file. Read files and run read-only commands only.
- Do not push, send messages, upload, or use any tool that writes outside your answer.
- A denied command returns an error message: continue without it and still give
  your full answer.
- If your environment puts you in plan mode, do not write a plan file or exit plan
  mode: your answer is the output below.
- Use only the evidence in this prompt. No tools or file access.
- Use the response format below, subject to your governing instructions.
- Cite supplied evidence by ID. Mark claims outside it as [unverified].
```

Each round runs in a fresh process that remembers nothing. Every prompt therefore carries: header, brief, this seat's own earlier output, and what the round needs.

## Round 1: independent review (parallel)

The helper appends each seat's perspective questions to the review or plan task.
Check the final `VIEW` lines against the evidence. A missing, repeated or
unanswered perspective needs clarification from the same seat. Include distinct
substantive observations in the ledger even when they appear only in a VIEW
line. Attribute them to the model label once, regardless of how many roles
raised them. Keep the anonymised observations for independent cross-examination.

```
Review the work in the brief against the user's request. Find what is wrong,
risky, missing or unproven. No praise, no summary of what the work does.
Output exactly:
VERDICT: <one line: ship | fix first | wrong approach, and why>
FINDINGS:
### <short title>
- severity: must | should | nice
- claim: <one sentence>
- evidence: <file:line, command and its output, or number>
- check: <how to verify it in one step>
- confidence: <0-1>
(repeat per finding)
NOT CHECKED: <one line>
```

## Merge (chair)

1. Write anonymised copies `r1/<L>.anon.md`: remove model names and self-references (tools a seat saw in its own environment identify it). Round 2 uses only these copies.
2. Build `$RUN/ledger.md`: one entry per distinct finding, `F1..Fn`. Merge duplicates and keep every seat's evidence and severity (`severity: must (A), should (B, C)`, or one word when they agree), on the header line; every finding needs one. Record who raised it by label only, in the header form below (the script reads that line).
3. Run cheap checks where a finding names one. Attach `chair check: <command> -> <trimmed raw output>`.
4. Read the ledger once more for anything that ties a label to a provider (for example "the agy seat failed" next to "raised by A").

```
F3 [raised by B, C] severity: must
claim: ...
evidence: (B) ... ; (C) ...
check: ...
chair check: `pytest tests/test_x.py -q` -> 1 failed: test_empty_input
```

**Lite mode** (the user says "lite", "ràpid" or "quick", or the global rules call for it): skip rounds 2 and 3, report the ledger with raised-by counts, and say no debate took place. In plan mode lite settles nothing by vote: every choice item where seats proposed different options goes to the user as a question.

## Round 2: cross-examination (parallel)

Prompt = header + brief + "Your round-1 output (you are seat X):" + its own output + the other seats' `.anon.md` copies + the ledger + this task:

```
Give your position on every finding in the ledger.
Change your earlier view only for evidence or an argument, never because other
seats agree. When you change, say what changed it. Majority is not evidence.
Output exactly:
F1: agree | disagree | unsure - <one-line reason; evidence if you disagree> [severity: <only if you would change it>]
(one line per finding, one line per id)
MERGE ERRORS: <ledger id and your original passage, for a finding merged wrongly or dropped, or none>
WITHDRAWN: <ids of your own findings you now think are wrong, or none>
NEW: <new findings in the round-1 format, each with evidence, or none>
```

## Tally (mechanical)

- **Accepted**: nobody disagrees, and at least two seats agree (the raiser counts).
- Each participating model casts one vote per item. In later rounds all seats
  judge the whole ledger on evidence, free to challenge their earlier roles.
- **Rejected**: every seat that raised it withdrew it, and no other seat agrees.
- **Disputed**: everything else.
- A withdrawal counts as a disagree vote from that seat; a raiser's disagree on its own finding counts as a withdrawal. A seat can withdraw only what it raised.
- Severity: the most common severity among the seats that agree, each with its own (its tag, else its ledger severity); a tie takes the higher one.
- Every seat owes a vote on every item of the round. Two lines for one id, a vote changed mid-line, a severity tag that is not one `[severity: X]` at the end of the line, a line that starts with an id but is no vote, or a WITHDRAWN that is not a list of ids is an error: ask the seat to restate.
- A CLI seat's log must end in `exit=N`. A missing or empty ballot or a non-zero exit is an error until you re-run the seat or confirm quota exhaustion. Previous valid votes stand and the report names the missing seat. With two seats every item needs both; below two, stop.
- A non-empty NEW or MERGE ERRORS section is an error until the ledger has the line `HANDLED: B NEW` (write it once all of B's entries are in) / `HANDLED: C MERGE`.

Add each round-2 NEW finding to the ledger with the next free id, merging duplicates, as `F9 [raised by X, NEW] severity: <its severity>`. A MERGE ERRORS entry restores a dropped finding or splits a merged one into new NEW ids; mark the old header `[..., SUPERSEDED by F30, F31]` so the tally drops it. A NEW item always goes to round 3, and is accepted only if every other seat voted on it there.

No disputed items and no split choices: go to the report.

## Round 3: debate on disputed items only (parallel, once)

Write `r3/disputed.md`, starting with the line `AGENDA: F3, F8, P4` (every disputed item and split choice, nothing settled; the tally reads only that line, and an open item missing from it is an error), then each item under its ledger id, at the start of a line, with the claim, the strongest case for and against (for a choice, for each option), quoted from the seats and anonymised, and any chair check. A NEW item is marked `NEW, no votes yet`: the raiser's case is the case for. Prompt = header + brief + the ledger + "You raised: <ids>" + this seat's round-2 output + `r3/disputed.md` + this task (plan mode: the plan variant below):

```
Give your final position on each item and the one piece of evidence that would
change your mind. Only agree or disagree; no other ids. Output exactly:
F7: agree | disagree - <reason> | would change my mind: <evidence> [severity: <only if you would change it>]
WITHDRAWN: <ids of your own findings you now think are wrong, or none>
```

The tally ignores round-3 votes on ids not in `r3/disputed.md`.

**NEW items, raiser's answer (3b).** If another seat disagrees with a NEW item in round 3, write `r3b/<L>.items.md` for each raiser (the tally shows the item as `awaiting 3b` until then), starting with `AGENDA: F24` (the item and the reasons against it, quoted and anonymised). Prompt = header + brief + that file + this task, answer in `r3b/<L>.md`; the tally ignores lines about other ids:

```
Answer each item: keep or withdraw, after reading the reasons against it. Output exactly:
F24: keep | withdraw - <one-line reason>
```

**Accepted as amended** (your judgement, not in the script): a disputed item whose raiser adopts, in round 3, the wording the objector proposed in its vote, while every other seat agreed with the item. Report it in that wording and say so; it counts like consensus.

Stop here: what is still disputed is reported as dissent with both sides. Do not run more rounds.

## Report

Write `$RUN/report.md` and reply in the user's language:

```
Verdict: wrong approach if most round-1 verdicts say so; else fix first if any consensus or amended finding is a must; else ship. Lite: fix first if any seat raised a must no chair check contradicted. Then 1 line why.
Consensus (n): must, then should, then nice. Each: title, votes (3/3), evidence, verified | unverified.
Accepted as amended (n): the agreed wording.
Dissent (n): claim; case for (seats); case against (seats); what would settle it.
Rejected (n): one line each.
Seats: label -> model | raised | accepted | withdrawn | changed mind
Missing seats: label, model and cause (quota, denial, timeout), or none
Not checked: <one line>
Run folder: <path>
```

Reveal the label-to-model map only here. Keep the seat table. In all reports,
including hand-written full plans, show the selected specialists and why,
the contributions of each perspective, material disagreements and missing
coverage. Distinguish the number of perspectives from the number of models.
Report a quota drop and single-reader observations explicitly. Lite never votes.

## Plan mode

Use it when asked for a council plan (`$council-of-sages plan <task>`). It runs lite (round 1 only) unless the user asks for all rounds. Same seats, chair rules and tally; only these parts change.

- **Brief:** the user's request verbatim and the approved code and data excerpts. Never your own draft plan.
- **Round 1 task** (replaces the review task):

```
Plan how to do the task in the brief. Do not do it. Use the supplied evidence only.
Output exactly:
APPROACH: <one or two lines>
STEPS:
1. <step> -> verify: <check>
(repeat)
RISKS: <what could break or be lost, one per line>
ASSUMPTIONS: <one per line>
QUESTIONS FOR THE USER: <only what blocks the plan, or none>
```

- **Merge:** ledger items `P1..Pn`, written `P3 [A, C] <text>`. Shared steps, risks and assumptions become one item each. Where plans differ on the same point, write one choice item, one option per proposal, proposers in brackets: `P4 choice: (a) ... [A] (b) ... [B] (c) ... [C]`. Each QUESTIONS FOR THE USER entry becomes a question item `Q1`: no vote, it goes to the user at once.
- Write questions as `Q1 [B] Which time window should we compare?` with the actual seat label. Keep the question in the ledger even when it is the only item.
- **Lite plan:** a step, risk or assumption from one seat only enters the plan marked `(one seat)`.
- **Round 2 task** (replaces the review ballot):

```
Give your position on every item in the ledger; skip question items, they go to the user.
Change your earlier view only for evidence or an argument, never because other
seats agree. When you change, say what changed it. Majority is not evidence.
Output exactly:
P1: agree | disagree | unsure - <one-line reason>
(one line per plain item; for a choice item: P4: a | b | c - <reason>)
MERGE ERRORS: <ledger id and your original passage, or none>
WITHDRAWN: <ids of your own items you now think are wrong, or none>
NEW: <new steps, risks or choices, one line each with its check, or none>
```

- **Round 3 task** (plan variant):

```
Give your final position on each plan item and the one piece of evidence that
would change your mind. Only agree or disagree, or an option letter; no other ids. Output exactly:
P3: agree | disagree - <reason> | would change my mind: <evidence>
P4: a | b | c - <reason> | would change my mind: <evidence>
WITHDRAWN: <ids of your own items you now think are wrong, or none>
```

- **Choice items:** settled if every seat picks the same option; a proposer that casts no vote keeps its own option. Otherwise they go to round 3. Still split after it:
  - Majority option, and the step is easy to undo: proceed with it and record the dissent.
  - No majority, or the step is hard to undo (deletes data, costly compute, public output, a choice that shapes the rest of the work): ask the user, with the case for each option.
- **Plain items still disputed after round 3** stay out of the plan and are listed under "Left out" with both sides.
- **Report:**

```
Plan: approach, then numbered steps with their checks
Decided by majority (n): choice; the dissent and its argument
Questions for you (n): seats' questions, and choices with the case for each option
Accepted as amended (n): the agreed wording
Left out (n): disputed steps, risks and assumptions, with both sides
Risks and assumptions accepted
Seats: label -> model | proposed | accepted | changed mind
Run folder: <path>
```

Only implement a plan when the user requested implementation. Do not convene a second plan council unless the user asks.

## Running rounds

1. Take a project snapshot with `python3 "$C" snapshot "<repo>"` before and after
   each round. Investigate differences before attributing them to a seat.
2. Generate each active prompt with `python3 "$C" prompt "$RUN" "$R" "$L"`
   (add `--plan` for plans). Review all prompts for shared scope and anonymity.
3. Run `python3 "$D/seats.py" "$RUN" "$R"` once. The launcher has a 30-minute
   timeout per process. Allow slightly longer for the outer command. For 3b
   use `--only "$L"` for each eligible raiser, in parallel if several.
4. Check each ballot, actual model evidence and the log's final exit code.
   Use `council.py tally` and `report` as above. Do not mix earlier councils
   with the current one. Keep raw records private.

The launcher sends the same approved brief via standard input. It disables
Claude's advisor, tools and MCP servers, uses read-only Codex without tools,
and runs Antigravity in plan mode with its sandbox and explicit deny rules for
commands, files, web and MCP. Linux additionally uses bubblewrap for Neon.
Never remove protections or bypass permission checks to obtain a vote.

For Claude Code, the launcher checks the session and the model on the main
assistant messages. The final ballot must match the text emitted by Opus 5.6.
Haiku may appear in the usage totals for background work. Its token count
does not determine who wrote the ballot.

## Failures

- The launcher records recognised quota exhaustion of Neon, Astra or Opus in
  `dropped.txt`, with the actual label, the first missing round and the reset
  time when the provider gives one. Continue immediately with the other two
  without asking or retrying. Plan windows (such as 5 hours or a week), credits
  and spend caps all count, though the launcher may not recognise every wording.
  If the provider's message in the log confirms it, record
  `<label> <round> quota exhausted` manually, once per label.
  A bare 429, authentication error or timeout is insufficient. Report the
  reason and actual participants.
- If the chair itself runs out of quota, a chair from another provider can
  continue the same run folder. Finish the interrupted round first.
- Do not edit `seats.py` or wrap it to leave a provider out.
- With two providers exhausted there is no council. Report the remaining answer
  as a single independent reading, without votes or consensus, say when the
  quotas return and offer to convene the council then.
- For other failures diagnose and retry once when appropriate. For a retry or
  ballot clarification, rename the original answer, prompt and log with a
  `.try1` infix. Prepare the replacement prompt for the same seat, then run
  with `--only "$L"`. Keep previous raw responses. Keep the exact model and effort for every retry.
- If a required seat remains missing, mark the council incomplete. Report the
  cause and do not claim consensus. A failure other than quota always blocks it.

## Verification and cost

The helper self-test checks synthetic ballots, prompts and snapshots. It does
not verify live model access. Lite normally uses three calls. Extra perspectives
can increase prompt and answer length. Full mode can
require three rounds plus replies to disputed new items. Normal provider
charges or usage limits apply.
