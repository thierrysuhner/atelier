# Architecture of Atelier

Atelier takes a developer from a vague idea to running, tested, deployed software
and keeps every artefact in step afterwards (PDF phases P1–P7). Nine LLM agents do the
creative work. Our own code decides what happens when: it runs the phases, checks every
agent answer, stores the artefacts, and keeps the links between them. The developer
approves each phase and every change.

This page answers the C4 questions: which agents there are, what they do, which model
they use and why, which tools and MCP servers they have, how they work together, and how
the artefacts are stored and kept consistent (and where that fails).

## Overview

![System: UI, our code, agents, tools, and storage](architecture-system.svg)

*Source: [architecture-system.puml](architecture-system.puml)*

![Artefact flow from P1 to P7](architecture-flow.svg)

*Source: [architecture-flow.puml](architecture-flow.puml)*

The main idea: **the LLM proposes, our code decides.** Agents write drafts and
proposals; deterministic code checks them (and sends them back with the concrete
problems), assigns IDs, keeps the trace graph, and changes a phase only when the developer
clicks. This split comes from what we saw in real runs: instructions alone ("change
nothing else", "don't guess the language", "check your design") were not followed
reliably, but a check after the answer catches it every time.

| Layer | Where | What it does |
|---|---|---|
| UI | `frontend/` (React, TypeScript, Tailwind CSS, shadcn/ui) over `app/api/` (FastAPI) and `app/services/` | The seven phases on top, the chat on the left, *Waiting for you* (approvals) above the open phase on the right; live updates by Server-Sent Events; voice input transcribed on this computer (steps 22 to 24; Streamlit until step 21) |
| Control | `app/core/phases.py`, `jobs.py`, `change.py` | Phase rules R1–R12 (below); one background job per project; change plans run step by step |
| Checks | `app/core/*_check.py`, `drift.py`, `test_results.py`, `deploy_check.py` | Requirements quality, design consistency, code ↔ design structure, test coverage, deployment ↔ design, drift. No AI |
| Agents | `app/agents/` | Nine agents on the OpenAI Agents SDK |
| LLM layer | `app/core/llm.py`, `cache.py` | Model per tier, retries, re-asking for invalid structured answers, cost log, spending cap per project, record/replay |
| Tools | `app/tools/`, `app/languages/` | PlantUML renderer and MCP server, file-system MCP server, Docker sandbox (also an MCP server), tree-sitter language adapters, export |
| Storage | one git repository per project in `~/se-workspaces/<name>/` | Artefact files, state, trace graph, chat, events, proposals |

## The agents

Each agent is an OpenAI Agents SDK `Agent` with instructions, tools, and a structured
output type (Pydantic) where the answer is data. They are made by `make_agent()`, which
picks the model tier.

| Agent | Responsibility | Tier | Input (R4: only approved upstream artefacts) | Tools | Output |
|---|---|---|---|---|---|
| **Orchestrator** | Reads every chat message and decides who handles it, or answers itself (status, how-to) | light | The message, phase and statuses, the last 4 chat lines, a factual description of the environment | One routing tool per specialist and mode (e.g. `architect_explain`, `developer_change`, `run_tests`), `phase_rules_tool`, `get_state`, `answer` | A routing decision; our code then runs the specialist |
| **Requirements Analyst** (P1) | Finds gaps and ambiguity, asks up to 3 rounds of questions (with suggested answers), then writes requirements with acceptance criteria | thinking (questions about the requirements: working) | The initial description, earlier questions and answers, the current requirements | None: one structured answer (questions *or* a draft) | `requirements.yaml` (+ readable `.md`) |
| **Architect** (P2, P3) | Writes and changes the design model and its decisions; asks when the stack or key choices are unclear; explains "why?"; proposes alternatives; updates the design from hand-edited code | thinking (explanations: working) | Approved requirements only (not the description, not the chat), the current design and decisions | `check_design`, `diagram_source`, `list_supported_languages`, PlantUML MCP server (`render_svg`, `validate`); for explanations `trace_links`, `decisions_about` | `design.json` + `decisions.yaml` (diagrams are generated from it) |
| **Design Reviewer** (P3) | Critic: checks every design change for requirement coverage, consistency across diagrams, unclear responsibilities | thinking | The design, the requirements, the developer's request, the list of changes | `check_design`, `coverage` | Findings (high / medium / low) shown under the proposal |
| **Developer** (P4) | Writes the code from the approved design, with trace tags; fixes differences the structure check finds | working | The approved design and decisions only (it never sees the description, the requirements chat, or the developer's other messages) | File-system MCP server (read, write, edit, list) in its proposal folder, `check_structure`, `set_dependencies` | Files in `src/` (as a proposal) |
| **Test Engineer** (P5) | Writes tests from the acceptance criteria and scenarios, runs them | working | Requirements, design, and the code's **signatures only** (no method bodies), so tests check what the requirements say | File-system MCP server, `run_tests` (Docker) | Files in `tests/`, a test run |
| **Bug Fixer** (P5, P7) | For a failing test: decides whether the code, the test, or the design is wrong, and proposes a verified patch; for the demo, injects a realistic bug | working | The failing tests with their errors, the code, the tests, the design's classes and contracts | File-system MCP server (read only), `propose_patch` (applied and tested in Docker before it is shown), `finish`, `inject_bug` | A patch as a proposal, with its cause |
| **DevOps** (P6) | Writes Dockerfile, `docker-compose.yml`, configuration example, and `RUNNING.md`; builds and smoke-tests | working | Approved design (stack, components, deployment nodes) and the code's structure | File-system MCP server, `deploy_check`, `smoke_test_tool`, `finish` | Files in `deploy/` + smoke-test result (`run.sh` is written by our code) |
| **Consistency Keeper** (P7) | Turns a change request, bug report, new requirement, or hand code change into a change plan: one step per affected artefact, with instructions | thinking | Statuses, the requirements, design, and tests in short form, the drift report, the request | `impact` (the trace graph's answer for given IDs) | A change plan; our code runs it step by step |

**Why three tiers of one model:** the course allows one model
(`deepseek/deepseek-v4.1-flash-1017`), so the tiers differ only in reasoning effort (see
[Model and reasoning effort](#model-and-reasoning-effort)). The thinking tier makes the
artefacts everything else is built on; the working tier works against hard checks
(structure check, tests in Docker, smoke test) that catch its mistakes; the light tier
only routes.

## MCP servers and tools

| Server / tool | Used by | Why it exists |
|---|---|---|
| **PlantUML MCP server** (own, `app/tools/plantuml_mcp.py`): `render_svg`, `validate` | Architect | The Architect can see whether a diagram renders and read PlantUML's error with its line. PlantUML runs in SANDBOX mode, so `!include` can't read local files |
| **File-system MCP server** (official `@modelcontextprotocol/server-filesystem`, pinned to 2.4.0; wrapper `app/tools/files_mcp.py`) | Developer, Test Engineer, Bug Fixer (read only), DevOps | Agents read and write files only inside their own proposal folder; our wrapper hides the real path (`/project/src`), lists only the allowed tools per agent, and blocks `.git`, `.env`, and the chat. Reach per agent: the Developer `src/`, the Test Engineer `tests/`, the Bug Fixer the whole project read only, DevOps the whole project except `requirements/`, which is left out of its builds too (it writes only `deploy/`, `config.example`, `RUNNING.md`) |
| **Projects, read-only** (own, `app/tools/project_mcp.py`, step 32): `list_projects`, `project_status`, `get_requirements`, `get_design`, `get_diagram`, `trace`, `impact`, `test_results`, `drift`, `change_plan`, `changelog`, `search`; resources `project://<name>/requirements.yaml` and `design.json` | Claude Code and other MCP clients (not our agents) | Other agents can look things up in a project without being able to change it (R1, R5): every project is opened through a read-only view that allows only the methods known to read (any other, also one added later, raises), derived data (the trace graph) isn't saved, projects are found by name only, and files are read through the file server's guard (no `.env`, no `.git`) |
| **Docker sandbox** (`app/tools/sandbox.py`; also an MCP server, `app/tools/sandbox_mcp.py`: `run_tests`, `build_image`, `compose_up`, `compose_down`, `http_check`, `compose_run`, `run_command`) | Test Engineer and Bug Fixer (tests), DevOps (smoke test), Developer (import check) | Generated code runs only in containers (R10): a filtered copy of the project, no mounts, no network for tests, limits on memory, processes, and disk, never the API key. The agents call it through function tools in our process, so the folder is fixed by our code and the number of runs is capped; the MCP server offers the same operations to other MCP clients |
| **Language adapters** (`app/languages/`: Python, JavaScript/TypeScript, generic) | Our checks | tree-sitter reads classes, methods, calls, and trace tags from the code; each adapter knows its test command, how to read the results (JUnit XML), and its Docker image |
| **Function tools** (per agent, see the table above) | All agents | Our deterministic checks (design check, structure check, coverage, deploy check, trace lookups) offered to the agent, so it can check its own work before answering |

## How the agents work together

- **Orchestrator → specialist.** Every chat message goes to the Orchestrator (light tier,
  about $0.0001 per message). Its tools *decide* who handles the message; our code then
  runs that specialist as a job. We planned the SDK's `agent.as_tool` but changed it:
  inside a tool call, a specialist's error becomes text for the model (no Retry for the
  developer), and another model call would rewrite the specialist's answer. Each
  answer in the chat starts with a line saying who handles it and why (R7). Approve and
  Start stay buttons: in the chat they get only an explanation (R1).
- **Architect ↔ Design Reviewer (P3).** Every design change by the Architect goes to the
  Reviewer before the developer sees it. High findings go back to the Architect
  automatically (at most 2 rounds); medium and low ones are shown to the developer under
  the proposal, with *Fix* and *Ignore*. The activity feed shows the exchange.
- **Test Engineer → Bug Fixer → tests (P5).** When tests fail, the Bug Fixer decides who
  is wrong. Its patch is applied in a copy and the tests run in Docker before the
  developer sees it; after *Accept*, the tests run again.
- **Consistency Keeper → every artefact's agent (P7).** For a change after deployment,
  the Keeper writes a plan (requirements → design → code → tests → deployment, only from
  the highest affected artefact down). Our code runs it: each step is a job for that
  artefact's agent, the developer accepts and approves each result, and a step only
  starts when its inputs are approved. When an artefact the plan "kept" can't be approved
  (e.g. tests that call a method whose parameters changed), its agent is offered the
  concrete problem. The end writes a change summary to `CHANGELOG.md`. Plans also run
  *before* deployment: from the code phase on, a change to an earlier artefact (the design
  while testing, say) becomes a plan over the artefacts that exist; what was approved is
  approved again, the current phase's draft stays a draft. When the Bug Fixer finds that a
  bug report needs the design changed, the plan turns into a design change (design →
  code), keeping the test that shows the bug.
- **Checks → agent (all phases).** After each answer our code checks it (IDs, design
  check, structure check, coverage, deploy check, scope of a change) and sends it back
  with the concrete problems, up to a fixed number of tries. What is left is shown, never
  hidden (R8).

### Phase rules (enforced by our code, `app/core/phases.py`)

| Rule | |
|---|---|
| R1 | The system never moves to the next phase on its own: the developer approves and starts. Phases only move forward: going back to an earlier artefact is a change plan |
| R2 | Agents ask instead of guessing (questions in P1, stack questions in P2, …) |
| R3 | Every result can be seen, discussed (chat with it as context), and changed (edit or chat) |
| R4 | Each phase is generated only from approved upstream artefacts |
| R5 | A first draft is saved as a draft; every later agent change is a proposal shown as a diff, applied only on *Accept* |
| R6 | Every element has an ID and trace links |
| R7 | Every agent action is announced (who, what, why) |
| R8 | Errors are shown, explained, and retryable |
| R9 | A change to an approved artefact marks everything downstream stale; stale inputs block approval |
| R10 | Generated code runs only in Docker, without the API key |
| R11 | IDs are stable: agents write placeholders (`REQ-NEW-1`), our code assigns the next free ID |
| R12 | One agent job at a time per project |

## Artefact storage

Each generated project is its own **git repository** in `~/se-workspaces/<name>/` (outside
our repository: a repository inside another one isn't committed properly). Every
approval is a commit with a tag (`approved/<artefact>/<n>`); the environment commits as
`se-environment`, hand edits as `developer`, so drift detection can tell them apart.

| File | Content |
|---|---|
| `project.md` | Name and initial description |
| `requirements/requirements.yaml` (+ `.md`) | Requirements: ID, title, type, priority, description, acceptance criteria; open questions with answers |
| `design/design.json` | The design model: tech stack, actors, use cases (→ requirements), classes (attributes, methods with contracts → acceptance criteria, relations), components, deployment nodes, scenarios (ordered messages), activities |
| `design/decisions.yaml` (+ `.md`) | Design decisions: topic, choice, alternatives, rationale, affected elements |
| `design/questions.yaml` | The Architect's questions and the answers |
| `src/`, `tests/` | Code with trace tags (`Implements: UC-03, REQ-007-AC1`), tests with `Verifies:` tags |
| `deploy/`, `run.sh`, `RUNNING.md`, `config.example` | Deployment |
| `CHANGELOG.md` | Summaries of changes after deployment |
| `state.json` *(not in git)* | Phase, status per artefact (draft / approved / stale), approved commits |
| `trace.json` *(not in git)* | The trace graph |
| `events.jsonl`, `chat.jsonl` *(not in git)* | Activity feed and chat |
| `.proposals/` *(not in git)* | Open proposals (git worktrees, one branch each), the last test and smoke-test results, the log of accepted proposals |

UML diagrams are **not stored**: they are generated from `design.json` whenever they are
shown, so they can't go stale or be edited apart from the model. The export
(`python -m app.tools.export`) writes them as `.puml` and `.svg` for the showcases.

## Synchronisation (C2)

**How it works**

1. **IDs everywhere** (R6, R11): `REQ-004`, `REQ-004-AC2`, `UC-03`, `SC-02`, `ACT-01`,
   `class:Loan`, `method:LoanService.borrow`, `file:src/loan.py`, tests by name.
2. **The trace graph** (`app/core/trace.py`) links them: requirement → criterion, use case
   *covers* requirement, scenario/activity *realizes* use case, method contract
   *specifies* criterion, class *in_component*, method *implemented_in* file, criterion
   *tested_by* test, component *deployed_as* service. It is rebuilt from the artefacts
   (the trace tags in code and tests are read with tree-sitter), so it can't drift from
   them.
3. **Stale marking** (R9): changing an approved artefact marks everything downstream
   stale (requirements → design → code → tests → deployment); a stale input blocks the
   next approval. The Trace tab narrows it down: after a changed criterion, it marks
   exactly the methods and tests built from it, with the cause.
4. **Drift detection** (`app/core/drift.py`, no AI): the structure of the code (classes,
   attributes, methods, parameters, the calls of every sequence diagram, trace tags) is
   compared with the design; files edited by hand since their last approval are listed;
   compose services are compared with the deployment nodes. It runs when a project is
   opened and on *Check consistency*. Each difference shows its diagrams, requirements,
   and tests, and offers **Update design from code** (Architect + Reviewer) or **Change
   code to match design** (Developer). The developer chooses; the fix is a proposal.
5. **Change propagation** (`app/core/change.py`): the Consistency Keeper's plan, run step
   by step as described above, ending with tests, smoke test, and a change summary.

**Where it fails** (seen in our runs and the step 20 showcases)

- **Drift sees structure, not behaviour.** A method whose body changed but whose
  signature and calls didn't is no drift; only the tests notice it.
- **An update from the code makes the code stale** (R9) although it didn't change, so
  code, tests, and deployment must be approved again: correct by the rules, but several
  clicks.
- **Two rounds after a hand edit.** After *Update design from code*, the design often links
  the hand-written method to a use case or criterion that its trace tag doesn't name, so
  one difference is left. Seen in 2 of 3 showcase hand edits; *Change code to match
  design* fixed it in 10 seconds each time.
- **The model changes more than asked.** Asked to add one method to the design, the
  Architect also rewrote descriptions, other contracts, and a decision, and said nothing
  else changed. Our code puts back everything outside the chosen differences and lists
  what it put back.
- **A change plan is a guess.** The Keeper sometimes "keeps" an artefact that is
  affected (tests calling a method whose parameters changed). Our code checks the real
  result before each approval and offers the fix, but the plan alone would have been
  wrong.
- **Every change touches every approval.** Even a one-line change takes about ten clicks
  (accept and approve per artefact). That is R1 and R9 working as intended, and the cost
  of keeping the developer in control.
- **Languages without structure reading** (Java, Go, Rust, Ruby) get no drift detection
  and no per-test results; the app says so.
- **Deployment drift** compares services with deployment nodes, not the configuration
  inside them.
- **Gaps the graph can't see:** code that depends on a changed rule without a trace tag
  for it isn't marked stale; the tests are the safety net.

## The LLM layer

Every model call goes through `app/core/llm.py`:

- the model and reasoning effort for the agent's tier (`app/config.py`);
- retries for temporary errors and for structured answers that don't validate (some
  OpenRouter providers return empty or malformed answers); a 2-minute limit per request;
- a cost line per call in `logs/usage.jsonl` (agent, project id, tokens, the real cost
  OpenRouter reports), shown per project (no cap of our own since 2026-12-11);
- record/replay (`LLM_CACHE_MODE`): answers saved by request, so the tests and the demo
  can run without the API. 133 recorded answers are committed in `tests/llm_cache/`.

## Model and reasoning effort

The course allows one model, `deepseek/deepseek-v4.1-flash-1017` via OpenRouter. The
agents differ in how much the model reasons (`app/config.py`, `REASONING`):

| Tier | Reasoning | Agents | Why |
|---|---|---|---|
| thinking | medium | Requirements Analyst, Architect, Design Reviewer, Consistency Keeper | their output is what everything else is built on |
| working | low | Developer, Test Engineer, Bug Fixer, DevOps; questions about an artefact | they work against deterministic checks (structure, tests, smoke test), which catch mistakes |
| light | none | Orchestrator (routing), short summaries | short answers; about 10 times cheaper, measured 2026-11-07 |

**Measured in step 20** (P1 + P2 of an early test project, 3 runs each, same description and
answers, only the thinking tier changed):

| Thinking tier | Requirements (criteria), average | Approvable designs | Sent back by our checks | Time P2 | Cost P1 + P2 |
|---|---|---|---|---|---|
| medium | 12.7 (33.7) | 3 of 3 | 1 of 3 runs | 2–3 min (one run 34 min) | $0.023–0.112 |
| none | 10 (20) | 3 of 3 | 0 of 3 runs | under 1 min | $0.007–0.016 |

`medium` stays: its requirements have about 70 % more acceptance criteria, and those are
what the tests, the trace graph, and the coverage check are built on. A whole project
still costs cents to a dollar ($0.16–0.27 for the small and medium showcases, $0.89 for
the larger one, P1–P7 with all changes).

## Size

About 20,000 lines of Python in `app/`, 9 agents, 4 MCP servers (3 our own), about 1,040 tests
for Atelier itself (no test calls the real API).
