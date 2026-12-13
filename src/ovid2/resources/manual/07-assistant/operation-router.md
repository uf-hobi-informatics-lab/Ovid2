---
title: Draft mode, plans and the guardrail
summary: How System 1 turns a request into a pre-filled page, a multi-step plan, a question, or a clear refusal.
audience: [user, admin, developer]
---

System 1 is the assistant's **operation router**. It reads your request
and decides what you want Ovid2 to do. It works with an OpenAI-compatible
model (for example Nemotron) today, and later with JEV. What happens next
depends on the request:

```text
your request ─► System 1 ─┬─ one operation   → the page opens in DRAFT mode, pre-filled
                          ├─ several, in order → a PLAN; step 1 opens, the next opens when verified
                          ├─ a needed detail is unknown → one short question
                          ├─ needs looking things up → the general assistant (with tools)
                          └─ not supported   → a clear refusal, nothing else runs
```

## Draft mode

The assistant can open these operations:

- run a job, or run a saved pipeline;
- create a connection, an address, an engine or a pipeline;
- run a workflow;
- create a report;
- change settings;
- add an LLM connection.

The page opens with a **Draft by the assistant** banner. Every field it
understood is filled in and anything still needed is outlined.

- **Nothing is saved until you submit.** The page's own checks, roles and
  approvals apply as usual.
- **Passwords, keys and tokens are never filled in.** You type them.
- **A name must be one you already have.** If the assistant is not sure,
  it leaves the field empty for you to pick rather than guess.

If you are not allowed to do an operation, the assistant says so instead
of opening the page.

## Plans

Ask for several things at once, for example *"create a disc connection
to /data/in, a pipeline from example_pcornet, run it, then a health
report"*. The assistant proposes a **plan**:

1. A plan strip appears at the top of every page.
2. Step 1 opens in draft mode.
3. When you confirm a step, Ovid2 **verifies** it:
   - the connection or pipeline exists;
   - the job finished;
   - the report was saved.
4. The next step then opens on its own after a short notice. Choose
   **Stay here** to stop it and open the step later.
5. A later step re-uses what an earlier one created. For example, the
   run uses the pipeline you just saved.

If a job fails, the plan pauses: **Retry step**, **Skip step**, or ask
the assistant why. **Cancel plan** stops it. Nothing already created is
undone.

## The guardrail

The assistant refuses with a reason when a request is:

- unrelated to operating Ovid2 (general chat, creative writing,
  unrelated coding help);
- about secrets, user accounts, roles, approvals, installation or raw
  patient rows;
- a request to skip a confirmation or an approval;
- an operation Ovid2 does not have;
- beyond your role.

Questions about your runs, data quality and the clinical data models are
always welcome. They go to the general assistant.

## For administrators

Under **LLMs → Routing**, pick the same Nemotron connection for both
*System 1* and *General*, or two different ones. Set the **confidence
threshold**: below it, System 1 hands the turn to the general model. To
switch to JEV later, choose its connection as System 1.

The operation list is `src/ovid2/resources/agent_tools/operations.yaml`.
The API endpoints are under `/api/v1/assistant/` (operations, drafts,
plans). See also [Assistant tools](assistant-tools.md) and
[Approvals](approvals.md).
