#!/usr/bin/env python3
"""Mechanical chair steps for council-of-sages: build seat prompts, check ballots, tally votes, draft the
report, snapshot a repo.

Fail-closed: anything ambiguous is an ERROR. With an error the tally prints no result and exits 1, and
`report` refuses. Every error names the chair action on disk that clears it.

Run folder: brief.md; seats.txt ("LABEL model" per line, plus " agent" for a seat run as an Agent, which
leaves no log); dropped.txt (optional, one "LABEL ROUND reason" per seat: the seat gives no answer from that
round on; r1 for a seat left out from the start); ledger.md; r1/ r2/ r3/ r3b/ with <L>.prompt.md and <L>.md per seat, and for a CLI seat <L>.err
or <L>.log whose last line is "exit=N"; r1/<L>.anon.md (anonymised copies); r3/disputed.md and
r3b/<L>.items.md, each with an "AGENDA: F3, F8" line.
"""
import collections, hashlib, io, os, pathlib, re, subprocess, sys, tempfile

sys.dont_write_bytecode = True
import panel

SKILL = pathlib.Path(__file__).with_name("SKILL.md")
SEV = ["nice", "should", "must"]
ROUND_WORDS = {"r2": {"agree", "disagree", "unsure"}, "r3": {"agree", "disagree"}, "r3b": {"keep", "withdraw"}}
ROUNDS = ("r1", "r2", "r3", "r3b")
VOTE = re.compile(r"^\s*(?:[-*]\s+)?\**([FP]\d+)\**(?:\s*\([^)]*\))?\s*\**\s*:\s*\**\s*\(?([A-Za-z]+)\)?\**(.*)$")
IDSTART = re.compile(r"^[\s#*+\-]*\**[FPQ]\d+\b", re.I)
HEADER = re.compile(r"^(?:#+\s*)?\**([FPQ]\d+)\**\s*(choice\s*:)?\s*\[([^\]\n]*)\](.*)$", re.I)
BARE_CHOICE = re.compile(r"^(?:#+\s*)?\**([FP]\d+)\**\s+choice\s*:(.*)$", re.I)
KEY = re.compile(r"^[\s#*\-]*(WITHDRAWN|NEW|MERGE ERRORS|NOT CHECKED|VERDICT)\s*\**\s*:", re.I)
NONE = re.compile(r"^(none|nothing|n/a|no|-|—)\s*[.!]?\s*(\([^)]*\))?\s*$", re.I)
AGENDA_LINE = re.compile(r"^\s*AGENDA\s*:(.*)$", re.M | re.I)
HEADS = re.compile(r"^\s*[#*_]*\s*(verdict|findings|approach|steps)\s*[*_]*\s*(?::\**(.*))?$", re.I | re.M)
EXIT = re.compile(r"^exit=(\d+)$")
SEVTAG = re.compile(r"^(must|should|nice)(\s*$|\s+[-–—](?!>)\s|\s*[:;]\s)", re.I)
VERDICT_OK = re.compile(r"(ship|fix first|wrong approach)(?=\s*$|\s*[,.;:—–(]|\s+-\s|\s+because\b)", re.I)
SEVWORD = re.compile(r"^(must|should|nice)(?:\s*\(([^)]*)\))?$", re.I)
OPEN = ("disputed", "to round 3", "awaiting 3b")
num = lambda i: (i[0], int(i[1:]))


class Run:
    """A run folder with its seats and voters; errors block the result, notes only inform."""

    def __init__(self, run):
        self.run = pathlib.Path(run)
        self.errors, self.notes, self.handled, self.retired, self.agents, self.newsec, self.mergesec = [], [], set(), {}, set(), set(), set()
        for f in ("seats.txt", "ledger.md"):
            if not (self.run / f).exists():
                sys.exit(f"missing in {self.run}: {f}")
        self.map = {}
        for l in (self.run / "seats.txt").read_text().splitlines():
            p = l.split()
            if len(p) > 2 and p[-1].lower() == "agent":
                self.agents.add(p[0])
                p = p[:-1]
            if p and p[0] in self.map:
                self.err(f"seats.txt: label {p[0]} appears twice; keep one line per seat")
            elif p:
                self.map[p[0]] = " ".join(p[1:])
        self.dropped = {}                                  # label -> first round with no ballot
        if (self.run / "dropped.txt").exists():
            for l in (self.run / "dropped.txt").read_text().splitlines():
                p = l.split()
                if not p:
                    continue
                if len(p) < 2 or p[0] not in self.map or p[1] not in ROUNDS:
                    self.err(f"dropped.txt: bad line {l!r}; write 'LABEL r1|r2|r3|r3b reason'")
                elif p[0] in self.dropped:
                    self.err(f"dropped.txt: two lines for {p[0]}; keep the one with the earliest round")
                else:
                    self.dropped[p[0]] = p[1]
        self.kind = None
        self.roles, self.readings = {}, {}
        try:
            self.roles = panel.load(self.run)
        except (ValueError, OSError) as exc:
            self.err(f"panel.json: {exc}")
        self.voters = self._voters()
        self.lite = not any(self.started(r) for r in ROUNDS[1:])

    def err(self, msg):
        self.errors.append(msg)

    def started(self, rnd):
        d = self.run / rnd
        return d.is_dir() and any(d.iterdir())

    def exit_code(self, rnd, s):
        """('ok', None) for an Agent seat with no log; else ('ok'|'bad'|'nomark'|'nolog', code). Each <L>.err or
        <L>.log must end in a line exit=N."""
        logs = [self.run / rnd / f"{s}.{e}" for e in ("err", "log") if (self.run / rnd / f"{s}.{e}").exists()]
        if not logs:
            return ("ok" if s in self.agents else "nolog"), None
        codes = []
        for f in logs:
            lines = [l.strip() for l in f.read_text(errors="replace").splitlines() if l.strip()]
            m = EXIT.match(lines[-1]) if lines else None
            if not m:
                return "nomark", None
            codes.append(int(m.group(1)))
        return ("ok" if max(codes) == 0 else "bad"), max(codes)

    def exit_error(self, rnd, s, state, code):
        what = {"nomark": "log does not end in a line 'exit=N'", "bad": f"exited with {code}",
                "nolog": f"no {s}.err or {s}.log (an Agent seat needs ' agent' after its model in seats.txt)"}[state]
        return (f"{rnd}/{s}: {what}; retry once if appropriate (preserve {s}.try1.md). "
                "Only confirmed Neon quota exhaustion permits dropping a seat.")

    def _voters(self):
        out, kinds = [], {}
        if not (self.run / "r1").is_dir():
            self.err("r1/ folder missing: a council needs round-1 answers")
            return out
        for s in self.map:
            f = self.run / "r1" / f"{s}.md"
            if self.dropped.get(s) == "r1":
                continue
            heads, nverdict = {}, 0
            for m in HEADS.finditer(f.read_text(errors="replace") if f.exists() else ""):
                nverdict += m.group(1).lower() == "verdict"
                heads.setdefault(m.group(1).lower(), (m.group(2) or "").strip(" *"))
            kind = ("review" if "findings" in heads and nverdict == 1 and VERDICT_OK.match(heads.get("verdict", ""))
                    else "plan" if "steps" in heads and heads.get("approach") and not heads["approach"].startswith("<") else None)
            state, code = self.exit_code("r1", s)
            if state == "ok" and kind:
                out.append(s)
                kinds[s] = kind
                if self.roles:
                    try:
                        panel.check_prompt(self.roles, s, (self.run / "r1" / f"{s}.prompt.md").read_text())
                        self.readings[s] = panel.observations(self.roles, s, f.read_text())
                    except (ValueError, OSError) as exc:
                        self.err(f"r1/{s}: {exc}. Preserve originals and clarify with the same seat.")
            elif self.dropped.get(s) == "r2" and not self.roles:
                continue
            elif state != "ok":
                self.err(self.exit_error("r1", s, state, code))
            else:
                self.err(f"r1/{s}: no valid answer (one VERDICT: ship | fix first | wrong approach, plus FINDINGS:; or "
                         f"APPROACH: and STEPS:); retry once (preserve {s}.try1.md) or report an incomplete council")
        if len(set(kinds.values())) > 1:
            self.err(f"round-1 answers mix review and plan formats ({', '.join(f'{s} {k}' for s, k in kinds.items())}); re-run the odd seat")
        self.kind = next(iter(kinds.values()), None)
        if len(out) < 2:
            self.err(f"only {len(out)} valid round-1 answer(s): fewer than two seats, stop and tell the user")
        return out

    def expected(self, rnd):
        """Voters who owe a ballot in round `rnd`."""
        order = {r: k for k, r in enumerate(ROUNDS)}
        return [s for s in self.voters if s not in self.dropped or order[self.dropped[s]] > order[rnd]]


def block(start):
    """The skill's fenced block whose first line starts with `start`."""
    blocks, cur = [], None
    for line in SKILL.read_text().splitlines():
        if line.startswith("```"):
            if cur is None:
                cur = []
            else:
                blocks.append("\n".join(cur))
                cur = None
        elif cur is not None:
            cur.append(line)
    for b in blocks:
        if b.startswith(start):
            return b
    sys.exit(f"block not found in SKILL.md: {start!r}")


def ids_in(text, R=None, where=""):
    """Ids in an AGENDA, WITHDRAWN or SUPERSEDED list; a range such as F2-F4 must sit on one line, keep one
    prefix and run upwards, else it is an error (when R is given) and adds nothing."""
    out = set()
    for a, p2, b in re.findall(r"\b([FPQ]\d+)(?:[ \t]*[-–][ \t]*([FPQ]?)(\d+))?\b", text):
        if b and ((p2 and p2 != a[0]) or int(b) < int(a[1:])):
            if R:
                R.err(f"{where}: range {a}-{p2}{b} mixes prefixes or runs backwards; list the ids one by one")
            continue
        out |= {f"{a[0]}{k}" for k in range(int(a[1:]), int(b) + 1)} if b else {a}
    return out


def agenda_of(R, path):
    m = AGENDA_LINE.search(path.read_text(errors="replace"))
    if not m:
        R.err(f"{path.parent.name}/{path.name}: needs an 'AGENDA: F3, F8' line listing every item; add it")
        return set()
    return ids_in(m.group(1), R, f"{path.parent.name}/{path.name}")


def ledger(R):
    """{id: item} from header lines: 'F3 [raised by B, C] severity: must', 'F3 [B, C] severity: must (B), should (C)',
    'P3 [A, C] text', 'F9 [raised by B, NEW] severity: should', 'P4 choice: (a) x [A] (b) y [B]' (options may
    continue on lines starting with '('), 'Q1 [A] question'. '[A, SUPERSEDED by F30, F31]' retires an id.
    'HANDLED: B NEW, C MERGE' records that a seat's NEW or MERGE ERRORS section was dealt with."""
    lines = (R.run / "ledger.md").read_text().splitlines()
    labels = {s.upper(): s for s in R.map}
    items = {}
    for n, line in enumerate(lines):
        h = re.match(r"^\s*HANDLED\s*:(.*)$", line, re.I)
        if h:
            for x in h.group(1).upper().replace("MERGE ERRORS", "MERGE").split(","):
                if len(x.split()) >= 2:
                    R.handled.add(tuple(x.split()[:2]))
            continue
        m = HEADER.match(line)
        bm = None if m else BARE_CHOICE.match(line)
        if not (m or bm):
            if IDSTART.match(line) or (re.search(r"\b[FPQ]\d+\**\s*\[", line, re.I) and not re.match(r"^\s*[-*]?\s*\w[\w ()]*:", line)):
                R.err(f"ledger: line starts with an id but is not a header: {line.strip()[:70]!r}; "
                      "use 'F3 [raised by B] severity: must', 'P3 [A] step', 'Q1 [B] question' or a body line starting with 'key:'")
            continue
        i = (m or bm).group(1).upper()
        if i in items or i in R.retired:
            R.err(f"ledger: {i} has two headers; keep one")
            continue
        chunks = [c for c in (re.sub(r"^raised by\s+", "", c.strip(), flags=re.I) for c in (m.group(3).split(",") if m else [])) if c]
        sup = next((k for k, c in enumerate(chunks) if c.upper().startswith("SUPERSEDED")), None)
        if sup is not None:
            R.retired[i] = ids_in(", ".join(chunks[sup:]), R, f"ledger: {i}")
            continue
        raisers, new = set(), False
        for c in chunks:
            if c.upper() in labels:
                raisers.add(labels[c.upper()])
            elif c.upper() == "NEW":
                new = True
            else:
                R.err(f"ledger: {i} bracket entry {c!r} is not a seat label, NEW or SUPERSEDED")
        rest = m.group(4) if m else bm.group(2)
        choice = bool(bm) or bool(m and m.group(2)) or bool(re.match(r"\s*choice\s*:", rest, re.I))
        if choice:
            rest = re.sub(r"^\s*choice\s*:", "", rest, flags=re.I)
        kind = "question" if i.startswith("Q") else "choice" if choice else "plain"
        sev = {}
        sm = re.search(r"\bseverity\s*:(.*)$", rest, re.I)
        if sm:
            text = sm.group(1).strip().rstrip(".;").strip()
            parts = [p.strip() for p in re.split(r",(?![^()]*\))", text)]
            for p in parts:
                pm = SEVWORD.match(p)
                names = [x.strip().upper() for x in pm.group(2).split(",")] if pm and pm.group(2) else None
                if not pm or (names is None and len(parts) > 1) or (names and any(x not in labels for x in names)) \
                        or (names and any(labels[x] in sev for x in names)):
                    R.err(f"ledger: {i} severity {text!r} is not 'must|should|nice' or 'must (A), should (B, C)'; fix the header")
                    sev = {}
                    break
                for s in ([labels[x] for x in names] if names else sorted(raisers)):
                    sev[s] = pm.group(1).lower()
            else:
                if set(sev) != raisers:
                    R.err(f"ledger: {i} severity names {sorted(sev)}, but its raisers are {sorted(raisers)}; name each raiser once")
        elif kind == "plain" and i.startswith("F"):
            R.err(f"ledger: {i} has no severity; add 'severity: must|should|nice' to its header line")
        options, proposers = {}, {}
        if choice:
            text = rest
            for l2 in lines[n + 1:]:
                if not re.match(r"^\s*[-*+]?\s*\([a-h]\)", l2):
                    break
                text += " " + re.sub(r"^\s*[-*+]?\s*", "", l2)
            for o, seg in re.findall(r"\(([a-h])\)\s+(.*?)(?=\s\([a-h]\)\s|$)", text):
                if o in options:
                    R.err(f"ledger: choice {i} has option ({o}) twice (no option text may contain '({o}) '); rephrase it")
                who = re.findall(r"\[([^\]]*)\]", seg)
                options[o] = re.sub(r"\s*\[[^\]]*\][\s.;,]*(or)?\s*$", "", seg).strip(" ;,.")
                if not who or not who[-1].strip():
                    R.err(f"ledger: choice {i} option ({o}) names no proposer '[A]' (or its text holds '(x) '); fix the option")
                for c in (who[-1].split(",") if who else []):
                    c = c.strip()
                    if c and c.upper() not in labels:
                        R.err(f"ledger: {i} option ({o}) proposer {c!r} is not a seat label")
                    elif c and labels[c.upper()] in proposers:
                        R.err(f"ledger: choice {i} lists {c} under two options; keep one")
                    elif c:
                        proposers[labels[c.upper()]] = o
            if len(options) < 2:
                R.err(f"ledger: choice {i} needs at least two options '(a) ... (b) ...'")
        body = []
        for l2 in lines[n + 1:]:
            if HEADER.match(l2) or BARE_CHOICE.match(l2) or re.match(r"^\s*HANDLED\s*:", l2, re.I):
                break
            if l2.strip():
                body.append(l2.strip())
        if kind == "question" and R.roles and not raisers:
            R.err(f"ledger: {i} needs the asking seat, for example Q1 [B] Which baseline?")
        if kind == "plain" and not raisers:
            R.err(f"ledger: {i} names no raiser")
        for x in sorted((raisers | set(proposers)) - set(R.voters)):
            R.err(f"ledger: {i} names {x}, which has no valid round-1 answer; remove {x} from it (and the item if no one else raised it)")
        items[i] = dict(kind=kind, raisers=raisers, new=new, options=options, proposers=proposers, sev=sev,
                        text=rest.strip(), body=body)
    if R.roles and R.kind == "plan":
        if not items or any(i.startswith("F") for i in items):
            R.err("A plan ledger needs P items or Q questions. Use P1 [A] step or Q1 [B] question, never F findings.")
        if any(not it["text"] and not it["body"] for it in items.values()):
            R.err("Give each plan item or question its text.")
    for i, repl in R.retired.items():
        if not repl or not repl <= set(items) or any(items[x]["kind"] == "question" for x in repl):
            R.err(f"ledger: {i} is SUPERSEDED by {', '.join(sorted(repl, key=num)) or 'nothing'}, not all votable items in the ledger; add them")
    return items


def sections(text):
    """{KEY: body} for WITHDRAWN, NEW, MERGE ERRORS ...; a section runs to the next 'KEY:' line. Repeated NEW or
    MERGE ERRORS sections add up (a seat may write one 'NEW:' line per entry); for other keys the last one counts."""
    parts, cur = collections.defaultdict(list), None
    for line in text.splitlines():
        m = KEY.match(line)
        if m:
            cur = m.group(1).upper()
            parts[cur].append(line[m.end():])
        elif cur:
            parts[cur][-1] += "\n" + line
    empty = lambda v: NONE.match(v.strip().strip("*").strip())
    return {k: "\n".join(v.strip() for v in vs if not empty(v)) if k in ("NEW", "MERGE ERRORS")
            else ("" if empty(vs[-1]) else vs[-1].strip()) for k, vs in parts.items()}


def ballot(R, rnd, s, items):
    """({id: (token, severity)}, withdrawn ids) for one seat's ballot; anything ambiguous is an error."""
    t = (R.run / rnd / f"{s}.md").read_text(errors="replace")
    where = f"{rnd}/{s}.md"
    votes, seen = {}, collections.Counter()
    for line in t.splitlines():
        if KEY.match(line):
            break
        m = VOTE.match(line)
        if m:
            i, tok, rest = m.group(1).upper(), m.group(2), m.group(3).lstrip()
            it = items.get(i)
            seen[i] += 1
            bare = re.sub(r"`[^`]*`", "", line)                                   # quoted text does not count
            ntag = len(re.findall(r"\[severity:\s*[A-Za-z]", bare, re.I))
            raw = [m.group(1) for m in [re.search(r"\[severity:\s*([A-Za-z].*)\]\s*$", bare, re.I)] if m]
            tags = {re.match(r"[A-Za-z]+", x).group(0).lower() for x in raw}
            sep_ok = not rest or rest[0] in "-–—:.,;(["
            if re.search(r"(?<!\[)\bseverity\s*:", bare, re.I):
                R.notes.append(f"{where}: {i} mentions a severity outside '[severity: ...]', which is not counted: {line.strip()[:60]!r}")
            if re.match(r"(-+>|=+>|→|\|)", rest) or (rest[:1] in ",;" and re.search(r"\b(agree|disagree|unsure|keep|withdraw)\b", rest, re.I)):
                R.err(f"{where}: unclear vote on {i}: {line.strip()[:70]!r}; ask the seat to restate it")
            elif ntag > len(raw) or tags - set(SEV) or any(not SEVTAG.match(x.strip()) for x in raw):
                R.err(f"{where}: unclear severity on {i}; ask the seat for one '[severity: must|should|nice]' at the end of the line")
            elif sep_ok and tok.lower() in ROUND_WORDS[rnd] and (it is None or it["kind"] != "choice"):
                votes[i] = (tok.lower(), next(iter(tags), None))
            elif sep_ok and len(tok) == 1 and rnd != "r3b" and it is not None and it["kind"] == "choice" and tok.lower() in it["options"]:
                votes[i] = (tok.lower(), None)
            else:
                R.err(f"{where}: cannot read the vote on {i}: {line.strip()[:70]!r}; ask the seat to restate it")
            continue
        if IDSTART.match(line):
            R.err(f"{where}: line starts with an id but is not a vote: {line.strip()[:70]!r}; ask the seat")
    for i, k in seen.items():
        if k > 1:
            R.err(f"{where}: {i} is voted {k} times; ask the seat which vote stands")
            votes.pop(i, None)
    keys = collections.Counter(m.group(1).upper() for m in map(KEY.match, t.splitlines()) if m)
    for k, c in keys.items():
        if c > 1 and k not in ("NEW", "MERGE ERRORS"):
            R.err(f"{where}: {c} {k} sections; ask the seat which stands")
    if not seen and not keys:
        R.err(f"{where}: no vote and no WITHDRAWN line, so it is not a ballot (a failure message?); re-run the seat")
    sec = sections(t)
    w = set()
    if sec.get("WITHDRAWN"):
        body = re.sub(r"\([^)]*\)", "", sec["WITHDRAWN"])
        if re.sub(r"[\s,;.*\-]|\b[FPQ]\d+\b", "", body):
            R.err(f"{where}: WITHDRAWN must list ids or say none: {sec['WITHDRAWN'][:70]!r}; ask the seat")
        w = ids_in(body, R, where)
        for i in sorted(w - set(items) - set(R.retired), key=num):
            R.err(f"{where}: WITHDRAWN names {i}, which is not in the ledger; ask the seat")
        for i in sorted(w & {i for i, (tok, _) in votes.items() if i in items and tok in ("agree", "keep") and s in items[i]["raisers"]}, key=num):
            R.err(f"{where}: votes agree on {i} and also withdraws it; ask the seat which stands")
    if sec.get("NEW") and rnd == "r2":
        R.newsec.add(s)
    if sec.get("MERGE ERRORS") and rnd == "r2":
        R.mergesec.add(s)
    if sec.get("NEW") and (s.upper(), "NEW") not in R.handled:
        R.err(f"{where}: NEW section is not empty; add each entry to the ledger as a NEW item, then write 'HANDLED: {s} NEW' in it")
    if sec.get("MERGE ERRORS") and (s.upper(), "MERGE") not in R.handled:
        R.err(f"{where}: MERGE ERRORS section is not empty; fix the ledger, then write 'HANDLED: {s} MERGE' in it")
    return votes, w


def tally(run, quiet=False, upto=None):
    """Apply the skill's tally rules. Returns (Run, items, {id: (state, votes, severity)}); the result is None
    when there are errors. upto="r2" or "r3" stops after that round (prompt uses it to check the next round)."""
    R = Run(run)
    items = ledger(R)
    votes = {i: {s: o for s, o in it["proposers"].items() if s in R.voters} for i, it in items.items()}
    sevs, withdrawn = collections.defaultdict(dict), collections.defaultdict(set)
    agenda, need3b, allow3b, answered3b = None, set(), set(), set()
    if R.lite and any(it["new"] for it in items.values()):
        R.err("ledger has NEW items but round 2 did not run; drop NEW from their headers")
    for rnd in ("r2", "r3", "r3b"):
        if R.lite:
            break
        if rnd == "r3":
            replacing = set().union(*R.retired.values())
            for i, it in sorted(items.items(), key=lambda x: num(x[0])):
                for x in sorted(it["raisers"] - R.newsec - R.mergesec if it["new"] and i not in replacing else ()):
                    R.err(f"ledger: NEW item {i} names {x}, whose round-2 ballot has no NEW or MERGE ERRORS section; fix its raisers "
                          f"(an item that splits a merged one belongs in that header's 'SUPERSEDED by' list)")
            if R.errors:
                break
            after_r2 = _states(R, items, votes, withdrawn, sevs, None, set())
            open_ids = {i for i, r in after_r2.items() if r[0] in OPEN}
            R.open_after_r2 = open_ids
            if upto == "r2":
                break
            if not R.started("r3"):
                if R.started("r3b"):
                    R.err("r3b/ has files but round 3 did not run; remove them")
                break
            if not (R.run / "r3" / "disputed.md").exists():
                R.err("r3/disputed.md missing; write it, with its AGENDA line")
                agenda = set()
            else:
                agenda = agenda_of(R, R.run / "r3" / "disputed.md")
            for i in sorted(agenda, key=num):
                if i not in items:
                    R.err(f"r3/disputed.md: AGENDA names {i}, which is not in the ledger; fix the AGENDA line")
                elif i not in open_ids:
                    R.err(f"r3/disputed.md: {i} was already {after_r2[i][0]} after round 2; remove it from the AGENDA line")
            for i in sorted(open_ids - agenda, key=num):
                R.err(f"r3/disputed.md: {i} was open after round 2 but is not on the AGENDA line; add it")
            agenda &= set(items)
        if rnd == "r3b":
            for i in agenda:
                it = items[i]
                for s in it["raisers"] & set(R.expected("r3b")) if it["new"] and it["kind"] == "plain" else ():
                    if any(votes[i].get(x) == "disagree" or x in withdrawn[i] for x in R.voters if x != s):
                        allow3b.add((s, i))
                        if votes[i].get(s) != "disagree" and s not in withdrawn[i]:
                            need3b.add((s, i))
            R.allow3b = allow3b
            if upto == "r3" or not R.started("r3b"):
                break
        owe = R.expected(rnd)
        if rnd != "r3b" and len(owe) < 2:
            R.err(f"{rnd}: only {len(owe)} seat(s) owe a ballot; a round needs two seats, stop and tell the user")
        lists = {}
        if rnd == "r3b":
            lists = {s: agenda_of(R, R.run / "r3b" / f"{s}.items.md") for s in owe if (R.run / "r3b" / f"{s}.items.md").exists()}
            for s, ids in lists.items():
                for i in sorted(ids, key=num):
                    if (s, i) not in allow3b:
                        R.err(f"r3b/{s}.items.md: {i} needs no 3b reply from {s}; 3b is only for a raiser of a NEW item another seat disagreed with in round 3")
            owe = list(lists)
        for s in owe:
            f = R.run / rnd / f"{s}.md"
            state, code = R.exit_code(rnd, s)
            if not f.exists() or not f.read_text(errors="replace").strip():
                R.err(f"{rnd}/{s}.md missing or empty; retry once or report an incomplete council")
                continue
            if state != "ok":
                R.err(R.exit_error(rnd, s, state, code))
                continue
            v, w = ballot(R, rnd, s, items)
            scope = ({i for i, it in items.items() if not it["new"] and it["kind"] != "question"} if rnd == "r2"
                     else agenda if rnd == "r3" else lists[s] & set(items))
            for i in sorted(set(v) - scope, key=num):
                if i not in items and i not in R.retired:
                    R.err(f"{rnd}/{s}.md: votes on {i}, which is not in the ledger (a skipped header?); fix the ledger or ask the seat")
                elif i not in R.retired:
                    R.notes.append(f"{rnd}/{s}.md: vote on {i}, which is not on its {rnd} agenda: ignored")
            for i in sorted(scope - set(v), key=num):
                R.err(f"{rnd}/{s}.md: no vote on {i}; ask the seat")
            for i, (tok, sev) in v.items():
                if i not in scope:
                    continue
                if rnd == "r3b":
                    answered3b.add((s, i))
                if tok == "withdraw":
                    withdrawn[i].add(s)
                elif tok == "keep":
                    withdrawn[i].discard(s)
                    votes[i][s] = "agree"
                else:
                    votes[i][s] = tok
                    if tok in ("agree", "unsure"):
                        withdrawn[i].discard(s)
                    if sev:
                        sevs[i][s] = sev
            for i in sorted(w, key=num):
                if i not in items:
                    continue
                if items[i]["kind"] != "plain":
                    R.notes.append(f"{rnd}/{s}.md: withdraws {i}, a {items[i]['kind']} item: ignored")
                elif rnd == "r2" and items[i]["new"]:
                    R.err(f"{rnd}/{s}.md: withdraws {i}, a NEW item that has had no vote yet; ask the seat, or "
                          f"check that the ledger ids match the ones the seat saw")
                elif rnd != "r2" and i not in scope:
                    R.notes.append(f"{rnd}/{s}.md: withdraws {i}, which is not on its {rnd} agenda: ignored")
                elif s not in items[i]["raisers"]:
                    R.notes.append(f"{rnd}/{s}.md: withdraws {i}, which it did not raise: ignored")
                else:
                    withdrawn[i].add(s)
    res = None if R.errors else _states(R, items, votes, withdrawn, sevs, agenda, need3b - answered3b)
    if not quiet:
        _print(R, items, res)
    return R, items, res


def _states(R, items, votes, withdrawn, sevs, agenda, waiting3b):
    """{id: (state, votes, severity)}; reads its inputs only."""
    res, V = {}, R.voters
    for i, it in items.items():
        if it["kind"] == "question":
            res[i] = ("for the user", {}, None)
            continue
        debated = agenda is not None and i in agenda
        v = dict(votes.get(i, {}))
        if it["kind"] == "choice":
            opts = collections.Counter(v.values())
            top = opts.most_common()
            same = len(v) == len(V) and len(opts) == 1
            if R.lite:
                state = "settled" if same else "lite split: ask the user"
            elif same and not (it["new"] and not debated):
                state = "settled"
            elif not debated:
                state = "to round 3"
            elif top and top[0][1] * 2 > len(V):
                state = "majority"
            else:
                state = "no majority: ask the user"
            res[i] = (state + (f": {top[0][0]}" if state in ("settled", "majority") else ""), v, None)
            continue
        wd = set(withdrawn.get(i, ()))
        for s in it["raisers"] & set(V):
            if v.get(s) == "disagree":
                wd.add(s)
            v.setdefault(s, "agree")
        for s in wd:
            v[s] = "disagree"
        agree = sum(x == "agree" for x in v.values())
        disagree = sum(x == "disagree" for x in v.values())
        silent = [s for s in V if s not in it["raisers"] and s not in v]
        if R.lite:
            state = "pending"
        elif it["new"] and not debated:
            state = "to round 3"
        elif it["raisers"] & set(V) <= wd and agree == 0:
            state = "rejected"
        elif any(x == i for _, x in waiting3b):
            state = "awaiting 3b"
        elif disagree == 0 and agree >= 2 and not (it["new"] and silent):
            state = "accepted"
        else:
            state = "disputed" if agenda is None else "dissent"
            if it["new"] and silent and disagree == 0:
                R.notes.append(f"{i} NEW: no round-3 vote from {', '.join(silent)}; a NEW item needs every other seat's vote, so it is dissent")
        backers = sorted(it["raisers"] & set(V)) if R.lite else [s for s, x in v.items() if x == "agree"]
        sv = [sevs.get(i, {}).get(s) or it["sev"].get(s) for s in backers]
        cnt = collections.Counter(x for x in sv if x)
        top = max(cnt, key=lambda k: (cnt[k], SEV.index(k))) if cnt else max(it["sev"].values(), key=SEV.index, default=None)
        res[i] = (state, v, top)
    return res


def _print(R, items, res):
    print(("readers (lite, no vote): " if R.lite else "voters: ") + ' '.join(R.voters)
          + (f"; dropped: {', '.join(f'{s} from {r}' for s, r in R.dropped.items())}" if R.dropped else ""))
    for n in R.notes:
        print("NOTE:", n)
    if R.errors:
        for e in R.errors:
            print("ERROR:", e)
        print(f"{len(R.errors)} error(s): no result. Fix them on disk, then tally again.")
        return
    groups = collections.defaultdict(list)
    for i in sorted(res, key=num):
        groups[res[i][0].split(":")[0]].append(i)
    for k in ("pending", "accepted", "rejected", "disputed", "dissent", "to round 3", "awaiting 3b", "settled", "majority",
              "lite split", "no majority", "for the user"):
        if groups.get(k):
            print(f"{k} ({len(groups[k])}): {' '.join(groups[k])}")
    if groups.get("awaiting 3b"):
        print("chair: write r3b/<L>.items.md for each raiser of these items and run round 3b")
    if groups.get("majority"):
        print("chair: proceed with each majority choice only if the step is easy to undo; else ask the user")
    for i in sorted(res, key=num):
        st, v, sev = res[i]
        if R.lite and items[i]["kind"] == "plain":
            print(f"  {i} raised by {', '.join(sorted(items[i]['raisers']))}")
            continue
        c = collections.Counter(v.values())
        print(f"  {i}{' NEW' if items[i]['new'] else ''} {st}" + (
            "" if items[i]["kind"] == "question" else ": " + ", ".join(f"{k} {c[k]}" for k in sorted(c)) if items[i]["kind"] == "choice"
            else f": agree {c['agree']}/{len(R.voters)}, disagree {c['disagree']}, unsure {c['unsure']}, severity {sev or '-'}"))


def report(run, plan=False):
    """Write <run>/report.draft.md for a lite plan, a lite review or a finished full review: facts filled in, every
    judgement as a 'CHAIR:' line. Refuses on tally errors, on an unfinished debate and for a full plan council."""
    buf = io.StringIO()
    stdout, sys.stdout = sys.stdout, buf
    try:
        R, items, res = tally(run, quiet=True)
    finally:
        sys.stdout = stdout
    if res is None:
        sys.exit("tally has errors; run `council.py tally` and fix them first:\n" + "\n".join(R.errors))
    if plan and R.kind == "review":
        sys.exit("--plan given, but the round-1 answers are reviews; drop --plan")
    plan, lite = R.kind == "plan", R.lite
    if plan and not lite:
        sys.exit("full plan council: no draft; write the plan report by hand from `council.py tally`")
    unfinished = sorted((i for i, r in res.items() if r[0] in OPEN), key=num)
    if unfinished and not lite:
        sys.exit(f"the debate is not finished ({', '.join(f'{i} {res[i][0]}' for i in unfinished)}): run round 3 or 3b first")
    field = lambda i, *keys: next((b.split(":", 1)[1].strip() for b in items[i]["body"] for k in keys
                                   if b.lower().lstrip("-* ").startswith(k + ":")), "")
    claim = lambda i: field(i, "claim") or items[i]["text"]
    out = ["# Council report (DRAFT: resolve every CHAIR line, then save as report.md)", "",
           f"Mode: {'plan' if plan else 'review'}, {'lite (round 1 only, no votes, no debate)' if lite else 'full'}. "
           f"{'Readers' if lite else 'Voters'}: {', '.join(R.voters)}." + (f" Dropped: {', '.join(f'{s} from {r}' for s, r in R.dropped.items())}." if R.dropped else ""), ""]
    if R.notes:
        out += ["CHAIR: read these notes, then delete them."] + [f"- NOTE: {n}" for n in R.notes] + [""]
    if not plan:
        verdicts = {s: (lambda m: m.group(2).strip(" *") if m and m.group(2) else "")(
            next((m for m in HEADS.finditer((R.run / "r1" / f"{s}.md").read_text(errors="replace")) if m.group(1).lower() == "verdict"), None))
            for s in R.voters}
        wrong = sum(v.lower().startswith("wrong approach") for v in verdicts.values())
        musts = [i for i, r in res.items() if items[i]["kind"] == "plain" and (
            any(items[i]["sev"].get(s) == "must" for s in items[i]["raisers"] & set(R.voters)) if lite
            else r[0] == "accepted" and r[2] == "must")]
        rule = "wrong approach" if wrong * 2 > len(R.voters) else "fix first" if musts else "ship"
        out += [f"Verdict (rule): {rule}. CHAIR: one line why"
                + ("; drop a must only if a chair check contradicts it." if lite else "; check accepted-as-amended items."), "",
                "Round-1 verdicts:"] + [f"- {s}: {v}" for s, v in verdicts.items()] + [""]
        for s in R.voters if lite else []:
            n = len(re.findall(r"(?im)^\W*severity\s*:\s*must\b", (R.run / "r1" / f"{s}.md").read_text(errors="replace")))
            k = sum(items[i]["sev"].get(s) == "must" for i in items if items[i]["kind"] == "plain")
            if n > k:
                out += [f"CHAIR: {s} rated {n} round-1 finding(s) must but raises {k} must item(s) in the ledger; check none was dropped or downgraded.", ""]
    def line(i):
        c = collections.Counter(res[i][1].values())
        if lite:
            sv = items[i]["sev"]
            sev = ", ".join(f"{w} ({', '.join(sorted(s for s in sv if sv[s] == w))})" for w in SEV[::-1] if w in sv.values())
            head = (f" [raised by {', '.join(sorted(items[i]['raisers']))}]" + (" (one seat)" if plan and len(items[i]["raisers"]) == 1 else "")
                    + (f" severity {sev}" if sev and not plan else ""))
        else:
            head = f" ({c['agree']}/{len(R.voters)}" + (f", {c['unsure']} unsure" if c["unsure"] else "") + ")"
        ev, ck, vf = field(i, "evidence"), field(i, "chair check"), field(i, "check", "verify")
        return (f"- {i}{' NEW' if items[i]['new'] else ''}{head}: {claim(i)}" + (f" Evidence: {ev}" if ev else "")
                + (f" Check: {vf}" if vf else "")
                + (f" Chair check: {ck}. CHAIR: verified or contradicted?" if ck else " [no chair check]"))
    if lite:
        out += [f"## {'Plan items' if plan else 'Ledger'} (raised by)", ""] + \
               [line(i) for i in sorted(items, key=num) if items[i]["kind"] == "plain"] + [""]
    else:
        for sev in SEV[::-1] + [None]:
            ids = [i for i in sorted(res, key=num) if res[i][0] == "accepted" and res[i][2] == sev]
            if ids:
                out += [f"## Consensus: {sev or 'no severity, CHAIR: rate each'} ({len(ids)})", ""] + [line(i) for i in ids] + [""]
        out += ["## Accepted as amended (0)", "", "CHAIR: move items here from Dissent if the rule applies.", ""]
        for name, title in (("dissent", "Dissent"), ("rejected", "Rejected")):
            ids = [i for i in sorted(res, key=num) if res[i][0] == name]
            out += [f"## {title} ({len(ids)})", ""]
            for i in ids:
                side = lambda x: ", ".join(sorted(s for s, y in res[i][1].items() if y == x)) or "-"
                out.append(f"- {i}: {claim(i)} For: {side('agree')}; against: {side('disagree')}"
                           + ("; CHAIR: what would settle it." if name == "dissent" else ""))
            out.append("")
    qs = [i for i in sorted(items, key=num) if items[i]["kind"] == "question"]
    choices = [i for i in sorted(items, key=num) if items[i]["kind"] == "choice"]
    if qs or choices:
        out += ["## Questions for you" if plan else "## Choices", ""]
        out += [f"- {i}: {items[i]['text']} (asked by {', '.join(sorted(items[i]['raisers'])) or '-'})" for i in qs]
        for i in choices:
            opts = "; ".join(f"({o}) {d} [{', '.join(sorted(s for s, x in items[i]['proposers'].items() if x == o)) or '-'}]"
                             for o, d in sorted(items[i]["options"].items()))
            out.append(f"- {i} -> {res[i][0]}: {opts}")
        out.append("")
    if R.roles:
        out += panel.summary(R.roles, R.readings)
    out += ["## Seats", "", "| Label | Model | Raised | Accepted | Withdrawn | Changed mind |", "|---|---|---|---|---|---|"]
    for s in R.map:
        if s not in R.voters:
            out.append(f"| {s} | {R.map[s]} | - | - | - | missing (CHAIR: cause) |")
            continue
        mine = [i for i, it in items.items() if s in it["raisers"] or s in it["proposers"]]
        acc = [i for i in mine if res[i][0] == "accepted" or res[i][0] == f"settled: {items[i]['proposers'].get(s)}"]
        wd = [i for i in mine if items[i]["kind"] == "plain" and res[i][1].get(s) == "disagree"]
        fmt = lambda a: f"{len(a) - sum(items[i]['new'] for i in a)}" + (f" + {sum(items[i]['new'] for i in a)} NEW" if any(items[i]['new'] for i in a) else "")
        out.append(f"| {s} | {R.map[s]} | {fmt(mine)} | {'-' if lite else fmt(acc)} | {', '.join(sorted(wd, key=num)) or '0'} | CHAIR |")
    out.append("")
    gone = [s for s in R.map if s not in R.voters] + [s for s in R.dropped if s in R.voters]
    out += ["Missing seats: " + ("none" if not gone else "; ".join(
        f"{s} ({R.map[s]}) " + (f"dropped from {R.dropped[s]}" if s in R.dropped else "no valid round-1 answer")
        + ", CHAIR: cause" for s in gone)), ""]
    snaps = sorted(R.run.glob("r*/*.snapshot"))
    if snaps:
        out += [f"Snapshots: {len(snaps)}, " + ("all identical." if len({p.read_text() for p in snaps}) == 1
                                               else "they differ: CHAIR: say which round wrote and what.")]
    out += ["Raw outputs: " + ", ".join(str(p.relative_to(R.run)) for p in sorted(R.run.glob("r*/[A-Z]*.md"))
                                        if not p.name.endswith((".prompt.md", ".anon.md", ".items.md"))), "",
            "Not checked: CHAIR", f"Run folder: {R.run}", ""]
    dst = R.run / "report.draft.md"
    dst.write_text("\n".join(out))
    print(dst, dst.stat().st_size, "bytes;", sum(l.count("CHAIR") for l in out), "CHAIR lines to resolve")


def fill(task, ids, items):
    """Replace the template's example vote lines ('F7: ...', 'P4: a | b | c ...') with one line per real id, so a
    seat cannot copy the example id."""
    lines = task.splitlines()
    ex = [k for k, l in enumerate(lines) if re.match(r"^[FP]\d+: ", l)]
    if not ex:
        return task
    forms = [lines[k].split(": ", 1)[1] for k in ex]
    plain = next((f for f in forms if not re.match(r"[a-h] \|", f)), forms[0])
    tail = re.sub(r"\s*\[severity:[^\]]*\]$", "", plain.split(" - ", 1)[-1])       # reason part, no severity tag
    new = [f"{i}: " + (" | ".join(sorted(items[i]["options"])) + " - " + tail
                       if items.get(i, {}).get("kind") == "choice" else plain) for i in sorted(ids, key=num)]
    return "\n".join(lines[:ex[0]] + new + lines[ex[-1] + 1:])


def prompt(run, rnd, me, plan=False):
    run = pathlib.Path(run)
    need = {"r1": [], "r2": [f"r1/{me}.md", "ledger.md"], "r3": ["ledger.md", f"r2/{me}.md", "r3/disputed.md"],
            "r3b": [f"r3b/{me}.items.md"]}[rnd] + ["brief.md", "seats.txt"]
    missing = [f for f in need if not (run / f).exists()]
    if missing:
        sys.exit(f"missing in {run}: {', '.join(missing)}")
    gone = {l.split()[0] for l in ((run / "dropped.txt").read_text().splitlines() if (run / "dropped.txt").exists() else [])
            if len(l.split()) > 1 and l.split()[1] == "r1"}
    labels = [l.split()[0] for l in (run / "seats.txt").read_text().splitlines() if l.strip() and l.split()[0] not in gone]
    if me not in labels:
        sys.exit(f"seat {me} is not in seats.txt or is dropped from r1; seats: {' '.join(labels)}")
    for f in (["r3/disputed.md"] if rnd == "r3" else [f"r3b/{me}.items.md"] if rnd == "r3b" else []):
        if not AGENDA_LINE.search((run / f).read_text()):
            sys.exit(f"{f} needs an 'AGENDA: F3, F8' line")
    if rnd != "r1":
        R = Run(run)
        if R.errors:
            sys.exit("fix these first (run `council.py tally` after round 2):\n" + "\n".join(R.errors))
        if plan and R.kind == "review":
            sys.exit("--plan given, but the round-1 answers are reviews; drop --plan")
        plan, labels = R.kind == "plan", R.expected(rnd)
        if me not in labels:
            sys.exit(f"seat {me} gives no {rnd} ballot (no valid round-1 answer, or dropped); voters this round: {' '.join(labels)}")
        if rnd != "r3b" and len(labels) < 2:
            sys.exit(f"only {len(labels)} seat(s) vote in {rnd}; a round needs two seats, stop and tell the user")
        if rnd in ("r3", "r3b"):
            buf, sys.stdout = sys.stdout, io.StringIO()
            try:
                T, titems, _ = tally(run, quiet=True, upto="r2" if rnd == "r3" else "r3")
            finally:
                sys.stdout = buf
            if T.errors:
                sys.exit(f"the tally before {rnd} has errors; fix them first:\n" + "\n".join(T.errors))
            want = agenda_of(T, run / "r3" / "disputed.md") if rnd == "r3" else agenda_of(T, run / "r3b" / f"{me}.items.md")
            ok = T.open_after_r2 if rnd == "r3" else {i for s, i in T.allow3b if s == me}
            if want != ok if rnd == "r3" else not want <= ok:
                sys.exit(f"AGENDA {', '.join(sorted(want, key=num))} does not match the items open for {me} in {rnd}: "
                         f"{', '.join(sorted(ok, key=num)) or 'none'}; fix the AGENDA line")
    head = block("You are seat <LABEL>").replace("<LABEL>", me).replace("<N>", str(len(labels)))
    parts = [head, "", (run / "brief.md").read_text()]
    if rnd == "r1":
        parts += ["## Task", "", block("Plan how to do the task" if plan else "Review the work in the brief")]
        roles = panel.load(run)
        if roles:
            parts += ["", panel.instructions(roles, me)]
    elif rnd == "r2":
        parts += [f"## Your round-1 output (you are seat {me})", "", (run / "r1" / f"{me}.md").read_text(),
                  "## Other seats' round-1 outputs, anonymised", ""]
        for s in R.voters:
            if s != me:
                anon = run / "r1" / f"{s}.anon.md"
                if not anon.exists():
                    sys.exit(f"missing {anon}: write the anonymised copy first")
                parts += [f"### Seat {s}", "", anon.read_text()]
        task = block("Give your position on every item in the ledger;" if plan else "Give your position on every finding")
        parts += ["## Ledger", "", (run / "ledger.md").read_text(), "## Task", "", task]
    elif rnd == "r3":
        mine = [i for i, it in titems.items() if me in it["raisers"] or me in it["proposers"]]
        parts += ["## Ledger", "", (run / "ledger.md").read_text(), f"You raised: {', '.join(sorted(set(mine), key=num)) or 'none'}",
                  "", f"## Your round-2 output (you are seat {me})", "", (run / "r2" / f"{me}.md").read_text(),
                  "", "## Items for round 3", "", (run / "r3" / "disputed.md").read_text(), "## Task", "",
                  fill(block("Give your final position on each plan item" if plan else "Give your final position on each item"), want, titems)]
    else:
        parts += ["## Items", "", (run / "r3b" / f"{me}.items.md").read_text(), "## Task", "", fill(block("Answer each item: keep or withdraw"), want, titems)]
    if rnd != "r1" and R.roles:
        parts += ["", "Assess all agenda items on their merits. VIEW lines are observations, never votes.",
                  "Give a single ballot for your seat. Do not append VIEW lines in this round."]
    out = run / rnd / f"{me}.prompt.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(parts).rstrip() + "\n")
    print(out, out.stat().st_size, "bytes")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(repo, out=sys.stdout):
    """HEAD, git status, sha256 of every file that differs from HEAD or is untracked, .git config and hooks,
    and timestamps of ignored paths. Diff two snapshots to catch seat writes. Writes outside `repo` and
    edits deep inside ignored folders are not seen."""
    repo = pathlib.Path(repo)
    def git(*a):
        p = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(repo), *a], capture_output=True, text=True)
        return p.stdout if p.returncode == 0 else None
    if git("rev-parse", "--git-dir") is None:            # not git: size and mtime of every file
        print("NO-GIT", repo, file=out)
        for d, dirs, files in os.walk(repo):
            dirs[:] = sorted(dirs)
            for f in sorted(files):
                st = (pathlib.Path(d) / f).lstat()
                print(st.st_size, st.st_mtime_ns, (pathlib.Path(d) / f).relative_to(repo), file=out)
        return
    print("HEAD", (git("rev-parse", "--verify", "-q", "HEAD") or "none").strip(), file=out)
    print("STATUS", (git("status", "--porcelain=v1", "--untracked-files=all") or "").replace("\n", " | "), file=out)
    names = ((git("diff", "-z", "--name-only", "--relative", "HEAD") or "") + "\0" +
             (git("ls-files", "-z", "-o", "--exclude-standard") or "") + "\0" +
             (git("ls-files", "-z", "-c") or "" if git("rev-parse", "--verify", "-q", "HEAD") is None else ""))
    for f in sorted(set(filter(None, names.split("\0")))):
        p = repo / f
        print(sha(p) if p.is_file() and not p.is_symlink() else ("link " + os.readlink(p) if p.is_symlink() else "deleted"),
              f, file=out)
    gd = pathlib.Path((git("rev-parse", "--absolute-git-dir") or "").strip())
    if (gd / "config").is_file():
        print("GITCONFIG", sha(gd / "config"), file=out)
    if (gd / "hooks").is_dir():
        for h in sorted((gd / "hooks").iterdir()):
            print("HOOK", h.name, h.lstat().st_size, h.lstat().st_mtime_ns, file=out)
    for f in sorted(filter(None, (git("ls-files", "-z", "-oi", "--exclude-standard", "--directory") or "").split("\0"))):
        st = (repo / f).lstat()
        print("ignored", st.st_size if not f.endswith("/") else "-", st.st_mtime_ns, f, file=out)


def selftest():
    def run(ledger_text, files, labels="A B C", r1=True, kind=None, agents=True):
        d = pathlib.Path(tempfile.mkdtemp(dir=root))
        (d / "seats.txt").write_text("".join(f"{s} m{s}{' agent' if agents else ''}\n" for s in labels.split()))
        # test shorthand: a bare F header gets 'severity: should'
        (d / "ledger.md").write_text(re.sub(r"(?m)^(F\d+ \[[^\]]*\])[ \t]*$", r"\1 severity: should", ledger_text))
        kind = kind or ("plan" if re.search(r"(?m)^[PQ]\d+", ledger_text) and not re.search(r"(?m)^F\d+", ledger_text) else "review")
        if r1:
            for s in labels.split():
                (d / "r1").mkdir(exist_ok=True)
                (d / "r1" / f"{s}.md").write_text("VERDICT: fix first\nFINDINGS:\n### x\n" if kind == "review" else "APPROACH: x\nSTEPS:\n1. y\n")
        for path, text in files.items():
            (d / path).parent.mkdir(parents=True, exist_ok=True)
            (d / path).write_text(text)
        out = io.StringIO()
        stdout, sys.stdout = sys.stdout, out
        try:
            R, items, res = tally(d)
        finally:
            sys.stdout = stdout
        return res, R, d

    def err(R, s):
        return any(s in e for e in R.errors)

    def all_r2(text, labels="ABC"):
        return {f"r2/{s}.md": text for s in labels}

    def draft(d, plan=False):
        stdout, sys.stdout = sys.stdout, io.StringIO()
        try:
            report(d, plan)
        except SystemExit as e:
            return "REFUSED " + str(e)
        finally:
            sys.stdout = stdout
        return (d / "report.draft.md").read_text()

    global root
    with tempfile.TemporaryDirectory() as root:
        # full flow, tolerant cosmetics
        led = ("F1 [raised by A] severity: must\nF2 [raised by A, B] severity: should\nF3 [raised by C]\n"
               "F4 [raised by B, NEW] severity: should\nP5 choice: (a) x [A] (b) y [B] (c) z [C]\nHANDLED: B NEW\n")
        res, R, _ = run(led, {"r2/A.md": "F1: agree\nF2: agree\nF3: disagree\nP5: a\nWITHDRAWN: none\n",
                              "r2/B.md": "- F1: agree\nF2: **agree**\nF3: disagree\nP5: (b)\nNEW:\n### timeout\n",
                              "r2/C.md": "F1 (final): unsure\n**F2:** agree\nF3: disagree\nP5: C - mine\n",
                              "r3/disputed.md": "AGENDA: F4, P5\n", "r3/A.md": "F4: agree\nP5: a\n",
                              "r3/B.md": "F4: agree\nP5: a - fine\n", "r3/C.md": "F4: agree\nP5: c\n"})
        assert res and res["F1"][0] == "accepted" and res["F1"][2] == "must", (R.errors, res)
        assert res["F2"][0] == "accepted" and res["F3"][0] == "rejected" and res["F4"][0] == "accepted", res
        assert res["P5"][0] == "majority: a", res["P5"]
        # 3b: withdraw, keep (F18), awaiting (F1), only after another seat disagreed (F17, v6 F14)
        base = {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n### x\n", "r3/disputed.md": "AGENDA: F1\n",
                "r3/A.md": "F1: agree\n", "r3/B.md": "F1: disagree\n", "r3/C.md": "F1: disagree\n"}
        led3 = "F0 [raised by B]\nF1 [raised by A, NEW]\nHANDLED: A NEW\n"
        res, R, _ = run(led3, {**base, "r3b/A.items.md": "AGENDA: F1\nreasons against: x\n", "r3b/A.md": "F1: withdraw - fair\n"})
        assert res and res["F1"][0] == "rejected", (R.errors, res)
        res, R, d = run(led3, base)
        assert res and res["F1"][0] == "awaiting 3b" and "not finished" in draft(d), (R.errors, res)
        res, R, _ = run(led3, {**base, "r3/A.md": "F1: disagree\n", "r3/C.md": "F1: agree\n",
                               "r3b/A.items.md": "AGENDA: F1\n", "r3b/A.md": "F1: keep - still right\n"})
        assert res and res["F1"][0] == "dissent" and res["F1"][1]["A"] == "agree", (R.errors, res)
        res, R, _ = run(led3, {**base, "r3/B.md": "F1: agree\n", "r3/C.md": "F1: agree\n",
                               "r3b/B.items.md": "AGENDA: F1\n", "r3b/B.md": "F1: withdraw\n"})
        assert res is None and err(R, "needs no 3b reply from B"), R.errors
        res, R, _ = run(led3, {**base, "r3/B.md": "F1: agree\n", "r3/C.md": "F1: agree\n",
                               "r3b/A.items.md": "AGENDA: F1\n", "r3b/A.md": "F1: withdraw\n"})
        assert res is None and err(R, "needs no 3b reply from A"), R.errors
        res, R, _ = run("F0 [raised by C]\nF1 [raised by A, B, NEW]\nHANDLED: A NEW, B NEW\n",
                        {**base, "r2/B.md": "F0: agree\nNEW:\n### x\n", "r3/B.md": "F1: disagree\n", "r3/C.md": "F1: agree\n"})
        assert res and res["F1"][0] == "awaiting 3b", (R.errors, res)
        res, R, _ = run(led3, {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n### x\n",
                               "r3b/A.items.md": "AGENDA: F1\n", "r3b/A.md": "F1: keep\n"})
        assert res is None and err(R, "round 3 did not run"), R.errors
        # WITHDRAWN forms (F5, F9)
        for w, want in (("WITHDRAWN: none (F1 stands)", "accepted"), ("**WITHDRAWN:** F1", "disputed"),
                        ("WITHDRAWN:\n- F1", "disputed"), ("WITHDRAWN:\n\n- F1", "disputed"),
                        ("WITHDRAWN: nothing, F1 stands", "ERROR"), ("WITHDRAWN: I do not withdraw F1", "ERROR"),
                        ("WITHDRAWN: F1\nWITHDRAWN: none", "ERROR 2 WITHDRAWN sections"), ("WITHDRAWN: F1, F7", "ERROR not in the ledger")):
            res, R, _ = run("F1 [raised by A]\n", {**all_r2("F1: agree\n"), "r2/A.md": f"F1: unsure\n{w}\n"})
            assert (res is None and err(R, want[6:] or "WITHDRAWN must list")) if want.startswith("ERROR") else res["F1"][0] == want, (w, R.errors, res)
        assert ids_in("\n- F1\n- F3") == {"F1", "F3"} == ids_in("\n- F3\n- F1") and ids_in("F2-F4, P7") == {"F2", "F3", "F4", "P7"}
        res, R, _ = run("F1 [raised by A]\nF2 [raised by B]\nF3 [raised by A]\n",
                        {**all_r2("F1: agree\nF2: agree\nF3: agree\n"), "r2/A.md": "F1: unsure\nF2: agree\nF3: unsure\nWITHDRAWN:\n- F1\n- F3\n"})
        assert res["F1"][0] == "disputed" and res["F2"][0] == "accepted" and res["F3"][0] == "disputed", res
        res, R, _ = run("F1 [raised by B]\nF3 [raised by A]\n",
                        {**all_r2("F1: agree\nF3: agree\n"), "r2/A.md": "F1: agree\nF3: unsure\nWITHDRAWN: F3 (duplicate of F1)\n"})
        assert res["F1"][0] == "accepted" and res["F3"][0] == "disputed", res
        res, R, _ = run("F1 [raised by B]\n", {**all_r2("F1: agree\n"), "r2/A.md": "F1: agree\nWITHDRAWN: F1\n"})
        assert res["F1"][0] == "accepted" and any("did not raise" in n for n in R.notes), res
        res, R, _ = run("F1 [raised by B]\nP2 choice: (a) x [A] (b) y [B]\n",
                        {**all_r2("F1: agree\nP2: a\n"), "r2/A.md": "F1: agree\nP2: a\nWITHDRAWN: P2\n"})
        assert res and any("a choice item: ignored" in n for n in R.notes), (R.errors, R.notes)
        # sections and handled (F8)
        merge = {"r2/A.md": "F1: agree\nNew evidence below supports this.\nF2: disagree - no\n", "r2/B.md": "F1: agree\nF2: agree\n",
                 "r2/C.md": "F1: agree - valid\nF2: agree\n\nMERGE ERRORS:\n\n- F1: disagree with the merge\n"}
        res, R, _ = run("F1 [raised by A]\nF2 [raised by B]\n", merge)
        assert res is None and err(R, "MERGE ERRORS section is not empty"), R.errors
        res, R, _ = run("F1 [raised by A]\nF2 [raised by B]\nHANDLED: C MERGE\n", merge)
        assert res and res["F2"][0] == "disputed" and res["F1"][1]["C"] == "agree", (R.errors, res)
        two = "F0: agree\nNEW:\n### one\n- claim: a\n### two\n- claim: b\n"
        res, R, _ = run("F0 [raised by A]\nF1 [raised by A, NEW]\n", {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n- step a\n"})
        assert res is None and err(R, "then write 'HANDLED: A NEW'"), R.errors
        res, R, _ = run("F0 [raised by A]\nF1 [raised by A, NEW]\nHANDLED: A NEW\n", {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n- x\nNEW: none\n"})
        assert res and res["F1"][0] == "to round 3" and sections("NEW:\n- x\nNEW: none")["NEW"] == "- x", (R.errors, res)
        assert sections("NEW: a - check: x\nNEW: b - check: y\nMERGE ERRORS: none\nMERGE ERRORS: P7 - z")["NEW"].count("check") == 2
        assert sections("NEW: a\nMERGE ERRORS: none\nMERGE ERRORS: P7 - z")["MERGE ERRORS"] == "P7 - z"
        res, R, _ = run("F0 [raised by A]\nF1 [raised by A, NEW]\nHANDLED: A NEW\n", {**all_r2("F0: agree\n"), "r2/A.md": two})
        assert res and res["F1"][0] == "to round 3", R.errors
        # strict ledger (F3, F4, F20, F26)
        res, R, _ = run("F1 [raised by b, Codex check]\n", all_r2("F1: agree\n"))
        assert err(R, "'Codex check' is not a seat label"), R.errors
        res, R, d = run("F1 [raised by A]\nF2 [raised by b] severity: Must\nF4 [raised by C, SUPERSEDED by F2]\n",
                        all_r2("F1: agree\nF2: agree\nF4: agree\n"))
        assert res and res["F2"][2] == "must" and "F4" not in res and not R.notes, (R.errors, R.notes, res)
        for led, msg in (("F1 [raised by A]\nF1 overlaps F2 [see C]\n", "not a header"), ("F2: [raised by B] severity: must\n", "not a header"),
                         ("- F3 [raised by C] severity: must\n", "not a header"), ("F1 [raised by A] severity: msut\n", "is not 'must"),
                         ("F1 [raised by A] severity: critical\n", "is not 'must"), ("F1 [raised by A, B] severity: must (B: crash), should (A)\n", "is not"),
                         ("F1 [raised by B, C] severity: must (B), should\n", "is not"), ("F1 [raised by A] severity: must (B)\n", "name each raiser"),
                         ("F1 [raised by A] text\nseverity: must\n", "no severity"),
                         ("F1 [raised by A, SUPERSEDED by F9] severity: must\n", "SUPERSEDED by F9"),
                         ("P1 choice: (a) fast [A] (b) like (a) but faster [B]\n", "option (a) twice"),
                         ("P1 choice: (a) SQLite [A] (b) PostgreSQL [A, B]\n", "under two options")):
            res, R, _ = run(led, all_r2("F1: agree\n"))
            assert res is None and err(R, msg), (led, R.errors)
        res, R, d = run("F1 [raised by C] severity: must\n", {"r1/C.md": "", "dropped.txt": "C r2 no answer\n"})
        assert res is None and err(R, "F1 names C, which has no valid round-1 answer"), R.errors
        # strict ballots (F9, F24)
        for bad, msg in (("F1: A real bug, agree", "cannot read the vote"), ("F1: agree -> disagree", "unclear vote"),
                         ("F1: agree --> disagree", "unclear vote"), ("F1: agree | disagree | unsure", "unclear vote"),
                         ("F1: agree\nF1: disagree", "voted 2 times"), ("F1 agree", "not a vote"),
                         ("F1: agree [severity: nice] [severity: must]", "unclear severity"), ("F1: agree [severity: critical]", "unclear severity"),
                         ("F1: agree [severity: should -> must]", "unclear severity"), ("F1: agree [severity: must/should]", "unclear severity"),
                         ("F1: agree - the literal [severity: must] is the input; I keep should", "unclear severity"),
                         ("F1: agree; final vote: disagree", "unclear vote"), ("F1: agree, disagree in part", "unclear vote")):
            res, R, _ = run("F1 [raised by A]\n", {**all_r2("F1: agree\n"), "r2/B.md": bad + "\n"})
            assert res is None and err(R, msg), (bad, R.errors)
        res, R, _ = run("P1 choice: (a) x [A] (b) y [B]\n", {**all_r2("P1: a\n"), "r2/A.md": "P1: a hybrid\n"})
        assert res is None and err(R, "cannot read"), R.errors
        res, R, _ = run("P1 choice: (a) x\n(b) y\n", all_r2("P1: h\n"))
        assert res is None and err(R, "cannot read the vote on P1"), R.errors
        res, R, _ = run("F1 [raised by S1]\n", {"r2/S1.md": "F1: agree\n", "r2/S2.md": "F1: agree\n"}, "S1 S2")
        assert res["F1"][0] == "accepted", res
        # severity (F19, F23)
        res, R, _ = run("F1 [raised by A] severity: should\n",
                        {"r2/A.md": "F1: agree\n", "r2/B.md": "F1: agree [severity: must]\n", "r2/C.md": "F1: unsure\n"})
        assert res["F1"][2] == "must", res
        res, R, _ = run("F1 [raised by A, B, C] severity: must (A), should (B, C)\n",
                        {"r2/A.md": "F1: unsure\n", "r2/B.md": "F1: agree [severity: should]\n", "r2/C.md": "F1: agree\n"})
        assert res["F1"][2] == "should", res
        res, R, _ = run("F1 [raised by A, B] severity: must (A), should (B)\n",
                        {"r2/A.md": "F1: unsure\n", "r2/B.md": "F1: agree\n", "r2/C.md": "F1: agree\n"})
        assert res["F1"][2] == "should", res
        sv = {"r2/A.md": "F1: agree\nF2: agree\n", "r2/B.md": "F1: agree\nF2: agree\n", "r2/C.md": "F1: unsure\nF2: disagree\n"}
        res, R, _ = run("F1 [raised by A] severity: must\nF2 [raised by B] severity: should\n", sv)
        before = res["F1"][2]
        res, R, _ = run("F1 [raised by A] severity: must\nF2 [raised by B] severity: should\n",
                        {**sv, "dropped.txt": "A r3 quota\n", "r3/disputed.md": "AGENDA: F2\n", "r3/B.md": "F2: agree\n", "r3/C.md": "F2: agree\n"})
        assert before == "must" and res and res["F1"] == ("accepted", {"A": "agree", "B": "agree", "C": "unsure"}, "must"), (R.errors, res)
        # voters and quorum (F11, F12, F14, F25)
        res, R, _ = run("F1 [raised by A]\n", {"r1/B.md": "", "r1/C.md": "Error: response missing required marker VERDICT:\n"})
        assert res is None and err(R, "fewer than two seats"), R.errors
        res, R, _ = run("F1 [raised by A]\n", {"r1/C.md": "**Verdict**: ship\n## Findings\n", **all_r2("F1: agree\n")})
        assert res and R.voters == ["A", "B", "C"], R.errors
        for bad in ("I could not finish.\nApproach: I tried to read the repo.\n", "VERDICT:\nFINDINGS:\n",
                    "VERDICT: <one line: ship | fix first | wrong approach>\nFINDINGS:\n", "VERDICT: unable to finish due to timeout\nFINDINGS:\n"):
            res, R, _ = run("F1 [raised by A]\n", {"r1/C.md": bad, **all_r2("F1: agree\n")})
            assert res is None and err(R, "r1/C: no valid answer"), (bad, R.errors)
        res, R, _ = run("F1 [raised by A]\n", {"r1/C.md": "APPROACH: do it\nSTEPS:\n1. x\n", **all_r2("F1: agree\n")})
        assert res is None and err(R, "mix review and plan"), R.errors
        for log, msg in (("boom\n", "does not end in"), ("x\nexit=0\nretry failed: quota\n", "does not end in"), ("x\nexit=3\n", "exited with 3")):
            res, R, _ = run("F1 [raised by A]\n", {"r1/C.err": log, **all_r2("F1: agree\n")})
            assert res is None and err(R, msg), (log, R.errors)
        res, R, _ = run("F1 [raised by A]\n", {"r1/C.err": "boom\nexit=3\n", "dropped.txt": "C r2 quota\n", **all_r2("F1: agree\n", "AB")})
        assert res and res["F1"][0] == "accepted" and R.voters == ["A", "B"], (R.errors, res)
        res, R, _ = run("F1 [raised by A]\n", all_r2("F1: agree\n"), agents=False)
        assert res is None and err(R, "no A.err or A.log"), R.errors
        res, R, _ = run("F1 [raised by A]\n", {**{f"r{k}/{s}.log": "ok\nexit=0\n\n" for k in (1, 2) for s in "ABC"}, **all_r2("F1: agree\n")}, agents=False)
        assert res and res["F1"][0] == "accepted", R.errors
        res, R, _ = run("F1 [raised by A, B] severity: must\n", {"r2/A.md": "", "dropped.txt": "A r2 q\nB r2 q\nC r2 q\n"})
        assert res is None and err(R, "only 0 seat(s) owe a ballot"), R.errors
        res, R, _ = run("F1 [raised by A]\n", {**all_r2("F1: agree\n", "AB"), "dropped.txt": "C r2 quota\nC r3 timeout\n"})
        assert res is None and err(R, "two lines for C"), R.errors
        # lite (F2, F6, F10, F21)
        res, R, _ = run("P1 [A, B] step\nP2 [C] step\nP3 choice: (a) x [A] (b) y [B, C]\nQ1 [A] which period?\n", {})
        assert res["P1"][0] == "pending" and res["P3"][0] == "lite split: ask the user" and res["Q1"][0] == "for the user", res
        res, R, _ = run("F1 [raised by A] severity: must\n", {"r2/A.prompt.md": "p", "r2/B.log": "x\nexit=1\n"})
        assert res is None and err(R, "r2/A.md missing") and not R.lite, R.errors
        res, R, d = run("F1 [raised by A, B, C] severity: must (A), should (B, C)\n", {})
        assert "Verdict (rule): fix first" in draft(d), draft(d)
        res, R, d = run("", {})
        dr = draft(d)
        assert "Mode: review, lite" in dr and "Verdict (rule): ship" in dr, dr
        res, R, d = run("P1 [A, B] rebuild the index\ncheck: reconcile 500 rows\n", {})
        assert "Check: reconcile 500 rows" in draft(d), draft(d)
        # rounds that did not happen or failed
        res, R, _ = run("F1 [raised by A, B] severity: must\n", all_r2(""))
        assert res is None and err(R, "missing or empty"), R.errors
        res, R, _ = run("F1 [raised by A] severity: must\n", {**all_r2("F1: agree\n"), "r2/B.err": "x\nexit=124\n"})
        assert res is None and err(R, "exited with 124"), R.errors
        res, R, _ = run("F1 [raised by A] severity: must\n", {**all_r2("F1: agree\n"), "r2/B.err": "diagnosticexit=124"})
        assert res is None and err(R, "does not end in"), R.errors
        res, R, _ = run("F1 [raised by A]\n", {"r2/A.md": "F99: agree\n", "r2/B.md": "F99: agree\n", "r2/C.md": "F1: agree\n"})
        assert res is None and err(R, "r2/A.md: no vote on F1"), R.errors
        res, R, _ = run("F1 [raised by A]\n", {"r2/A.md": "F1: agree\n"})
        assert res is None and err(R, "r2/B.md missing"), R.errors
        # NEW items and agendas (F15, F22, F27)
        res, R, _ = run("F1 [raised by A, B, C, NEW]\nF0 [raised by A]\nHANDLED: A NEW, B NEW, C NEW\n", all_r2("F0: agree\nNEW:\n### y\n"))
        assert res["F1"][0] == "to round 3", res
        res, R, _ = run("F0 [raised by A]\nF2 [raised by A, B, C, NEW]\nHANDLED: A NEW, B NEW, C NEW\n",
                        {**all_r2("F0: agree\nNEW:\n### y\n"), "r3/disputed.md": "AGENDA: F2\n", **{f"r3/{s}.md": "F0: agree\n" for s in "ABC"}})
        assert res is None and err(R, "no vote on F2"), R.errors
        res, R, _ = run("F0 [raised by A]\nF2 [raised by A, NEW]\nHANDLED: A NEW\n",
                        {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n### y\n", "dropped.txt": "C r3 quota\n",
                         "r3/disputed.md": "AGENDA: F2\n", "r3/A.md": "F2: agree\n", "r3/B.md": "F2: agree\n"})
        assert res and res["F2"][0] == "dissent" and any("no round-3 vote from C" in n for n in R.notes), (R.errors, res)
        res, R, _ = run("F0 [raised by A]\nF2 [raised by A, C, NEW]\nHANDLED: A NEW\n",
                        {**all_r2("F0: agree\nNEW: none\n"), "r2/A.md": "F0: agree\nNEW:\n### y\n", "dropped.txt": "C r3 quota\n",
                         "r3/disputed.md": "AGENDA: F2\n", "r3/A.md": "F2: agree\n", "r3/B.md": "F2: agree\n"})
        assert res is None and err(R, "F2 names C, whose round-2 ballot has no NEW"), R.errors
        res, R, _ = run("F0 [raised by A]\nF2 [raised by C, NEW]\n", {**all_r2("F0: agree\n", "AB"), "dropped.txt": "C r2 quota\n"})
        assert res is None and err(R, "F2 names C, whose round-2 ballot has no NEW"), R.errors
        split = {**all_r2("F0: agree\nNEW: none\n"), "r2/C.md": "F0: agree\nMERGE ERRORS: F1 merges two bugs\nNEW: none\n"}
        res, R, _ = run("F0 [raised by C]\nF1 [raised by A, B, SUPERSEDED by F2, F3]\nF2 [raised by A, NEW] severity: must\n"
                        "F3 [raised by B, NEW] severity: must\nHANDLED: C MERGE\n", split)
        assert res and res["F2"][0] == "to round 3" and "F1" not in res, (R.errors, res)
        # A vote on a subsequently split item must not break an unrelated withdrawal.
        res, R, _ = run("F0 [raised by A]\nF1 [raised by A, B, SUPERSEDED by F2, F3]\n"
                        "F2 [raised by A, NEW] severity: must\nF3 [raised by B, NEW] severity: must\nHANDLED: C MERGE\n",
                        {**split, "r2/A.md": "F0: disagree\nF1: agree\nWITHDRAWN: F0\n"})
        assert res and "F1" not in res and res["F2"][0] == "to round 3", (R.errors, res)
        res, R, _ = run("F0 [raised by A]\nF5 [raised by C, NEW] severity: must\nHANDLED: C MERGE\n", split)
        assert res and res["F5"][0] == "to round 3", (R.errors, res)
        res, R, _ = run("F0 [raised by A]\nF2 [raised by A, NEW]\nHANDLED: A NEW\n",
                        {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n### y\nWITHDRAWN: F2\n"})
        assert res is None and err(R, "a NEW item that has had no vote yet"), R.errors
        res, R, _ = run("F0 [raised by A]\nP1 [raised by A, NEW] choice: (a) x [A, C] (b) y [B]\nHANDLED: A NEW\n",
                        {**all_r2("F0: agree\n"), "r2/A.md": "F0: agree\nNEW:\n### z\n", "r3/disputed.md": "AGENDA: P1\n",
                         "r3/B.md": "P1: a\n", "r3/A.md": "P1: a\n", "r3/C.md": "P1: a\n"})
        assert res and res["P1"][0] == "settled: a", (R.errors, res)
        hdr = "F1 [raised by A] severity: must\nF2 [raised by B] severity: should\n"
        yes = {**all_r2("F1: agree\nF2: agree\n"), "r2/A.md": "F1: agree\nF2: disagree\n"}
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F2\n",
                              "r3/A.md": "F2: agree\nWITHDRAWN: F1\n", "r3/B.md": "F2: agree\n", "r3/C.md": "F2: agree\n"})
        assert res["F1"][0] == "accepted" and res["F2"][0] == "accepted", res
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F2\nF2\ncase against:\nF1 already covers this.\n",
                              "r3/A.md": "F2: agree\nF1: disagree\n", "r3/B.md": "F2: agree\n", "r3/C.md": "F2: agree\n"})
        assert res["F1"][0] == "accepted", res
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "F2\n", **{f"r3/{s}.md": "F2: agree\n" for s in "ABC"}})
        assert res is None and err(R, "needs an 'AGENDA"), R.errors
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F1\n", **{f"r3/{s}.md": "F1: agree\n" for s in "ABC"}})
        assert res is None and err(R, "F2 was open after round 2") and err(R, "F1 was already accepted"), R.errors
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F1, F2\n", **{f"r3/{s}.md": "F1: disagree\nF2: agree\n" for s in "ABC"}})
        assert res is None and err(R, "F1 was already accepted after round 2"), R.errors
        res, R, _ = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F2\n",
                              "r3/A.md": "F2: unsure\n", "r3/B.md": "F2: agree\n", "r3/C.md": "F2: agree\n"})
        assert res is None and err(R, "cannot read the vote on F2"), R.errors      # no unsure in round 3
        res, R, _ = run("P1 choice: (a) x [A, B] (b) y [C]\nP2 [A]\n",
                        {"r2/A.md": "P1: a\nP2: agree\n", "r2/B.md": "P1: a\nP2: agree\n", "r2/C.md": "P1: b\nP2: disagree\n",
                         "r3/disputed.md": "AGENDA: P1, P2\n", **{f"r3/{s}.md": f"P2: {v}\n" for s, v in zip("ABC", ["agree", "agree", "disagree"])}})
        assert res is None and err(R, "no vote on P1"), R.errors
        res, R, d = run("P1 choice: (a) local (offline) [A] (b) sync [B]\nP4 choice: (a) stdout [A]; (b) file [B, C].\n"
                        "P5 choice: (a) x [A] or (b) y [B, C]\n", {})
        it = ledger(Run(d))
        assert it["P1"]["proposers"] == {"A": "a", "B": "b"} and it["P4"]["proposers"] == {"A": "a", "B": "b", "C": "b"}, it
        assert it["P5"]["proposers"] == {"A": "a", "B": "b", "C": "b"} and it["P1"]["options"]["a"] == "local (offline)", it
        assert sections("NEW: No timeout on a stalled seat.")["NEW"] and sections("NEW: None of the tests cover X.")["NEW"]
        assert sections("NEW: none (nothing new)")["NEW"] == "" and sections("WITHDRAWN: -")["WITHDRAWN"] == ""
        assert fill("x\nP3: agree | disagree - r\nP4: a | b | c - r\nW", {"P1", "F2"},
                    {"P1": {"kind": "choice", "options": {"a": 1, "b": 2}}, "F2": {"kind": "plain"}}) == "x\nF2: agree | disagree - r\nP1: a | b - r\nW"
        f3 = fill(block("Give your final position on each item"), {"F4", "P5"},
                  {"P5": {"kind": "choice", "options": {"a": 1, "b": 2, "c": 3}}, "F4": {"kind": "plain"}})
        assert "\nP5: a | b | c - <reason> | would change my mind: <evidence>\n" in f3 and "cgree" not in f3, f3
        # v6 review findings (numbers from its ledger)
        for led, msg in (("Finding F2 [raised by B] severity: must\n", "not a header"), ("### 3. F3 [raised by C] severity: must\n", "not a header"),
                         ("+ F1 [B] severity: must\n", "not a header"), ("f1: [raised by A] severity: must\n", "not a header"),      # F4
                         ("F1 [raised by A, SUPERSEDED by F2-P3] severity: must\nF2 [raised by A]\nF3 [raised by A]\n", "mixes prefixes"),  # F7
                         ("F1 [raised by A, SUPERSEDED by Q1] severity: must\nQ1 [B] what to log?\n", "not all votable"),               # F8
                         ("F1 [raised by A, NEW] severity: must\n", "round 2 did not run"),                                              # F22
                         ("P1 choice: (a) batch [A] (b) keep method (c) for retries [B]\n", "option (b) names no proposer")):          # F24
            res, R, _ = run(led, {})
            assert res is None and err(R, msg), (led, R.errors)
        res, R, d = run("F1 [raised by A] severity: must\nevidence (A): probe P1 [A, C] text\n\nclaim: thing\ncheck: run x\n", {})
        assert res and "thing" in draft(d) and "Check: run x" in draft(d), (R.errors, draft(d))                                      # F4, F25
        res, R, _ = run("F1 [raised by A]\n", all_r2("F1: agree\nF9: agree\n"))
        assert res is None and err(R, "votes on F9, which is not in the ledger"), R.errors                                             # F4
        for w, msg in (("WITHDRAWN: F3-F1", "runs backwards"), ("WITHDRAWN: F1-P3", "mixes prefixes")):                                  # F7
            res, R, _ = run("F1 [raised by A]\nF2 [raised by A]\nF3 [raised by A]\n", {**all_r2("F1: agree\nF2: agree\nF3: agree\n"),
                                                                                       "r2/A.md": f"F1: unsure\nF2: unsure\nF3: unsure\n{w}\n"})
            assert res is None and err(R, msg), (w, R.errors)
        for bad in ("VERDICT: wrong approach\nFINDINGS:\n### x\nVERDICT: ship, final answer\n", "VERDICT: ship | fix first | wrong approach\nFINDINGS:\n",
                    "VERDICT: ship? no: wrong approach\nFINDINGS:\n"):                                                                      # F9
            res, R, _ = run("F1 [raised by A]\n", {"r1/C.md": bad})
            assert res is None and err(R, "r1/C: no valid answer"), (bad, R.errors)
        res, R, _ = run("F1 [raised by A]\n", {"r1/C.err": "x\nexit=124\n", **all_r2("F1: agree\n"), "dropped.txt": "C r3 quota\n"})
        assert res is None and err(R, "r1/C: exited with 124"), R.errors                                                              # F10
        res, R, _ = run("F1 [raised by A]\n", {"seats.txt": "A mA agent\nA mCli\nB mB agent\n"}, "A B")
        assert res is None and err(R, "label A appears twice"), R.errors                                                              # F11
        res, R, _ = run("", {"r2/A.md": "quota reached\n", "r2/B.md": "could not complete\n", "r2/C.md": "WITHDRAWN: none\n"})
        assert res is None and err(R, "r2/A.md: no vote and no WITHDRAWN") and err(R, "r2/B.md: no vote") and not err(R, "r2/C.md"), R.errors  # F12
        res, R, d = run("F1 [raised by B] severity: should\n", {"r1/A.md": "VERDICT: fix first\nFINDINGS:\n### x\n- severity: must\n"})
        assert "CHAIR: A rated 1 round-1 finding(s) must but raises 0" in draft(d), draft(d)                                         # F13
        res, R, d = run("F1 [raised by A] severity: must\n", {"r2/A.md": "F1: unsure\n", "r2/B.md": "F1: agree\n", "r2/C.md": "F1: agree\n"})
        assert res["F1"][:1] == ("accepted",) and res["F1"][2] == "must" and "Verdict (rule): fix first" in draft(d), (res, draft(d))  # F16
        res, R, d = run("F1 [raised by A, C] severity: should (A), must (C)\nQ1 [C] asked\n", {"r1/C.md": "", "dropped.txt": "C r2 x\n"})
        assert res is None and err(R, "F1 names C") and err(R, "Q1 names C"), R.errors                                               # F23
        res, R, d = run("P1 choice: (a) x [A]\n- (b) y [B]\n", {}, kind="plan")
        assert ledger(Run(d))["P1"]["proposers"] == {"A": "a", "B": "b"}                                                              # F24
        res, R, _ = run("F1 [raised by A]\n", {**all_r2("F1: agree\n"), "r2/A.md": "F1: agree\nWITHDRAWN: F1\n"})
        assert res is None and err(R, "votes agree on F1 and also withdraws it"), R.errors                                            # F26
        res, R, _ = run("F1 [raised by A]\n", {**all_r2("F1: agree\n"), "r2/B.md": "F1: agree - crash, severity: must\n"})
        assert res and any("outside '[severity" in n for n in R.notes), (R.errors, R.notes)                                           # F2
        res, R, _ = run("F1 [raised by A] severity: should\n", {**all_r2("F1: agree - the input is the literal `[severity: must]`; I keep should\n")})
        assert res and res["F1"][2] == "should", (R.errors, res)                                                                       # F27
        res, R, d = run("F1 [raised by A]\n", {"dropped.txt": "C r1 gemini quota\n", "r2/A.md": "F1: agree\n", "r2/B.md": "F1: agree\n"})
        (d / "brief.md").write_text("BRIEF")
        assert res and R.voters == ["A", "B"] and "C (mC) dropped from r1" in draft(d), (R.errors, draft(d))                          # F17
        (d / "r2").rename(d / "r2x")
        stdout, sys.stdout = sys.stdout, io.StringIO()
        try:
            prompt(d, "r1", "A")
            for s in "ABC":
                (d / "r1" / f"{s}.anon.md").write_text(f"anon {s}")
            (d / "dropped.txt").write_text("C r2 quota\n")
            prompt(d, "r2", "A")
            try:
                prompt(d, "r2", "A", plan=True)
                raise AssertionError("prompt --plan on a review should refuse")
            except SystemExit as e:
                assert "drop --plan" in str(e)                                                                                        # F21
        finally:
            sys.stdout = stdout
        assert "2-seat council" in (d / "r1" / "A.prompt.md").read_text()                                                             # F17
        assert "anon C" in (d / "r2" / "A.prompt.md").read_text()                                                                     # F18
        res, R, d = run("F1 [raised by A] severity: must\n", {})
        assert draft(d, plan=True).startswith("REFUSED --plan given")                                                                 # F21
        res, R, d = run(hdr, {**yes, "r3/disputed.md": "AGENDA: F1, F2\n", "dropped.txt": "C r3 quota\n"})                        # F19
        (d / "brief.md").write_text("BRIEF")
        for args, msg in (((d, "r3", "A"), "does not match"), ((d, "r3", "C"), "gives no r3 ballot")):
            try:
                prompt(*args)
                raise AssertionError(f"prompt {args[1:]} should refuse")
            except SystemExit as e:
                assert msg in str(e), (args[1:], e)
        (d / "r3" / "disputed.md").write_text("AGENDA: F2\n")
        (d / "r2" / "B.log").write_text("x\nexit=124\n")
        try:
            prompt(d, "r3", "A")
            raise AssertionError("prompt r3 should refuse after a failed round-2 ballot")
        except SystemExit as e:
            assert "exited with 124" in str(e), e
        (d / "r2" / "B.log").unlink()
        (d / "dropped.txt").write_text("B r3 quota\nC r3 quota\n")
        try:
            prompt(d, "r3", "A")
            raise AssertionError("prompt r3 should refuse with one seat")
        except SystemExit as e:
            assert "only 1 seat(s) vote in r3" in str(e), e
        res, R, d = run(led3, {**base, "r3/B.md": "F1: agree\n", "r3/C.md": "F1: agree\n", "r3b/A.items.md": "AGENDA: F1\n"})
        (d / "brief.md").write_text("BRIEF")
        try:
            prompt(d, "r3b", "A")
            raise AssertionError("prompt r3b should refuse an item nobody disputed")
        except SystemExit as e:
            assert "does not match" in str(e), e
        # report (F1)
        res, R, d = run("F1 [raised by A] severity: must\nclaim: thing breaks\nevidence: EVID\nchair check: `x` -> y\n\n"
                        "F2 [raised by B, C] severity: should\nclaim: other\n\nF3 [raised by C]\nclaim: weak\n",
                        {"r2/A.md": "F1: agree\nF2: agree\nF3: disagree\n", "r2/B.md": "F1: agree\nF2: agree\nF3: disagree\n",
                         "r2/C.md": "F1: agree\nF2: agree\nF3: agree\n"})
        assert "not finished (F3 disputed)" in draft(d), draft(d)
        for s, v in zip("ABC", ["disagree"] * 2 + ["agree"]):
            (d / "r3").mkdir(exist_ok=True)
            (d / "r3" / f"{s}.md").write_text(f"F3: {v}\n")
        (d / "r3" / "disputed.md").write_text("AGENDA: F3\n")
        (d / "report.md").write_text("hand")
        dr = draft(d)
        assert "Verdict (rule): fix first" in dr and "Consensus: must (1)" in dr and "EVID" in dr and "Dissent (1)" in dr, dr
        assert "| C | mC agent | 2 | 1 | 0 |" not in dr and "| C | mC | 2 | 1 | 0 |" in dr and (d / "report.md").read_text() == "hand" and "r2/A.md" in dr, dr
        res, R, d2 = run("P1 [A, B] step\nP2 [C] other\nP3 choice: (a) x [A]\n(b) y [B, C]\nQ1 [A] which period?\n", {})
        lp = draft(d2)
        assert "which period?" in lp and "(b) y [B, C]" in lp and "(one seat)" in lp and "Mode: plan, lite" in lp, lp
        res, R, d3 = run("P1 [A] step\n", all_r2("P1: agree\n"))
        assert "by hand" in draft(d3)
        res, R, d4 = run("F1 [raised by A, B] severity: must\n", all_r2(""))
        assert draft(d4).startswith("REFUSED tally has errors")
        # prompts
        res, R, d = run("F1 [raised by A]\nF3 [raised by A, NEW]\nP2 choice: (a) x [A] (b) y [B]\nHANDLED: A NEW\n",
                        {"r2/A.md": "F1: agree\nP2: a\nNEW:\n### n\n", "r2/B.md": "F1: agree\nP2: a\n", "r2/C.md": "F1: disagree\nP2: a\n",
                         "dropped.txt": "C r3 timeout\n"}, kind="plan")
        (d / "brief.md").write_text("BRIEF")
        for start in ("You are seat <LABEL>", "Review the work in the brief", "Plan how to do the task",
                      "Give your position on every finding", "Give your position on every item in the ledger;",
                      "Give your final position on each item", "Give your final position on each plan item",
                      "Answer each item: keep or withdraw"):
            block(start)
        stdout, sys.stdout = sys.stdout, io.StringIO()
        try:
            prompt(d, "r1", "C")
            for s in "ABC":
                (d / "r1" / f"{s}.anon.md").write_text(f"anon {s}")
            prompt(d, "r2", "A", plan=True)
            (d / "r3").mkdir(exist_ok=True)
            (d / "r3" / "disputed.md").write_text("AGENDA: F1, F3\nF1\n")
            prompt(d, "r3", "B", plan=True)
            (d / "r3" / "A.md").write_text("F1: agree\nF3: agree\n")
            (d / "r3" / "B.md").write_text("F1: agree\nF3: disagree\n")
            (d / "r3b").mkdir(exist_ok=True)
            (d / "r3b" / "A.items.md").write_text("AGENDA: F3\nreasons against: x\n")
            prompt(d, "r3b", "A")
        finally:
            sys.stdout = stdout
        assert "seat C of a 3-seat council" in (d / "r1" / "C.prompt.md").read_text()
        t2 = (d / "r2" / "A.prompt.md").read_text()
        assert "3-seat council" in t2 and "anon B" in t2 and "skip question items" in t2, t2[:300]
        t3 = (d / "r3" / "B.prompt.md").read_text()
        assert "2-seat council" in t3 and "You raised: P2" in t3 and "each plan item" in t3 and "## Items for round 3" in t3
        assert "F3: keep | withdraw" in (d / "r3b" / "A.prompt.md").read_text() and "F24:" not in (d / "r3b" / "A.prompt.md").read_text()
        assert "F1: agree | disagree" in t3 and "F3: agree | disagree" in t3 and "F7:" not in t3 and "P4:" not in t3, t3[-600:]
        (d / "seats.txt").write_text("A mA\nB mB agent\nC mC agent\n")
        try:
            prompt(d, "r2", "B")
            raise AssertionError("prompt should refuse when a seat has no log and no agent marker")
        except SystemExit as e:
            assert "no A.err or A.log" in str(e), e
        # snapshot
        g = pathlib.Path(root) / "repo"
        (g / "sub").mkdir(parents=True)
        sh = lambda *a: subprocess.run(["git", "-C", str(g), *a], capture_output=True, check=True)
        sh("init", "-q")
        snap = lambda path=g: (lambda b: (snapshot(path, b), b.getvalue())[1])(io.StringIO())
        (g / "f").write_text("a")
        u0 = snap()
        (g / "f").write_text("a2")
        assert snap() != u0                                                       # unborn HEAD
        (g / ".gitignore").write_text("*.log\n")
        (g / "k").write_text("keep")
        (g / "sub" / "s").write_text("s")
        sh("add", "-A")
        sh("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "i")
        steps = [lambda: ((g / "f").write_text("b"), sh("add", "f")), lambda: (g / "f").write_text("c"),
                 lambda: sh("rm", "-q", "k"), lambda: (g / "x.log").write_text("seat wrote"),
                 lambda: open(g / ".git" / "config", "a").write("\n# seat\n")]
        for step in steps:                                                        # staged edit, second edit, staged
            before = snap()                                                       # deletion, ignored path, .git
            step()
            assert snap() != before
        b0 = snap(g / "sub")
        (g / "sub" / "s").write_text("s2")
        assert snap(g / "sub") != b0                                              # subdirectory repo
        os.symlink(g / "missing", g / "broken")
        snap()                                                                    # broken symlink: no crash
        plain = pathlib.Path(root) / "plain"
        plain.mkdir()
        (plain / "a.txt").write_text("1")
        p0 = snap(plain)
        (plain / "b.txt").write_text("2")
        assert p0.startswith("NO-GIT") and snap(plain) != p0                     # non-git fallback
    print("selftest ok")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] in ("prompt", "tally", "report"):
        sys.dont_write_bytecode = True
        from seats import roster
        try:
            roster(pathlib.Path(a[1]), "r3b")
        except (OSError, ValueError) as error:
            sys.exit(f"ERROR: invalid council roster: {error}")
    if a[:1] == ["selftest"]:
        selftest()
    elif a[:1] == ["tally"] and len(a) == 2:
        sys.exit(1 if tally(pathlib.Path(a[1]))[2] is None else 0)
    elif a[:1] == ["report"] and len(a) in (2, 3) and a[2:] in ([], ["--plan"]):
        report(pathlib.Path(a[1]), plan=a[2:] == ["--plan"])
    elif a[:1] == ["prompt"] and len(a) in (4, 5) and a[2] in ("r1", "r2", "r3", "r3b") and a[4:] in ([], ["--plan"]):
        prompt(pathlib.Path(a[1]), a[2], a[3], plan=a[4:] == ["--plan"])
    elif a[:1] == ["snapshot"] and len(a) == 2:
        snapshot(pathlib.Path(a[1]))
    else:
        sys.exit("usage: council.py tally RUN | report RUN [--plan] | prompt RUN r1|r2|r3|r3b LABEL [--plan] | "
                 "snapshot REPO | selftest")
