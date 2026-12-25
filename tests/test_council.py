import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT if (ROOT / "seats.py").is_file() else ROOT / "skills/council-of-sages"))
import seats
import panel
import council


def view_lines(run, label):
    return "".join(f"VIEW {key}: Measured evidence for {key} from {label}\n"
                   for key in panel.assigned(panel.load(run), label))


def opus_events(answer="answer", usage=None):
    if usage is None:
        usage = {seats.OPUS: 12}
    return [
        {"type": "system", "subtype": "init", "session_id": "s", "model": seats.OPUS},
        {"type": "assistant", "session_id": "s", "parent_tool_use_id": None,
         "message": {"role": "assistant", "model": seats.OPUS, "content": [{"type": "text", "text": answer}]}},
        {"type": "result", "session_id": "s", "subtype": "success", "is_error": False, "result": answer,
         "modelUsage": {k: {"outputTokens": v} for k, v in usage.items()}},
    ]


CLAUDE_LIMIT = "You've hit your 5-hour limit · resets 1:00pm (UTC)"
# The last line Codex 0.179.0 printed with the plan exhausted, curly apostrophe included.
CODEX_LIMIT = ("ERROR: You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits "
               "or try again at Jan 2nd, 2030 1:00 PM.")


def opus_limit(status="rejected", is_error=True, code=429):
    """What Claude Code streams when the plan limit is reached: a CLI notice, not an Opus answer."""
    return [
        {"type": "system", "subtype": "init", "session_id": "s", "model": seats.OPUS},
        {"type": "rate_limit_event", "session_id": "s", "rate_limit_info":
            {"status": status, "resetsAt": 1893589200, "rateLimitType": "five_hour", "overageStatus": "rejected"}},
        {"type": "assistant", "session_id": "s", "parent_tool_use_id": None, "error": "rate_limit",
         "message": {"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": CLAUDE_LIMIT}]}},
        {"type": "result", "session_id": "s", "subtype": "success", "is_error": is_error, "api_error_status": code,
         "result": CLAUDE_LIMIT, "modelUsage": {}},
    ]


def banner(model="gpt-6.3-astra"):
    return f"--------\nmodel: {model}\nreasoning effort: xhigh\n--------\n"


def stream(events):
    return "\n".join(map(json.dumps, events))


class CouncilTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        seats.init(self.run_dir)
        for rnd in ("r1", "r2"):
            folder = self.run_dir / rnd
            folder.mkdir()
            for label in "ABC":
                text = "approved facts"
                if rnd == "r1":
                    text += "\n" + panel.instructions(panel.load(self.run_dir), label)
                (folder / f"{label}.prompt.md").write_text(text)

    def test_composition_and_launch(self):
        team = seats.roster(self.run_dir, "r1")
        self.assertEqual(set(team.values()), {"gemini-4-neon", "gpt-6.3-astra", "claude-opus-5-6"})
        for platform in ("linux", "darwin"):
            with patch.object(sys, "platform", platform):
                for model in team.values():
                    args = seats.command(model, self.run_dir)
                    self.assertIn(model, args)
                    self.assertFalse(any("dangerously" in a for a in args))
                    if model == seats.OPUS:
                        self.assertEqual(args[0], "claude")
                        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-6")
                        self.assertEqual(args[args.index("--effort") + 1], "xhigh")
                        self.assertEqual(args[args.index("--tools") + 1], "")
                        self.assertEqual(args[args.index("--output-format") + 1], "stream-json")
                        self.assertIn("--verbose", args)
                    if model == seats.NEON:
                        self.assertIn("--sandbox", args)
                        self.assertEqual(args[0], "bwrap" if platform == "linux" else "agy")
                        self.assertIn("command(*)", args[-1])

    def test_linked_tmp_is_mounted_at_its_real_path(self):
        with patch.object(sys, "platform", "linux"), patch.object(seats.os.path, "realpath", return_value="/scratch/tmp"):
            args = seats.command(seats.NEON, self.run_dir)
        self.assertNotIn("/tmp", args)
        for flag in ("--tmpfs", "TMPDIR", "--chdir"):
            self.assertIn((flag, "/scratch/tmp"), list(zip(args, args[1:])))

    def test_opus_pins_effort_without_changing_parent(self):
        with patch.dict(os.environ, CLAUDE_CODE_EFFORT_LEVEL="low", CLAUDE_CODE_RETRY_WATCHDOG="1"), patch.object(seats.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 0
            proc.communicate.return_value = (stream(opus_events()), "")
            self.assertEqual(seats.launch(self.run_dir / "r1", "A", seats.OPUS), "ok")
            env = popen.call_args.kwargs["env"]
            self.assertEqual(env["CLAUDE_CODE_EFFORT_LEVEL"], "xhigh")
            self.assertEqual(env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"], "1")
            self.assertNotIn("CLAUDE_CODE_RETRY_WATCHDOG", env)
            self.assertEqual(os.environ["CLAUDE_CODE_EFFORT_LEVEL"], "low")

    def test_quota_drops_any_provider(self):
        team = seats.roster(self.run_dir, "r1")
        for who in seats.MODELS:
            label = next(k for k, v in team.items() if v == who)
            for rnd in ("r1", "r2"):
                (self.run_dir / "dropped.txt").unlink(missing_ok=True)
                with patch.object(seats, "launch", side_effect=lambda folder, label, model:
                                  "quota resets 2030-01-02 13:00" if model == who else "ok"):
                    self.assertEqual(seats.execute(self.run_dir, rnd), 0)
                self.assertEqual((self.run_dir / "dropped.txt").read_text(),
                                 f"{label} {rnd} quota exhausted resets 2030-01-02 13:00\n")
                self.assertEqual(set(seats.roster(self.run_dir, "r2").values()), set(seats.MODELS) - {who})
                self.assertEqual(len(seats.roster(self.run_dir, "r1")), 2 if rnd == "r1" else 3)
            (self.run_dir / "dropped.txt").write_text(f"{label} r1 isolation unavailable\n")
            with self.assertRaises(ValueError):
                seats.roster(self.run_dir, "r1")

    def test_one_seat_is_no_council(self):
        for who in seats.MODELS:
            (self.run_dir / "dropped.txt").unlink(missing_ok=True)
            with patch.object(seats, "launch", side_effect=lambda folder, label, model:
                              "ok" if model == who else "quota"):
                self.assertEqual(seats.execute(self.run_dir, "r1"), 1)
            self.assertEqual(set(seats.roster(self.run_dir, "r1").values()), {who})
            with patch.object(seats, "launch") as launch, self.assertRaises(ValueError):
                seats.execute(self.run_dir, "r2")
            launch.assert_not_called()

    def test_opus_limit(self):
        def read(events, rc=1):
            return seats.extract(seats.OPUS, self.run_dir, stream(events), "", rc)
        for rc in (0, 1):
            status, note = read(opus_limit(), rc)
            self.assertEqual(status, "quota")
            self.assertRegex(note, r"^resets 2030-01-0[123] \d\d:\d\d \S+$")
        for reset in (None, "soon", 1893589200000000):
            odd = opus_limit()
            odd[1]["rate_limit_info"]["resetsAt"] = reset
            self.assertEqual(read(odd), ("quota", ""))
        # An Opus answer that quotes the message, after a window rejected but paid with usage credits.
        answer = opus_events(CLAUDE_LIMIT)
        self.assertEqual(read(answer[:1] + opus_limit()[1:2] + answer[1:], 0), ("ok", CLAUDE_LIMIT))
        temporary = opus_limit()
        del temporary[1]
        paid = opus_limit()                # the plan is used up, but paid credits serve the session
        paid[1]["rate_limit_info"].update(overageStatus="allowed", isUsingOverage=True)
        for events in (temporary, paid, opus_limit(status="allowed_warning"), opus_limit(code=529), opus_limit(code=401)):
            with self.assertRaises(ValueError):
                read(events)

    def test_astra_limit(self):
        def read(err, rc=1):
            return seats.extract(seats.ASTRA, self.run_dir, "", err, rc)
        answer = self.run_dir / "answer.md"
        answer.touch()                     # Codex leaves it empty when the limit stops the turn
        self.assertEqual(read(f"{banner()}user\nbrief\n\n{CODEX_LIMIT}\n{CODEX_LIMIT}\n"),
                         ("quota", "resets Jan 2nd, 2030 1:00 PM"))
        for last in ("Your workspace is out of credits. Add credits to continue.", "Quota exceeded. Check your plan and billing details.",
                     "You hit your spend cap set in your workspace. Increase your spend cap to continue."):
            self.assertEqual(read(f"{banner()}ERROR: {last}"), ("quota", ""))
        # The brief is echoed on stderr, so a quoted limit is no evidence.
        quoted = f"{banner()}user\n{CODEX_LIMIT}\n\n"
        for last in ("ERROR: unexpected status 401 Unauthorized", "ERROR: Quota exceeded: requests per minute", "ERROR: exceeded retry limit, last status: 429 Too Many Requests",
                     "ERROR: stream disconnected before completion"):
            with self.assertRaises(ValueError):
                read(quoted + last)
        answer.write_text("VERDICT: ship\n")
        with self.assertRaises(ValueError):
            read(banner() + CODEX_LIMIT)
        self.assertEqual(read(quoted, 0), ("ok", "VERDICT: ship\n"))

    def test_non_quota_failure_and_substitution(self):
        for who in seats.MODELS:
            with patch.object(seats, "launch", side_effect=lambda folder, label, model:
                              "failed" if model == who else "ok"):
                self.assertEqual(seats.execute(self.run_dir, "r1"), 1)
            self.assertFalse((self.run_dir / "dropped.txt").exists())
        with self.assertRaises(ValueError):
            seats.extract(seats.ASTRA, self.run_dir, "", "model: gpt-6.2-sol", 0)

    def test_opus_identity(self):
        def read(usage):
            return seats.extract(seats.OPUS, self.run_dir, stream(opus_events(usage=usage)), "", 0)

        self.assertEqual(read({seats.OPUS: 13}), ("ok", "answer"))
        self.assertEqual(read({seats.OPUS: 13, "claude-haiku-5-5": 2}), ("ok", "answer"))
        self.assertEqual(read({seats.OPUS: 98, "claude-haiku-5-5": 174}), ("ok", "answer"))
        for model in ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-6", "opus"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                read({model: 13})
            with self.subTest(mixed=model), self.assertRaises(ValueError):
                read({seats.OPUS: 13, model: 1})
        with self.assertRaises(ValueError):
            read({seats.OPUS: 0})

    def test_opus_requires_a_matching_main_answer(self):
        start, reply, result = opus_events(usage={seats.OPUS: 98, "claude-haiku-5-5": 174})
        helper = dict(reply, message=dict(reply["message"], model="claude-haiku-5-5"))
        cases = {
            "no authorship evidence": [result],
            "missing assistant": [start, result],
            "helper wrote ballot": [start, helper, result],
            "mixed authors": [start, helper, reply, result],
            "child": [start, dict(reply, parent_tool_use_id="subtask"), result],
            "wrong session": [start, dict(reply, session_id="other"), result],
            "wrong model": [dict(start, model="claude-opus-5-5"), reply, result],
            "altered ballot": [start, reply, dict(result, result="other text")],
            "failed": [start, reply, dict(result, is_error=True)],
            "duplicate result": [start, reply, result, result],
            "late assistant": [start, result, reply],
        }
        for case, events in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                seats.extract(seats.OPUS, self.run_dir, stream(events), "", 0)

    def test_neon_status(self):
        def read(result, error="", rc=0):
            events = [{"event": "init", "init": {"model": seats.NEON}},
                      {"event": "result", "result": result}]
            return seats.extract(seats.NEON, self.run_dir, "\n".join(map(json.dumps, events)), error, rc)
        self.assertEqual(read({"status": "SUCCESS", "response": "quota exhausted"})[0], "ok")
        self.assertEqual(read({"status": "ERROR", "error": "RESOURCE_EXHAUSTED: daily quota exceeded"})[0], "quota")
        # Real Neon CLI wording from past quota incidents, with all account details removed.
        msg = "Individual quota reached. Resets in 18h37m6s."
        self.assertEqual(read({"status": "ERROR", "error_message": msg}), ("quota", "resets in 18h37m6s"))
        self.assertEqual(seats.extract(seats.NEON, self.run_dir, "", msg, 3)[0], "quota")
        self.assertEqual(read({"status": "ERROR", "error": "Exceeded your current quota. https://example.org/rate-limits"})[0], "quota")
        with self.assertRaises(ValueError):
            read({"status": "ERROR", "error": "RESOURCE_EXHAUSTED: per-minute quota exhausted"})
        with self.assertRaises(ValueError):
            read({"status": "ERROR", "error": "login required"}, "quota exhausted\nretrying", 1)
        with self.assertRaises(ValueError):
            read({"status": "ERROR", "error": "RESOURCE_EXHAUSTED"})
        with self.assertRaises(ValueError):
            read({"status": "ERROR"}, "HTTP 429: transient connection error", 1)
        with self.assertRaises(ValueError):
            read({"status": "ERROR"}, "login required", 1)

    def test_reject_default_models(self):
        path = self.run_dir / "seats.txt"
        path.write_text(path.read_text().replace(seats.OPUS, "opus"))
        with self.assertRaises(ValueError):
            seats.roster(self.run_dir, "r1")

    def test_quota_from_cli_through_tally(self):
        labels = seats.roster(self.run_dir, "r1")
        neon_limit = {"event": "result", "result": {"status": "ERROR", "error": "weekly quota exceeded"}}
        limits = {seats.NEON: f"print({json.dumps(neon_limit)!r}); raise SystemExit(1)",
                  seats.OPUS: f"print({stream(opus_limit())!r}); raise SystemExit(1)",
                  seats.ASTRA: f"import sys; print({banner() + CODEX_LIMIT!r}, file=sys.stderr); open('answer.md','w'); raise SystemExit(1)"}
        for path in (self.run_dir / "r2").iterdir():
            path.unlink()
        for who in seats.MODELS:
            with self.subTest(exhausted=who):
                for path in [self.run_dir / "dropped.txt", *(self.run_dir / "r1").iterdir()]:
                    if not path.name.endswith(".prompt.md"):
                        path.unlink(missing_ok=True)
                out = next(k for k, v in labels.items() if v == who)

                def fake_command(model, work):
                    label = next(k for k, v in labels.items() if v == model)
                    answer = "VERDICT: ship\nFINDINGS:\n" + view_lines(self.run_dir, label)
                    if model == who:
                        program = limits[model]
                    elif model == seats.OPUS:
                        program = f"print({stream(opus_events(answer))!r})"
                    elif model == seats.NEON:
                        events = [{"event": "init", "init": {"model": model}},
                                  {"event": "result", "result": {"status": "SUCCESS", "response": answer}}]
                        program = f"print({stream(events)!r})"
                    else:
                        program = f"import sys; print({banner()!r}, file=sys.stderr); open('answer.md','w').write({answer!r})"
                    return [sys.executable, "-c", program]

                with patch.object(seats, "command", side_effect=fake_command):
                    self.assertEqual(seats.execute(self.run_dir, "r1"), 0)
                self.assertTrue((self.run_dir / "dropped.txt").read_text().startswith(f"{out} r1 quota exhausted"))
                self.assertFalse((self.run_dir / "r1" / f"{out}.md").exists())
                (self.run_dir / "ledger.md").touch()
                proc = subprocess.run([sys.executable, "-B", str(Path(seats.__file__).with_name("council.py")),
                                       "tally", str(self.run_dir)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"dropped: {out} from r1", proc.stdout)

    def test_timeout_is_not_quota(self):
        with patch.object(seats.subprocess, "Popen") as popen, patch.object(seats.os, "killpg") as stop:
            proc = popen.return_value
            for label, model in zip("ABC", seats.MODELS):
                proc.communicate.side_effect = [subprocess.TimeoutExpired("cli", 1800), ("", CODEX_LIMIT)]
                self.assertEqual(seats.launch(self.run_dir / "r1", label, model), "failed")
            self.assertEqual(stop.call_count, 3)
        self.assertTrue((self.run_dir / "r1/A.err").read_text().endswith("exit=1\n"))

    def test_tally_validates_live_roster(self):
        labels = seats.roster(self.run_dir, "r1")
        (self.run_dir / "ledger.md").touch()
        for prompt in (self.run_dir / "r2").iterdir():
            prompt.unlink()
        for who in labels:
            for label in labels:
                for name in (f"{label}.md", f"{label}.err"):
                    (self.run_dir / "r1" / name).unlink(missing_ok=True)
                if label != who:
                    (self.run_dir / "r1" / f"{label}.md").write_text(
                        "VERDICT: ship\nFINDINGS:\n" + view_lines(self.run_dir, label))
                    (self.run_dir / "r1" / f"{label}.err").write_text("exit=0\n")
            other = next(k for k in labels if k != who)
            for lines, valid in ((f"{who} r1 quota exhausted\n", True), (f"{who} r1 quota exhausted resets 13:00\n", True),
                                 (f"{who} r1 isolation unavailable\n", False), (f"{who} r1 quota unknown\n", False),
                                 (f"{who} r1 quota exhausted\n{other} r1 quota exhausted\n", False)):
                (self.run_dir / "dropped.txt").write_text(lines)
                proc = subprocess.run([sys.executable, "-B", str(Path(seats.__file__).with_name("council.py")),
                                       "tally", str(self.run_dir)], capture_output=True, text=True)
                self.assertEqual(proc.returncode == 0, valid, proc.stdout + proc.stderr)


class HybridPanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        seats.init(self.run_dir, ["Statistician=What is the independent unit?",
                                 "Speech researcher=Can cues recur across clips?"])
        self.roles = panel.load(self.run_dir)
        (self.run_dir / "brief.md").write_text("Compare errors on new speakers.")
        self.ledger = self.run_dir / "ledger.md"
        self.ledger.write_text("P1 [A, B, C] Check speaker overlap\nQ1 [A] Which baseline?\n")

    def answer(self, plan=True, missing=None):
        for label in "ABC":
            if label == missing:
                continue
            council.prompt(self.run_dir, "r1", label, plan)
            r1 = self.run_dir / "r1"
            prompt = (r1 / f"{label}.prompt.md").read_text()
            self.assertFalse(any(model in prompt for model in seats.MODELS))
            for code, role in self.roles.items():
                self.assertEqual(role["question"] in prompt, label in role["seats"])
            msg = "APPROACH: Group by speaker\nSTEPS:\n1. Check IDs\n" if plan else "VERDICT: fix first\nFINDINGS:\n"
            msg += view_lines(self.run_dir, label)
            for ext in ("md", "anon.md"):
                (r1 / f"{label}.{ext}").write_text(msg)
            (r1 / f"{label}.err").write_text("exit=0\n")

    def test_core_and_specialists_cover_every_pair(self):
        for extra in range(5):
            roles = panel.build([f"Expert {i}=Check {i}" for i in range(extra)])
            self.assertEqual(len(roles), 5 + extra)
            self.assertEqual({r["name"] for r in roles.values() if r["name"][:6] != "Expert"},
                             {"Contrarian", "First principles", "Expansionist", "Outsider", "Executor"})
            for role in roles.values():
                self.assertEqual(len(set(role["seats"])), 2)
            for missing in "ABC":
                active = set("ABC") - {missing}
                covered = {k for label in active for k in panel.assigned(roles, label)}
                self.assertEqual(covered, set(roles))
            counts = [len(panel.assigned(roles, s)) for s in "ABC"]
            self.assertLessEqual(max(counts) - min(counts), 1)

    def test_specialists_are_additive(self):
        for bad in (["contrarian=Override"], ["A=x", "a =y"], ["Name"], ["x= "], ["=y"], ["Foo=Bar\nX"]):
            with self.assertRaises(ValueError):
                panel.build(bad)
        with self.assertRaises(ValueError):
            seats.init(self.run_dir, ["Other=Changed"])
        self.assertEqual(panel.load(self.run_dir), self.roles)

    def test_lite_neon_drop_still_covers_every_role(self):
        labels = seats.roster(self.run_dir, "r1")
        neon = next(s for s in labels if labels[s] == seats.NEON)
        (self.run_dir / "dropped.txt").write_text(f"{neon} r1 quota exhausted\n")
        active = sorted(seats.roster(self.run_dir, "r1"))
        self.ledger.write_text(f"P1 [{', '.join(active)}] Group by speaker\nQ1 [{active[0]}] Which baseline?\n")
        self.answer(missing=neon)
        state, _, result = council.tally(self.run_dir, quiet=True)
        self.assertEqual(result["P1"][0], "pending")
        self.assertEqual({k for notes in state.readings.values() for k in notes}, set(self.roles))
        council.report(self.run_dir, plan=True)
        draft = (self.run_dir / "report.draft.md").read_text()
        self.assertEqual(draft.count("(one reader)"), len(panel.assigned(self.roles, neon)))
        self.assertNotIn("Voters:", draft)
        for notes in state.readings.values():
            for value in notes.values():
                self.assertEqual(draft.count(value), 1)

    def test_views_are_not_votes(self):
        self.ledger.write_text("F1 [raised by A, B, C] severity: must\nclaim: Speaker overlap\n")
        self.answer(plan=False)
        for s in "ABC":
            council.prompt(self.run_dir, "r2", s)
            (self.run_dir / f"r2/{s}.md").write_text("F1: agree - same speakers\n")
            (self.run_dir / f"r2/{s}.err").write_text("exit=0\n")
        run, _, result = council.tally(self.run_dir, quiet=True)
        self.assertEqual(sum(map(len, run.readings.values())), 14)
        self.assertEqual(result["F1"], ("accepted", dict.fromkeys("ABC", "agree"), "must"))
        council.report(self.run_dir)
        self.assertIn("F1 (3/3)", (self.run_dir / "report.draft.md").read_text())

    def test_bad_readings_and_changed_panel_block_report(self):
        self.answer()
        path = self.run_dir / "r1/A.md"
        good = path.read_text()
        for bad in (good.rsplit("VIEW ", 1)[0], good + "VIEW V1: Duplicate\n",
                    good + "VIEW S9: Unknown\n", good.replace("VIEW V1: Measured evidence for V1 from A", "VIEW V1: ")):
            path.write_text(bad)
            with self.assertRaises(SystemExit):
                council.report(self.run_dir, plan=True)
        path.write_text(good)
        profile = self.run_dir / panel.FILE
        profile.write_text(json.dumps(panel.build(["Different=New question?"])))
        self.assertIsNone(council.tally(self.run_dir, quiet=True)[2])
        profile.unlink()
        self.assertIsNone(council.tally(self.run_dir, quiet=True)[2])

    def test_empty_or_wrong_plan_ledger_blocks_draft(self):
        self.answer()
        for invalid in ("", "F1 [raised by A] severity: must\n", "P1 [B]\n", "Q1 [] No label?\n"):
            self.ledger.write_text(invalid)
            with self.assertRaises(SystemExit):
                council.report(self.run_dir, plan=True)

    def test_quota_in_round_two_preserves_earlier_observations(self):
        self.ledger.write_text("F1 [raised by A, B, C] severity: must\nclaim: Speaker overlap\n")
        self.answer(plan=False)
        team = seats.roster(self.run_dir, "r1")
        neon = next(label for label, model in team.items() if model == seats.NEON)
        (self.run_dir / "dropped.txt").write_text(f"{neon} r2 quota exhausted\n")
        for s in seats.roster(self.run_dir, "r2"):
            council.prompt(self.run_dir, "r2", s)
            (self.run_dir / f"r2/{s}.md").write_text("F1: agree - same speakers\n")
            (self.run_dir / f"r2/{s}.err").write_text("exit=0\n")
        state, _, result = council.tally(self.run_dir, quiet=True)
        self.assertIn(neon, state.readings)
        self.assertEqual(len(state.expected("r2")), 2)
        self.assertEqual(result["F1"][0], "accepted")
        (self.run_dir / f"r1/{neon}.md").unlink()
        self.assertIsNone(council.tally(self.run_dir, quiet=True)[2])
