![Three scholars study a shared chart beneath an armillary sphere at sunset.](assets/council-of-sages.webp)

<h1 align="center">Council of Sages</h1>
<p align="center"><strong>Three models review the same evidence. Each gets one vote.</strong></p>
<p align="center"><a href="#expert-roles">Expert&nbsp;roles</a> · <a href="#a-worked-example">Worked&nbsp;example</a> · <a href="#how-the-hybrid-council-works">How&nbsp;it&nbsp;works</a> · <a href="#installation">Installation</a> · <a href="#try-it">Try&nbsp;it</a> · <a href="SKILL.md">Operator&nbsp;guide</a> · <a href="#credits">Credits</a></p>

Use this skill in Codex or Claude Code to review a claim, check a proposal or plan a change. The agent you invoke chairs the council. It asks **Gemini Neon, GPT Astra and Claude Opus 5.6** to work independently, then reports where they agree, where they disagree and what evidence could settle the question.

## Expert roles

Every review and plan starts with **five permanent roles**. Each role gives two models a specific question to investigate. A model can cover several roles and still gets just one vote per finding in a full review.

| Expert role | Responsibility |
|:---|:---|
| **Contrarian** | Looks for a concrete failure or counterexample that would overturn the conclusion. |
| **First principles** | Defines the objective and identifies the assumptions the proposed approach depends on. |
| **Expansionist** | Identifies an overlooked alternative and explains why it is worth testing. |
| **Outsider** | Spots gaps in context or ambiguous terms that could mislead a reader new to the subject. |
| **Executor** | Proposes the smallest feasible next step and specifies how to check whether it worked. |
| **+ Task-specific experts** | Each specialist examines one question that requires expertise beyond the five permanent roles. |

**How specialists are chosen.** Before the first round, the chair identifies questions that could change the decision and assigns each specialist a distinct check. Most tasks need zero to three specialists. You can request specific expertise or let the chair choose.

## A worked example

> We measured a 7% word error rate on speakers the system had never heard during training. Can we publish that sentence?

In a synthetic test, the training and test clips were all different. **Every one of the 40 speakers appeared in both sets.**

The chair added two specialists. A statistician checked whether the split separated the right unit. A speech recognition researcher considered which voice characteristics might recur across recordings.

| Perspective | What it contributed in this review |
|:---|:---|
| **Contrarian** | Every test speaker was a counterexample to the claim. |
| **First principles** | The claim concerns new people. The split held out recordings. |
| **Expansionist** | A new evaluation could hold out whole speakers in each fold. |
| **Outsider** | Readers could easily mistake a new clip for a new speaker. |
| **Executor** | Count the speaker IDs shared across the two sets before publishing. |
| **+ Statistician** | The overlap was 40 out of 40. An unseen-speaker test requires zero. |
| **+ Speech recognition researcher** | Pitch, accent or room acoustics could recur. The supplied data could not establish their effect. |

**Result · 3/3 agreed to correct the claim.** The supported version was “We measured a 7% word error rate on held-out clips from speakers represented in training.” The review took the 7% as given. Accuracy on new speakers remained unknown.

This two-round example used a fictional brief on macOS. The original run used Claude Fable 5.2 alongside Neon and Astra. New reviews use Claude Opus 5.6. The table paraphrases the observations. No private prompts or provider logs are included.

## How the hybrid council works

**Each perspective goes to two different models.** The launcher randomly assigns the labels A, B and C to the models for each run. In the speech recognition example, A and B each made five observations and C made four. Each model still had one vote per finding.

![Lines connect the two models assigned to each perspective. Five permanent perspectives and two specialists yielded 14 observations and three votes per finding.](assets/model-assignments.svg)

<details>
<summary>Read the assignments as a table</summary>

| Perspective | A | B | C |
|:---|:---:|:---:|:---:|
| Contrarian | ✓ | ✓ | |
| First principles | | ✓ | ✓ |
| Expansionist | ✓ | | ✓ |
| Outsider | ✓ | ✓ | |
| Executor | | ✓ | ✓ |
| Statistician | ✓ | | ✓ |
| Speech recognition researcher | ✓ | ✓ | |
| **Observations** | **5** | **5** | **4** |
| **Votes per finding** | **1** | **1** | **1** |

</details>

**The chair checks the evidence**, anonymises the three independent responses and merges duplicate findings. The chair never votes. Only disputed or newly raised points go to another round. The report preserves unresolved objections.

| Mode | What you get |
|:---|:---|
| Review | Independent assessments, cross-examination, a vote on each finding and a verdict. |
| Lite | First-round assessments only, with attribution and gaps. No vote. |
| Plan | Proposed steps, checks, risks and open choices. Lite by default. Ask for all rounds to debate a plan. |

## Installation

The launcher requires **macOS or Linux**, Python 3.9 or later, Git and three signed-in CLIs. Linux also requires `bwrap` for the Neon sandbox. Check that your accounts have access to these exact models and support the requested effort.

| Provider | CLI | Model ID | Effort |
|:---|:---|:---|:---|
| Google | `agy` | `gemini-4-neon` | `xhigh` |
| OpenAI | `codex` | `gpt-6.3-astra` | `xhigh` |
| Anthropic | `claude` | `claude-opus-5-6` | `xhigh` |

Clone into a directory you will keep. The following links the skill for Codex and Claude Code. An existing installation is left untouched.

```sh
git clone https://github.com/alexsoleg/council-of-sages.git
cd council-of-sages
(
  set -e
  test -f SKILL.md && test -f panel.py && test -f seats.py && test -f council.py || exit 1
  for root in "$HOME/.agents/skills" "$HOME/.claude/skills"; do
    dest="$root/council-of-sages"
    if test -e "$dest" || test -L "$dest"; then
      printf 'Keeping %s\n' "$dest"
      continue
    fi
    mkdir -p "$root"
    ln -s "$PWD" "$dest"
  done
)
```

Open a fresh Codex or Claude Code session. Antigravity can request a council through either chair. To update the checkout, run `git pull --ff-only` from its root. To uninstall, remove only the links you created after checking where they point.

## Try it

In Codex, invoke `$council-of-sages`. In Claude Code, use `/council-of-sages`.

> $council-of-sages Review this release plan. Pick the specialists and identify the smallest check that would resolve each disagreement.

> /council-of-sages plan lite Compare two ways to evaluate a model on new speakers. We have several clips per speaker. Include a statistician.

The chair selects the specialists when it sets up the run. The Python helpers handle assignments, prompts, validation and counting. The chair still has to prepare the evidence, anonymise responses, merge findings and finish the report. See the [operator guide](SKILL.md#hybrid-panel) for the exact commands.

## Limits and privacy

- Share only evidence approved for all three providers. Keep run folders outside your repository. They contain prompts, model output and logs. Anonymisation hides model identities during review. It does not remove sensitive information from your brief.
- Adding perspectives can lengthen responses. A typical lite run starts three model processes. A full review may use several rounds. Provider usage limits and charges apply.
- If one provider confirms that its quota is exhausted, the council continues with the other two, whichever they are. At least one model still covers every perspective, and the report names the missing model. With only one provider left there is no council, just a single independent reading. Other unresolved failures leave the council incomplete. There is no automatic model substitution.
- The two readings of each perspective come from different models. Several observations within one response share context. Agreement can still reflect a shared error or a gap in the brief.
- The live example used all three providers on macOS. Offline checks on macOS and Linux include simulated quota loss for each provider and malformed ballots. Live provider access on Linux depends on the local setup.

### Offline checks

Run from the checkout. These checks do not call any provider.

```sh
python3 -B council.py selftest
python3 -B -m unittest discover -s tests -v
```

## Credits

- [Andrej Karpathy · LLM Council](https://github.com/karpathy/llm-council) inspired the independent answers, anonymised peer review and chair synthesis.
- [Ole Lehmann · LLM Council for Claude](https://github.com/aiwithremy/claude-skills-llm-council) inspired the five permanent perspectives.
- Two related approaches are [LeSingh1’s Debate](https://github.com/LeSingh1/debate-skill), with a structured debate among five experts, and [John Lindquist’s Council of Five](https://github.com/johnlindquist/claude/blob/main/skills/council-of-five/SKILL.md), with new personas for each question.

This implementation pairs each role with two models, selects specialists per task and keeps voting power at one vote per model.
