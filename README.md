# inventory-recon-agent

> **This is a demo repository, not a production system.** I wrote it as a public example
> of how I design unattended agents, because the agent work I do professionally is
> proprietary. The company, products and data are fictional and synthetic, no code here
> comes from any employer or client, and it has never run against real inventory. The
> tests and CI use an offline stand-in for the model; the Claude integration is included
> but has not been exercised against the live API in this repo.

An unattended LLM agent that reconciles daily inventory between an ERP snapshot and a
physical count, closes only what it can prove, and sends everything else to the right
person with the context to act.

It is a small, self-contained example of how I build agents that run on a schedule with
nobody in the conversation. The scenario is a fictional pharmacy distributor (including
controlled substances).

## Architecture

```mermaid
flowchart TB
    subgraph trigger[Trigger]
        S["Scheduler<br/>GitHub Actions cron (demo)<br/>EventBridge Scheduler (prod)"]
    end

    subgraph inputs["Inputs: data/sample/"]
        ERP[(erp_inventory.csv)]
        CNT[(warehouse_counts.csv)]
        MOV[(movements.csv)]
    end

    subgraph app[src/recon]
        CLI["cli.py<br/>entry point, exit codes"]
        PIPE["pipeline.py<br/>orchestrates one run"]
        SRC["sources.py<br/>load + validate inputs"]
        CHK["checks.py<br/>find gaps, verify causes<br/>(no model)"]
        LLM["llm.py<br/>prompt + strict parsing"]
        POL["policy.py<br/>thresholds, refusals, routing"]
        TRC["trace.py<br/>JSONL trace per run"]
    end

    CFG[(config/policy.toml)]

    subgraph models[Model]
        OFF["HeuristicModel<br/>offline, tests and CI"]
        CL["AnthropicModel<br/>Claude API"]
    end

    subgraph outputs["Outputs: runs/run_id/"]
        T[(trace.jsonl)]
        R[(report.json)]
        E[(escalations.json)]
    end

    S --> CLI --> PIPE
    ERP & CNT & MOV --> SRC
    PIPE --> SRC
    PIPE --> CHK
    PIPE --> LLM
    LLM --> OFF
    LLM -.-> CL
    PIPE --> POL
    CFG --> POL
    PIPE --> TRC
    TRC --> T
    PIPE --> R
    PIPE --> E
    E --> P["People: inventory-ops / compliance"]
```

`pipeline.py` is the only module that knows the order of the steps. Every other module
does one job and can be tested on its own; the model sits behind a small interface, so the
same run works offline (tests, CI) or with Claude.

## How a run works

```mermaid
flowchart LR
    A[CSV exports] --> B{Validate inputs<br/>deterministic}
    B -- invalid --> X[Run stops<br/>exit 1, trace kept]
    B -- valid --> C[Find gaps<br/>deterministic]
    C -- no gap --> M[Matched<br/>silent]
    C -- gap --> D[Model proposes a cause<br/>strict JSON]
    D -- malformed --> E[Escalate]
    D --> F{Verify the cause<br/>deterministic}
    F --> G{Policy thresholds<br/>config/policy.toml}
    G -- verified, in bounds --> R[Auto-resolved]
    G -- otherwise --> E
    G -- CII schedule --> N[Refused<br/>always a person]
```

The model sits in the middle and never certifies its own work.

## Design rules

| Rule | Where it lives |
|---|---|
| **Deterministic checks bracket every model step.** Inputs are validated before the model sees them; its answer is validated for shape, then the proposed cause is checked against the data with plain code. | `sources.py`, `llm.parse_explanation`, `checks.verify` |
| **Missing is a failure, not a pass.** An empty file, a blank field or a SKU with no count stops the run loudly. A malformed model answer escalates that item. | `sources.py`, `pipeline.py` |
| **Confidence thresholds are explicit.** What the agent closes alone, what it escalates and what it refuses are written in a versioned config file, not left to the prompt. | `config/policy.toml`, `policy.py` |
| **Every output traces to its inputs.** Each run writes a JSONL trace with the SHA-256 of every input, the policy, the logic version, every prompt, every model answer, every check and every decision. | `trace.py` |
| **Clean cases are silent.** Matches and verified closures go to the report; only items that need a person reach the escalation queue, routed by type. | `pipeline._deliver` |

A confident model is not a verified one: if the model says *"timing, 0.99"* but no stock
movement explains the gap, the item is escalated (see `test_confident_wrong_cause_is_not_closed`).

## Outcomes

| Outcome | Meaning |
|---|---|
| `matched` | No discrepancy. Nothing is sent to anyone. |
| `auto_resolved` | The cause was proposed by the model **and** confirmed by a deterministic check, within the policy's limits. |
| `escalated` | Needs a person. Sent with the gap, the model's hypothesis, and why it could not be closed. |
| `refused` | The policy forbids the agent from deciding (e.g. any CII discrepancy), even if the explanation checks out. |

## Run it

```bash
pip install -e ".[dev]"
recon data/sample                    # offline model, no API key needed
recon data/sample --model anthropic  # Claude, needs .[anthropic] and ANTHROPIC_API_KEY
pytest -q
```

Sample output:

```
run 20261219T005213Z-d20333fd: 2 matched, 2 auto-resolved, 3 need a person
  [escalated] A004 gap=-1 → inventory-ops: cause 'data_entry' cannot be verified automatically; ...
  [escalated] C202 gap=-10 → compliance: cause 'unknown' cannot be verified automatically; ...
  [refused] C201 gap=-2 → compliance: schedule CII: policy forbids automatic closure; ...
trace: runs/20261219T005213Z-d20333fd/trace.jsonl
```

Exit codes are the contract with the scheduler: `0` nothing needs a person, `2` items
were escalated, `1` the run failed and someone should be paged.

`.github/workflows/scheduled-run.yml` runs it every weekday morning on the sample data and
keeps the trace as an artifact.

## In production

This repo keeps everything local to stay readable. On AWS, the same shape maps to:

- **Schedule:** EventBridge Scheduler triggering a Step Functions workflow (one state per stage above).
- **Traces:** run events to S3 (immutable, one prefix per run) and CloudWatch, decisions to DynamoDB.
- **Escalations:** a queue per route, delivered where the team already works.
- **Improving accuracy:** reviewer corrections stored against the run and item, then replayed
  as evals. The traces are what make this possible: when an agent behaves badly, the first
  question is always *what exactly did it see, call and answer*, and the trace already has it.

## Layout

```
config/policy.toml     thresholds, refusals, routing
src/recon/sources.py   load and validate inputs (fails loudly)
src/recon/checks.py    gap detection and cause verification (no model)
src/recon/llm.py       prompt, strict output parsing, offline and Claude models
src/recon/policy.py    decide: auto-resolve / escalate / refuse
src/recon/trace.py     per-run JSONL trace with input hashes
src/recon/pipeline.py  one unattended run, end to end
tests/                 failure handling first
```
