"""Hybrid council. Perspectives steer evidence checks. Only model seats vote."""
import json
import re

CORE = (
    ("Contrarian", "What concrete failure or counterexample would overturn the proposal?"),
    ("First principles", "What is the actual objective, and which assumption does it depend on?"),
    ("Expansionist", "Which overlooked opportunity or alternative is worth testing?"),
    ("Outsider", "What would someone without the author's background misunderstand or need clarified?"),
    ("Executor", "What is the smallest feasible next step and how would you check it?"),
)
PAIRS = ("AB", "BC", "CA")  # Labels are random per run. Any two seats still cover every role.
FILE = "panel.json"


def build(specialists):
    """The chair chooses specialists from the brief before any model responds."""
    roles = {}
    seen = set()
    for i, spec in enumerate([f"{n}={q}" for n, q in CORE] + list(specialists)):
        if not isinstance(spec, str) or not spec.isprintable():
            raise ValueError("Each specialist needs a single line of text")
        name, _, question = (p.strip() for p in spec.partition("="))
        key = " ".join(name.casefold().split())
        if not name or not question or key in seen:
            raise ValueError("Use a distinct --specialist 'Name=concrete check' per perspective")
        seen.add(key)
        code = f"V{i+1}" if i < len(CORE) else f"S{i+1-len(CORE)}"
        roles[code] = dict(name=name, question=question, seats=PAIRS[i % len(PAIRS)])
    return roles


def load(run):
    path = run / FILE
    if not path.exists():
        # Runs made before the hybrid protocol keep their original ballot format.
        if any("## Hybrid perspectives" in p.read_text() for p in (run / "r1").glob("*.prompt.md")):
            raise ValueError("Restore the missing panel.json for this hybrid council")
        return {}
    roles = json.loads(path.read_text())
    if not isinstance(roles, dict):
        raise ValueError("Invalid panel.json")
    try:
        extra = [v["name"] + "=" + v["question"] for k, v in roles.items() if k.startswith("S")]
    except (TypeError, KeyError) as exc:
        raise ValueError("Invalid specialist in panel.json") from exc
    if build(extra) != roles:
        raise ValueError("Invalid perspectives or assignments in panel.json")
    return roles


def assigned(roles, label):
    return [k for k, role in roles.items() if label in role["seats"]]


def instructions(roles, label):
    lines = [
        "## Hybrid perspectives",
        "Examine the brief independently from each assigned perspective. Give one overall answer.",
        "After the required answer append exactly one line per ID below, using VIEW ID: observation.",
        "Replace the question with one specific evidence-based observation, check or evidence gap.",
        "Put material findings or plan items in the main answer too. Do not invent concerns.",
        "These perspectives have no votes. Never infer the identity of another seat.",
    ]
    for code in assigned(roles, label):
        role = roles[code]
        lines.append(f"VIEW {code}: {role['name']} — {role['question']}")
    return "\n".join(lines)


def check_prompt(roles, label, prompt):
    if roles and instructions(roles, label) not in prompt:
        raise ValueError(f"Regenerate r1/{label}.prompt.md from the original panel.json")


def observations(roles, label, answer):
    expected = set(assigned(roles, label))
    found = {}
    for line in answer.splitlines():
        match = re.match(r"^\s*(?:[-*] )?\**VIEW\s+(\w+)\**\s*:\**\s*(.*)$", line, re.I)
        if not match:
            continue
        code, note = match[1].upper(), match[2].strip()
        if (code not in expected or code in found or not note
                or note in (roles[code]["question"], f"{roles[code]['name']} — {roles[code]['question']}")):
            raise ValueError(f"Unexpected, repeated or unanswered VIEW {code}")
        found[code] = note
    if expected != found.keys():
        raise ValueError("Missing VIEW " + ", ".join(sorted(expected - found.keys())))
    return found


def summary(roles, readings):
    lines = ["## Round 1 perspectives", "",
             "Each line is one perspective on the evidence. Only model seats count in a vote.", ""]
    for code, role in roles.items():
        one = sum(label in readings for label in role["seats"]) == 1
        lines.append(f"### {code} · {role['name']}" + (" (one reader)" if one else ""))
        lines.extend(["", role["question"], ""])
        for label in role["seats"]:
            if label in readings:
                lines.append(f"- {label} — {readings[label][code]}")
        lines.append("")
    return lines
