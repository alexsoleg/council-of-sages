#!/usr/bin/env python3
"""Run the council's three independent CLI seats with an approved, self-contained brief."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import panel

NEON = "gemini-4-neon"
ASTRA = "gpt-6.3-astra"
OPUS = "claude-opus-5-6"
OPUS_EFFORT = "xhigh"
MODELS = (NEON, ASTRA, OPUS)
ROUNDS = ("r1", "r2", "r3", "r3b")


def init(run, specialists=()):
    roles = panel.build(specialists)
    if (run / panel.FILE).exists():
        raise ValueError("This run already has a panel")
    labels = random.SystemRandom().sample("ABC", 3)
    with (run / "seats.txt").open("x") as f:
        for label, model in zip(labels, MODELS):
            print(label, model, file=f)
    with (run / panel.FILE).open("x") as f:
        json.dump(roles, f, ensure_ascii=False, indent=2)
        print(file=f)


def roster(run, rnd):
    rows = [line.split() for line in (run / "seats.txt").read_text().splitlines()]
    if (len(rows) != 3 or any(len(row) != 2 for row in rows)
            or {r[0] for r in rows} != set("ABC") or {r[1] for r in rows} != set(MODELS)):
        raise ValueError("Expected one Neon, one Astra and one Opus 5.6 seat")
    seats = dict(rows)
    dropped = run / "dropped.txt"
    if dropped.exists():
        for line in dropped.read_text().splitlines():
            if not line.strip():
                continue
            label, start, why = line.split(maxsplit=2)
            if seats.get(label) != NEON or not re.fullmatch(r"quota exhausted(?: .+)?", why, re.I):
                raise ValueError("Only confirmed Neon quota exhaustion permits two seats")
            if ROUNDS.index(start) <= ROUNDS.index(rnd):
                del seats[label]
    return seats


def command(model, work):
    if model == ASTRA:
        cmd = ["codex", "exec", "--ephemeral", "--ignore-user-config", "-s", "read-only",
               "--skip-git-repo-check", "-m", ASTRA, "-c", 'model_reasoning_effort="xhigh"',
               "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0", "-c", "mcp_servers={}"]
        for feature in ("apps", "multi_agent", "memories", "hooks", "plugins", "shell_tool"):
            cmd += ["--disable", feature]
        return cmd + ["-o", str(work / "answer.md"), "-"]
    if model == OPUS:
        return ["claude", "-p", "--model", OPUS, "--effort", OPUS_EFFORT, "--safe-mode",
                "--restricted", "--no-session-persistence", "--permission-mode", "plan",
                "--strict-mcp-config", "--disable-slash-commands", "--tools", "",
                "--output-format", "stream-json", "--verbose"]
    if model != NEON:
        raise ValueError("Unknown seat")
    deny = [f"{action}(*)" for action in
            ("read_file", "write_file", "command", "mcp", "read_url", "execute_url", "download_url")]
    cmd = ["agy", "--input-format", "stream-json", "--output-format", "stream-json",
           "--model", NEON, "--effort", "xhigh", "--mode", "plan", "--sandbox",
           "--disable-slash-commands", "--settings", json.dumps(
               {"toolPermission": "request-review", "permissions": {"deny": deny}})]
    if sys.platform.startswith("linux"):
        home = Path.home()
        state = home / ".gemini/antigravity-cli"
        ag = home / ".gemini/antigravity"
        box = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--die-with-parent"]
        for path in (".agents/council-runs", ".ssh", ".codex", ".claude"):
            if (home / path).exists():
                box += ["--tmpfs", str(home / path)]
        if (home / ".claude.json").exists():
            box += ["--ro-bind", "/dev/null", str(home / ".claude.json")]
        for path in (state, ag):
            if path.is_dir():
                box += ["--bind", str(path), str(path)]
        cmd = box + ["--tmpfs", "/tmp", "--setenv", "TMPDIR", "/tmp", "--chdir", "/tmp"] + cmd
    return cmd


def opus_answer(out):
    """Verify the top-level author and the exact ballot in one Claude Code session."""
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    starts = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
    results = [e for e in events if e.get("type") == "result"]
    if len(starts) != 1 or len(results) != 1 or starts[0].get("model") != OPUS:
        raise ValueError("Missing or ambiguous Opus 5.6 session")
    start, result = starts[0], results[0]
    session = start.get("session_id")
    if (not session or result.get("session_id") != session or result.get("subtype") != "success"
            or result.get("is_error") is not False):
        raise ValueError("Failed or mismatched Opus 5.6 session")

    # Haiku helper usage can exceed the size of a short vote. Only the main
    # assistant stream can establish which model actually wrote that vote.
    usage = result.get("modelUsage", {})
    if ((usage.get(OPUS) or {}).get("outputTokens", 0) <= 0
            or any(k != OPUS and not k.startswith("claude-haiku-") for k in usage)):
        raise ValueError("Unexpected Opus 5.6 model usage")
    first, last = events.index(start), events.index(result)
    text = []
    for i, event in enumerate(events):
        if event.get("type") != "assistant":
            continue
        message = event.get("message", {})
        if (not first < i < last or event.get("session_id") != session
                or event.get("parent_tool_use_id", "") is not None or event.get("error")
                or message.get("role") != "assistant" or message.get("model") != OPUS):
            raise ValueError("Unconfirmed Opus 5.6 answer author")
        text.extend(b["text"] for b in message.get("content", []) if b.get("type") == "text")
    answer = result.get("result")
    if not isinstance(answer, str) or not answer.strip() or answer.strip() != "".join(text).strip():
        raise ValueError("Result does not match the Opus 5.6 answer")
    return answer


def extract(model, work, out, err, rc):
    if model == NEON:
        events = [json.loads(line) for line in out.splitlines() if line.strip()]
        init_event = next((e["init"] for e in events if e.get("event") == "init"), {})
        result = next((e["result"] for e in reversed(events) if e.get("event") == "result"), {})
        if rc or result.get("status") != "SUCCESS":
            # Never infer quota from prompt text, intermediate steps or a successful answer.
            # Only the terminal error counts. A burst limit or an earlier retried
            # failure in stderr must not silently remove a voter.
            error = str(result.get("error") or result.get("error_message") or "")
            if not events and err.strip():
                error = err.strip().splitlines()[-1]
            error = re.sub(r"https?://\S+", "", error)
            transient = re.search(r"per[ _-]?(?:minute|second)|\b[rt]pm\b|rate[ _-]?limit|burst|retry|try again|"
                                  r"\bin \d+\s*(?:s|secs?|seconds?)\b", error, re.I)
            # An authentication error, or a message that denies quota ("not out of quota"), is never quota.
            other = re.search(r"auth\w*\s+(?:fail|error|requir|expir|invalid)|unauthori[sz]ed|log ?in required|"
                              r"credential|permission denied|forbidden|\b40[13]\b|"
                              r"\b(?:not|no longer|isn't|is not)\s+(?:\w+\s+)?(?:out of quota|quota)", error, re.I)
            depleted = re.search(r"quota (?:has been )?exhausted|\bout of quota|"
                                 r"(?:individual|daily|weekly|model|usage) quota (?:exceeded|reached)|"
                                 r"exceeded (?:your |the )?(?:current|daily|weekly|model|usage) quota", error, re.I)
            if depleted and not transient and not other:
                return "quota", ""
            raise ValueError("Neon failed; inspect private log")
        models = [e["init"].get("model") for e in events if e.get("event") == "init"]
        if not models or any(m not in (NEON, NEON + "-xhigh") for m in models + [result.get("model", NEON)]):
            raise ValueError("Unconfirmed Neon model")
        return "ok", result["response"]
    if rc:
        raise ValueError("Non-zero CLI exit")
    if model == OPUS:
        return "ok", opus_answer(out)
    # Trust only codex's stderr banner, never the answer text: exactly one model line, the right model, xhigh effort.
    lines = [l.strip() for b in re.findall(r"^-{8}\n(.*?)\n-{8}$", err, re.M | re.S) for l in b.splitlines()]
    if ({l for l in lines if l.startswith("model:")} != {"model: " + ASTRA}
            or {l for l in lines if l.startswith("reasoning effort:")} != {"reasoning effort: xhigh"}):
        raise ValueError("Unconfirmed Astra model or effort")
    return "ok", (work / "answer.md").read_text()


def launch(folder, label, model):
    prompt = (folder / f"{label}.prompt.md").read_text()
    if model == NEON:
        prompt = json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
    log = folder / (label + (".log" if model == ASTRA else ".err"))
    rc, status = 1, "failed"
    with log.open("x") as stream, tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        try:
            env = dict(os.environ, CLAUDE_CODE_DISABLE_ADVISOR_TOOL="1")
            if model == OPUS:
                # Claude Code gives this variable precedence over --effort.
                env["CLAUDE_CODE_EFFORT_LEVEL"] = OPUS_EFFORT
            proc = subprocess.Popen(command(model, work), cwd=work, text=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=env, start_new_session=True)
            try:
                out, err = proc.communicate(prompt, timeout=1800)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                out, err = proc.communicate()
                stream.write(err + "\n" + out)
                raise ValueError("Timeout")
            stream.write(err + "\n" + out)
            status, answer = extract(model, work, out, err, proc.returncode)
            if status == "ok":
                if not answer.strip():
                    raise ValueError("Empty result")
                with (folder / f"{label}.md").open("x") as f:
                    print(answer.strip(), file=f)
                rc = 0
        except Exception as exc:
            status = "failed"
            print("\n", exc, file=stream)
        finally:
            print(f"\nexit={rc}", file=stream)
    return status


def execute(run, rnd, only=None):
    seats = roster(run, rnd)
    if only:
        if only not in seats:
            raise ValueError(f"Seat {only} gives no {rnd} ballot (dropped in dropped.txt)")
        seats = {only: seats[only]}
    folder = run / rnd
    roles = panel.load(run)
    for label in seats:
        if not (folder / f"{label}.prompt.md").is_file():
            raise ValueError(f"Missing prompt for {label}")
        if rnd == "r1":
            panel.check_prompt(roles, label, (folder / f"{label}.prompt.md").read_text())
        if any((folder / f"{label}.{ext}").exists() for ext in ("md", "log", "err")):
            raise ValueError(f"Preserve the previous ballot and log for {label} before retrying")
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        jobs = {k: pool.submit(launch, folder, k, v) for k, v in seats.items()}
        results = {}
        for k, job in jobs.items():
            try:
                results[k] = job.result()
            except Exception:              # a setup error in one seat must not hide another seat's quota result
                results[k] = "failed"
    for label, status in results.items():
        print(label, seats[label], status)
        if status == "quota" and seats[label] == NEON:
            with (run / "dropped.txt").open("a") as f:
                print(label, rnd, "quota exhausted", file=f)
    return int(any(status == "failed" for status in results.values()))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("action", choices=("init", *ROUNDS))
    parser.add_argument("--only", choices=list("ABC"), help="one retry, clarification or round 3b reply")
    parser.add_argument("--specialist", action="append", default=[], metavar="NAME=CHECK",
                        help="additional perspective chosen by the chair at init, repeat as needed")
    args = parser.parse_args()
    if args.specialist and args.action != "init":
        parser.error("Choose specialists once at init")
    if args.action == "init":
        try:
            init(args.run, args.specialist)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        sys.exit(execute(args.run, args.action, args.only))
