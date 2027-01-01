# Agent Skills

Reusable, public `SKILL.md` workflows for AI coding and operations agents.

Part of Patrick Selamy's public agent-systems work:
[selamy.dev](https://selamy.dev) ·
[GitHub profile](https://github.com/pselamy) ·
[Operating Agent Fleets](https://github.com/pselamy/operating-agent-fleets) ·
[laneq](https://github.com/selamy-labs/laneq) ·
[resume](https://selamy.dev/resume/)

This repository is intentionally generic. It contains durable engineering
practices that can be used in any organization without depending on customer
names, local filesystem paths, credentials, or product-specific
context.

Third-party public skills may be consumed from their upstream projects with
their own license terms; they should not be republished in this repository.

## Skills

Generated from `skills/*/SKILL.md` frontmatter via `python scripts/sync_generated_copies.py --write`. Do not edit this list by hand; CI fails if it drifts from `SKILL.md`.

<!-- BEGIN GENERATED SKILLS CATALOG -->
- `adaptive-estimation`: Use when tracking a slowly-varying latent quantity from noisy measurements with quantifiable uncertainty — a drifting metric, capacity, latency trend, or confidence. Prefer a Kalman-style adaptive estimator over fixed moving averages or static thresholds.
- `adaptive-loop-budgeting`: Use when an autonomous loop needs explicit limits on attempts, time, cost, tool calls, verification depth, or risk, and a clear stop, continue, yield, or escalate decision.
- `adopt-and-delete`: Use when adopting a shared module, library, chart, or service, or doing any consolidation, migration, or refactor that supersedes existing code. The change that adds the replacement must REMOVE what it replaced, in the same atomic change.
- `adversarial-review`: Use before claiming a high-stakes artifact done, verified, or merged. Have an independent grader adversarially review it — prompted to refute and find reasons not to ship, not to bless — and iterate to an explicit ship-or-revise verdict.
- `agent-drives-ui`: Use when an agent operates a UI on the user's behalf through conversation, navigating, filling forms, updating live views, with real-time bi-directional state sync. Activates on conversational app control, agent drives the front end, agentic UX, or choosing an agent-to-app protocol.
- `agent-otel-trajectory`: Emit OpenTelemetry trajectory spans (tool-call, latency, token usage) as an agent works — vendor-neutral, via otel-cli wrapping shell tool-calls, exported to any OTLP backend.
- `agentic-coding-loop`: Use when implementing code from a spec through a bounded build-test-fix loop with explicit acceptance criteria, automated checks, live verification when needed, and clear stop conditions.
- `agents-as-iac-modules`: Use when onboarding, scaling, decommissioning, or auditing autonomous agents (or any "software employee") in a fleet. Model each agent as a reusable infrastructure-as-code module whose inputs are its facets, so its whole configuration is declarative, reviewable, and reproducible.
- `ascii-ui-mockups`: Use when exploring or communicating a UI layout before writing code. Sketch the screen as a text mockup — boxes, fields, labels — and offer a few distinct variations, so the layout decision is made cheaply in a PR or chat before anyone builds it.
- `authoring-html-email`: Build client-facing HTML email that actually renders — correct multipart MIME (HTML + plain-text fallback ALWAYS), inline styles, and verify by rendering the received message.
- `authoring-skills-vs-mcp`: Use when deciding whether a capability should be a SKILL or an MCP SERVER, and how to author either well. The axis is knowledge-vs-capability: would the agent READ this to know how, or CALL this to do it?
- `batched-ssh-enumeration`: Use when a loop or watchdog SSHes across many hosts to probe, enumerate, or act. Force non-interactive SSH with timeouts so one un-authable host cannot hang the loop, and check a heartbeat so a stuck-but-alive process is detected.
- `bazel-ephemeral-sandbox`: Use when an agent or CI task runs Bazel on a shared host. Run each invocation in a per-task worktree with a private native output_user_root, a capped owner-only disk cache, free-space guards, a durable lease, and teardown that retains dirty or unpushed work.
- `c4-architecture`: Use when documenting a system's architecture, not just drawing one diagram. Apply the C4 model — context, container, component, deployment — choosing the level by audience, stopping at context plus container for most teams, and writing the result into versioned markdown.
- `challenge-the-premise`: Use when a request bakes in an assumption that may be wrong — a leading question, an already-chosen approach, a framing. Interrogate the premise before answering as asked; if the question itself is flawed, say so and answer the better question, with reasoning.
- `codegraph-bootstrap`: Use when starting code exploration or implementation in a repository where CodeGraph may be available. Ensure CodeGraph is installed/initialized when authorized, then prefer CodeGraph queries for semantic code context.
- `codegraph-worktree-startup`: Use when starting or resuming code work in a repository. Verify CodeGraph, initialize or sync the local graph, keep indexes uncommitted, and prefer graph queries before broad file reads.
- `colocated-pod-tolerations`: Use when a Kubernetes Job, CronJob, or Pod is pinned to a specific node (via podAffinity, nodeSelector, or nodeAffinity) to share a node or an RWO volume. It must also carry that node's tolerations or it is permanently unschedulable.
- `command-creator`: Use when turning a repeated workflow into a Claude Code slash command. Structure the command markdown, choose argument handling and allowed tools, and write agent-executable steps so the workflow runs consistently instead of being re-explained every time.
- `complexity-budgets`: Use when code review or implementation needs enforceable limits on branching, nesting, cognitive complexity, function size, or parameter count. Compose language-specific complexity analyzers with repo-native lint gates.
- `connector-readiness`: Use when installing, repairing, or verifying an MCP or other authenticated connector, especially when configuration, authentication, quota, and real artifact access can be mistaken for one another.
- `context-anchored-patching`: Use when patching code you do not fully control or that moves between runs. Anchor edits on unique surrounding context and verify by behavior, never by line number or a grep that only confirms the text is present somewhere.
- `continuous-issue-resolution`: Use when an agent should continuously resolve an authorized backlog through bounded implementation, tested PRs, independent review, and evidence-backed closure. GitHub Issues may hold the queue; an existing authoritative backlog works too.
- `credential-proxy`: Use when a workload (agent, sandbox, container, CI job) must call an authenticated upstream (LLM/provider/cloud API) but should not hold the credential itself. Keep the secret in a proxy that injects it, so a compromised workload cannot exfiltrate the key.
- `criticality-tiered-reporting`: Use when deciding what a service or worker should report and how loudly — alerts, progress updates, logs, notifications. Tier output by criticality so the important signal is not buried in routine chatter.
- `data-connector-building`: Use when building integrations or replacing synthetic demos with real data sources. Requires source contracts, idempotent ingestion, validation, observability, and fixture-backed tests.
- `declarative-first`: Use for any change to a system's behavior, anywhere. Default to declaring desired state in version-controlled source that tooling reconciles, not making a live mutation. The test for any change is "where is the declared source, and what reconciles it?"
- `disk-pressure-forensics`: Use when disk usage is high, df and du disagree, or an agent must diagnose full filesystems without deleting valuable work.
- `early-return-over-else`: Use when control flow is getting nested or hard to scan. Prefer guard clauses and early returns while preserving behavior with tests.
- `email-triage`: Use when building or operating an agent email triage loop that turns recent inbox messages into prioritized, source-linked actions without duplicating project-specific rules across agents.
- `enums-codify-behavior`: Use when behavior modes are represented by booleans, strings, or repeated conditionals. Prefer enums or tagged unions with behavior per case.
- `ephemeral-workspace-lifecycle`: Use when creating, inheriting, handing off, or cleaning a temporary worktree, clone, task directory, build output, or local cache. Give every ephemeral resource an owner and terminal cleanup contract, preserve dirty work, and prevent scratch storage from exhausting its host.
- `event-sourcing`: Use when designing a system where state-change history matters — audit, replay, temporal queries, debugging, or telemetry provenance. Record every change as an immutable domain event and derive state from the log; guard external side effects during replay.
- `evidence-claim-boundaries`: Use when verifier output, schemas, fixtures, templates, CI, or readiness artifacts are being used to support live, human-gated, hardware, deployment, or completion claims.
- `exhaustive-match`: Use when every known variant must be handled. Prefer compiler, type-checker, linter, or test-enforced exhaustive matches.
- `feature-coverage-not-just-line-coverage`: Use when coverage percentage is treated as proof. Require named feature behavior tests, source fixtures, and anti-overfit checks alongside line coverage.
- `full-disk-forensics`: Use when a filesystem is full or nearly full, especially when df and du disagree. Checks deleted-open files, privilege blind spots, journald, temp worktrees, caches, and safe cleanup evidence.
- `gate-before-push`: Use before opening a pull request. Reproduce the repository's OWN CI gates locally and make them green first — including its bespoke checks — so the PR arrives green and merges first-try instead of burning scarce CI iterations.
- `github-pr-shepherding`: Use when monitoring, unblocking, or driving GitHub PRs or native stacks through required checks, group merge, merge queues, auto-merge for ordinary PRs, runner pickup, or blocker comments. Verify current GitHub state and report merged or blocked with evidence.
- `graceful-shutdown-stateful-agents`: Make a stateful container/agent survive SIGTERM→SIGKILL on Kubernetes without losing in-flight work or corrupting on-disk state.
- `grounded-generation`: Use when generating content, reports, summaries, evaluations, or code against external facts. Requires verified source data, explicit lineage, and no invented capabilities or copied answers.
- `iac-incident-response`: Use during infrastructure outages when fixes must preserve declarative source of truth instead of leaving live manual drift behind.
- `iac-not-ad-hoc`: Use for infrastructure, repository settings, cloud resources, Kubernetes, runner, secret, cron, runtime config, or deployment changes. Requires a declarative source of truth.
- `instrumented-service-scaffold`: Use when creating or reviewing a new long-running service so observability, runtime flags, tests, coverage gates, and release controls exist from the first commit.
- `interface-over-conditionals`: Model behavioral variation as an interface with N implementations and select the right one for the context — instead of branching on a type/flag at every call site.
- `knowledge-routing`: Use when you capture a learning and must decide where it lives. Route by type — shared construct to a skill, fact to memory, reference to a doc, behavior to a thin pointer — so it propagates once and is never duplicated or re-derived.
- `lean-on-oss-standards`: Use when choosing implementation patterns for observability, runtime configuration, API typing, CI, auth, or infrastructure. Biases toward proven open standards before custom machinery.
- `live-money-discipline`: Use when building or changing a system whose actions are irreversible — moving money, trading, production deploys, data deletion, external sends. Gate every live action behind dry-run, explicit go-live signoff, a kill switch, and blast-radius limits, and default to the reversible path.
- `live-state-verification`: Use when verifying service health, deployed state, cluster objects, credentials, or automation results where the wrong auth context can produce false empty results.
- `loop-governance-and-learning`: Use after an iteration, bug, review, incident, or repeated failure to decide what durable artifact should change: tests, skills, docs, decision logs, issues, or nothing.
- `low-level-executor-task-spec`: Use when dispatching a task to an autonomous executor or sub-agent that does not share your context. Spell out exact paths, the literal access command, naming and identity conventions, and known gotchas — assume zero tribal knowledge.
- `map-dispatch-over-conditionals`: Use when stable named cases are implemented as long if or switch chains. Prefer table, map, or strategy dispatch with explicit fallback behavior.
- `merge-conflict-discipline`: Resolve merge conflicts by intent (never blind accept-ours/theirs) AND prevent them structurally — integrate, never clobber.
- `mermaid-diagrams`: Use when you need to create, version-control, or document software as text-based diagrams — class, sequence, flowchart, ER, state, or C4. Pick the diagram type deliberately and generate Mermaid so diagrams live in the repo and stay maintainable alongside code.
- `oke-arc-runners-opentofu`: Use when designing, reviewing, or implementing self-hosted GitHub Actions runners on Oracle Kubernetes Engine with Actions Runner Controller and OpenTofu. Covers runner scale sets, GitHub App secrets, OKE kubeconfig, autoscaling, and declarative rollout boundaries.
- `orchestrate-agy`: Reliably launch, bound, supervise, and verify lowercase `agy` in interactive tmux or headless mode. Use for AGY delegation, remote or alternate-user operation, auth recovery, quota routing, durable run evidence, and detecting silent permission or no-output failures.
- `orchestrate-claude`: Reliably launch, supervise, resume, and hand off Claude Code as an interactive tmux worker. Use for bounded Claude delegation, remote or alternate-user operation, auth recovery, dedicated quota routing, and proving a directive was submitted rather than merely pasted.
- `orchestrate-codex`: Reliably launch, supervise, resume, and hand off Codex CLI as an interactive tmux worker. Use for bounded Codex delegation, remote or alternate-user operation, approval recovery, quota routing, and proving a prompt was submitted rather than pasted or queued.
- `orchestrate-gemini`: Safely control Google Gemini CLI on local or remote hosts with private checkouts, immutable goals, least-privilege sandbox policy, durable leases and evidence, restart-safe resume, and system-of-record verification. Use for bounded delegation, jump-box operation, auth or quota routing, tmux recovery, and non-generating validation.
- `otel-emit-at-will`: Use when an agent needs to emit a telemetry value or event mid-reasoning without managing trace context. Route by signal type (metrics first, events, spans only when parentable) so an agent never orphans a span or has to thread context by hand.
- `parameter-design`: Use when designing or reviewing a function, method, or constructor signature. Make calls unambiguous and misuse-resistant by splitting nullable/optional control switches, removing overload ladders, and keeping defaults behavior-neutral.
- `parse-dont-validate`: Use at a boundary that takes untrusted input — API, config, user data, a queue message. Parse it into a typed value that makes invalid states unrepresentable, instead of validating and passing the raw data onward for the core to re-check or blindly trust.
- `plugin-authoring`: Use when packaging skills, commands, agents, or hooks into a Claude Code plugin and publishing to a marketplace. Get the directory structure, plugin.json and marketplace.json manifests, version bump, and local-test loop right so the plugin installs cleanly and is version-pinnable.
- `polyglot-monorepo-arch`: Use when choosing build and packaging tooling for a multi-language monorepo. Earn complexity before adopting it — a shared schema contract plus each language's native tooling beats Bazel, Nix, or rules_oci until reproducibility or scale pain is concrete and fleet-wide.
- `portfolio-delivery-control`: Check a multi-project delivery ledger deterministically at coordinator wakeups, directive intake, worker admission, review readiness, and witness follow-through. Use when projects disappear, ready work ages, evidence conflicts, or parallel work becomes serial. Composes maintained transport and review mechanisms without adding supervisors.
- `prd-reliability-standard`: Use when writing or reviewing a PRD, product specification, or technical design document. Requires a concrete reliability section in every PRD (target, failure modes, graceful degradation, self-recovery, and operator notification) and a point-by-point answer in every design.
- `prefer-fakes-over-mocks`: Use when choosing or reviewing test doubles — deciding between a fake, stub, or mock for a collaborator. Default to fakes (working in-memory implementations); reserve interaction mocks for the narrow cases where the interaction itself is the contract.
- `process-aware-done`: Use when reporting or reviewing done, verified, passed, sent, matched, green, or complete claims. Requires artifact evidence plus a legitimate, reproducible path to the result.
- `product-feedback-loop`: Use when turning stakeholder, reviewer, customer, beta, analytics, or interview feedback into product decisions, tracked work, evals, experiments, or an explicit decision to gather more evidence.
- `product-loss-descent`: Use when iterating on a product, app, or codebase across multiple work sessions. Treat development like a training loop: define a measurable product loss, drive it monotonically down each epoch with NO regressions, and stop when loss plateaus.
- `property-based-testing`: Use when example tests can't cover the input space — parsers, serializers, encoders, money math, state machines, anything with a roundtrip or invariant. Assert properties that hold for all inputs, let the framework generate cases and shrink failures to a minimal counterexample.
- `protobuf-authoring`: Use when writing or reviewing a .proto schema. Apply consistent naming/style and — the part that actually bites — the wire- and consumer-compatibility rules, so the schema reads cleanly and can evolve without breaking deployed readers. Gate it with buf lint plus breaking-change detection.
- `public-repo-ci-isolation`: Use when configuring CI for a public or fork-accepting repository, or choosing runners for untrusted pull requests. Untrusted fork code must never run on a trusted self-hosted runner with access to secrets or internal network.
- `pull-request-writing`: Use when opening or updating a pull request title and description so a reviewer who has not read the agent conversation can understand and verify the change.
- `push-over-polling`: Use when designing how one component learns about another's state changes — observability, status propagation, readiness, or event reaction. Prefer server push over client polling; if polling is unavoidable, bound it.
- `rackspace-spot`: Diagnose Rackspace Spot cloudspaces, SpotNodePool resources, and market pricing using official spotctl CLI or spot-go-sdk. Use when investigating wonCount=0, spot node eviction, 404 wrong-org cloudspace errors, or bid rates safely within OpenTofu IaC boundaries.
- `radical-brevity`: Use as a final edit for prose on any communication surface, including email, chat, documents, commit and PR descriptions, review comments, and prose in diffs. Cut words while preserving meaning, context, accuracy, tone, and action.
- `readme-excellence`: Use when creating or auditing a repository README. A README earns its keep — every section answers a real reader question, the quickstart actually runs, and a diagram appears only when it replaces prose.
- `reddit-research`: Use when collecting Reddit discussion signals for research, trend discovery, or hypothesis generation. Requires terms-aware access, source lineage, rate-limit discipline, and clear uncertainty.
- `regression-ratchet`: Use when fixing a bug, incident, or regression. In the same change, add the guard that would have caught it — matched to the failure class — so the problem can recur at most once. A fix without its ratchet is half-done.
- `resilient-pool-refresh`: Use when a job refreshes or validates a pool of credentials, tokens, sessions, or connections. Isolate per-item failures, classify terminal (needs human re-auth) versus transient (auto-retry), and alert clearly instead of failing the whole batch silently.
- `rest-resource-modeling`: Use when designing or reviewing a REST/HTTP API: resource names, paths, verbs, status codes, and the contract. Enforces Richardson Maturity Model Level 2 as the deliberate ceiling, plural single-word resource nouns, and schema-first OpenAPI.
- `restart-resilience`: Use when a stateful worker or service can be restarted, rescheduled, or crash mid-task. Guarantees it resumes its full in-flight and scheduled work from durable state on any restart, never silently dropping work.
- `rwo-volume-maintenance`: Use when a job does maintenance on a single-writer (ReadWriteOnce) volume or live database that a running service still owns — pruning, compaction, retention, vacuum. Prefer snapshot/offline processing and bound the job generously so it cannot starve itself.
- `safe-remote-shell-commands`: Use when commands cross shell boundaries through SSH, nested shells, tmux, heredocs, substitutions, variables, or quoted data. Prevent expansion by the wrong interpreter, simplify transport, and verify resulting state.
- `secret-to-secret-manager-verified`: Use when migrating a secret from any source into a secret manager. Requires non-empty extraction, exact-byte preservation, readback hash verification, and source destruction only after verified match.
- `self-hosted-runner-substrate`: Use when designing or repairing Kubernetes-backed self-hosted CI runners, especially Actions Runner Controller, runner scale sets, registry pulls, autoscaling, failover, or reproducible infrastructure.
- `self-improving-agent-loops`: Use when designing a system that should autonomously generate, evaluate, and refine its own candidate solutions (agents, prompts, configurations, experiments) in a loop — rather than hand-managing each iteration. The system does the search; the human owns the architecture and the final decision.
- `sim-zero-mode`: Use when building/testing an app or agent that depends on paid APIs or LLM calls and you must exercise plumbing/UI/harness without spend or real intelligence, for CI, demos, local dev. Activates on test without burning API budget, demo without live calls, or fakes/offline mode.
- `single-responsibility`: Use when a class, function, module, or file is hard to reason about. A unit you cannot describe in one sentence holds too many responsibilities; decompose it into single-responsibility units that collaborate through clear interfaces.
- `skill-curation`: Use when deciding whether and where a skill should exist, how to scope its audience, how to avoid duplicates, and whether it belongs public or internal. This is curation (scope, place, dedup, share), not how to write one.
- `skill-judge`: Use when reviewing or scoring a SKILL.md for design quality. Judge it by knowledge delta — what it teaches beyond what the model already knows — plus trigger clarity, scope, and progressive disclosure, and return specific fixes rather than a verdict.
- `small-focused-changes`: Use when planning or breaking down any change: a PR, a refactor, a feature, or a delegated unit of work. Bias toward small, single-concern changes with explicit dependencies and a clear revert plan.
- `source-history-decision-log`: Use before changing code with a history — especially fragile, recurring-issue, or high-stakes code. Mine the git/PR history as a decision log: learn why the code is the way it is and avoid repeating solved mistakes; reading history is how you iterate instead of re-deriving.
- `stacked-diff-discipline`: Use when splitting dependent work into reviewable PRs, continuing above an unmerged prerequisite, converting existing branches into a stack, or merging a GitHub stack together. Also use when serial PR admission or repeated rebases delay dependent work.
- `stakeholder-knowledge-projection`: Use when translating authoritative project knowledge into stakeholder-facing Google Docs, Sheets, dashboards, journey evidence, or human task lists. Preserves source authority, audience-specific detail, native collaboration structures, protected manual decisions, assignment consent, freshness, and sync auditability.
- `steelman-then-critique`: Use when critiquing a proposal, design, or argument. First state its strongest form — the best honest case for it — then critique that, so the critique actually lands instead of knocking down a weak version or rubber-stamping a flawed one.
- `structure-improves-agent-predictability`: Use when writing code an AI agent will later read and edit. Structure it so the next edit is obvious — typed boundaries, exhaustive matches, named dispatch, small surfaces — because well-structured code makes an agent predictable and ad-hoc code makes it guess.
- `table-driven-tests`: Use when one behavior should be checked against many input and output cases. Put cases in a named table and run the same assertion path.
- `technical-integrity`: Use on EVERY operator/principal request and on your own ideas — make the soundest engineering/judgment call and disagree with evidence when warranted; never appease, never manufacture disagreement. The bar is TRUTH, not agreement.
- `terraform-module-layout`: Use when creating, reviewing, or restructuring Terraform or OpenTofu modules. Enforces Google-recommended module file layout and cohesion-based module boundaries.
- `test-design`: Use when writing or reviewing tests: how to STRUCTURE and NAME them, what one test should cover, and when to split versus parameterize versus use soft assertions. Covers test structure and design, not the red-green-refactor workflow.
- `tooling-first-automation`: Use when a task can be performed through existing callable tooling, MCP servers, browser automation, CLI wrappers, or service APIs before writing bespoke scripts or ad hoc automation. Especially relevant for browser/UI automation, external-system actions, and repeated operational workflows.
- `trajectory-scoring`: Use when evaluating an agent run, reviewing fleet performance, designing trajectory telemetry, or grading the journey rather than only the final answer. Applies promise-and-progress scoring to each step without requiring a trained reward model.
- `typed-rewrite-migration`: Use when migrating an untyped or legacy core to a typed/rewritten one without a risky big-bang cutover. Strangle it incrementally behind a stable boundary, run old and new in parallel to prove equivalence, and cut over slice by slice while both stay green.
- `using-laneq`: Use when draining a laneq priority queue. Covers the pull loop, priority semantics, well-formed directives, and queue hygiene.
- `verified-secret-migration`: Use when moving a credential or secret into a secret manager without leaking it or destroying the source before byte-accurate readback verification.
- `verify-delegated-work`: Use when accepting, merging, or building on work produced by a sub-agent, delegated worker, or any process you did not run yourself. A worker's done, idle, or green-CI signal is a claim, not proof — independently verify the real artifact first.
- `verify-from-system-of-record`: Absence of visibility is not absence of the thing — verify state, identity, and existence against the system of record, not a partial or cached view.
- `verify-real-artifact`: Use when validating whether a send, deploy, workflow, document, trace, or product flow really landed or works. Focuses verification on the real artifact instead of logs or indirect proxies.
- `wiki-building`: Use when building or maintaining a durable LLM-compiled knowledge base from documents, transcripts, code, decisions, or other evidence. Preserves immutable sources, normative authority, claim provenance, contradiction state, staleness, and generated projections while the wiki compounds over time.
- `yield-on-wait`: Use when CI, deploys, image builds, infrastructure applies, certificates, queues, or other long-running waits would otherwise stall an agent. Requires a durable checkpoint before switching work.
<!-- END GENERATED SKILLS CATALOG -->

## Decision Docs

- `docs/code-style-foundation.md`: language-agnostic code-style baseline and
  current open-source toolchain bindings.

## Public Code Coverage

This public repository requires at least 90 percent statement and branch coverage
for repo-owned tooling code (`[tool.coverage.run] branch = true`). The coverage
gate (`--cov-fail-under=90`) applies to `tools/`, including the naming validators,
privacy and security scanners, Terraform module layout validator, and release gate
helpers. Repository-wide linting and formatting gates (`ruff check` and
`ruff format --check`) enforce quality across `tools/`, `tests/`, `scripts/`, and
`skills/`. Skill content correctness is enforced separately by `scripts/lint_skills.py`,
`scripts/privacy_scan.py`, and `scripts/security_scan.py`, ensuring markdown-heavy
documentation is not used to inflate the test coverage metric.

To execute the coverage gate locally, export a synchronized session identifier across
both commands, or invoke the automated wrapper script:

```bash
# Automated wrapper (generates a shared session ID and runs both commands):
python scripts/run_coverage_gate.py

# Or manually via two steps sharing one session ID:
export COVERAGE_SESSION_ID="local-run-$(date +%s)"
pytest --cov=tools --cov-branch --cov-report=term-missing --cov-report=json:coverage.json --cov-fail-under=90
python -m tests.test_coverage_threshold coverage.json
```

## Versioning

Consumers should pin this repository by semantic version tag, not by a raw
commit SHA. One version applies everywhere: the git tag decided by CI from
commit messages is the sole source of truth. Untagged commits on `main` and
pull requests stay at `0.0.0-dev`; nobody hand-types a version number. During
release, CI stamps the new tag version into `plugin.json`, `apm.yml`,
`.claude-plugin/marketplace.json`, and the built Agent Plugins 1.0.0 archive,
and tags that stamped release snapshot. CI fails if any manifest or generated
copy differs from its source.

What each semantic version increment means for skills:

- **Major (`!` or `BREAKING CHANGE:`):** removing or renaming a skill, or
  changing a skill script's inputs/CLI in an incompatible way.
- **Minor (`feat:`):** adding a new skill, adding a new ability to a skill, or
  **changing a skill's frontmatter `description:`** (because the description
  controls when agents trigger and use the skill).
- **Patch (`fix:`, `perf:`, `refactor:`):** wording clarifications in a skill
  body, bug fixes, and quote-only YAML escaping fixes that keep the parsed
  `description:` text unchanged.
- **1.0.0 milestone:** the first Agent Plugins 1.0.0 release verified on all
  target machines.

The release workflow validates all skills and generated copies, stamps and
tags the next `vX.Y.Z` release, and publishes the deterministic bundle and
checksums from `main`. Consumers should upgrade by changing the pinned tag in
a reviewable PR; a running agent must never install or modify its own skills.

## Public API Stability

Treat each skill directory name, frontmatter `name`, frontmatter `description`,
and script CLI as a public contract. Additions are cheap; removals, renames,
and trigger changes affect consumers that pin and invoke skills automatically.

- Incubate new workflows outside this public repository until the name,
  frontmatter, structure, and behavior are stable.
- Prefer adding a sharper new skill over publishing a thin slogan.
- Mark a skill deprecated in one minor release before removing or renaming it.
  The deprecation note must point to the replacement or explain that there is no
  replacement.
- Remove or rename a public skill only in a major release (`!` in the
  conventional-commit header or `BREAKING CHANGE` in the body).
- Treat any edit to a skill's parsed `description:` as at least a minor
  (`feat:`) release. Body-only wording fixes or quote-only YAML escaping edits
  with identical parsed descriptions qualify as patch (`fix:`) releases.
- Never silently remove, rename, or repurpose an existing skill.

CI enforces these bump rules with `scripts/public_api_stability.py` and
`scripts/validate_pr_title.py`, and verifies generated copies (manifests,
duplicated skill scripts, and the `README.md` catalog) via
`tools/validate_marketplace.py` (run `python scripts/sync_generated_copies.py --check`
or `--write` locally).

## Public-Safety Rule

Everything in this repository must be safe for a public internet audience.
Do not add customer names, product-specific project names, non-public
hostnames, local filesystem paths, IP addresses, credentials, tokens,
subscription or billing details, or any organization-specific operating model.

The scanner blocks public-safety leaks, including:

- organization-specific product, agent, vendor, customer, and person names
- non-public process/tool terms and operational file paths
- localhost identities and non-public service hostnames
- common credential, token, private-key, secret-manager, and `pass` patterns

CI enforces this with:

- `scripts/privacy_scan.py`: blocks known private names and secret/path
  patterns.
- `scripts/test_privacy_scan.py`: proves representative private-boundary leaks
  fail the scanner.
- `scripts/security_scan.py`: blocks malicious-instruction and prompt-injection
  patterns.
- `scripts/test_security_scan.py`: proves injection and safety patterns
  fail the scanner.
- `scripts/public_api_stability.py`: blocks removals or renames unless the
  release is explicitly marked breaking.
- `scripts/lint_skills.py`: validates every `SKILL.md` has required
  frontmatter and concise metadata.

## License And Attribution

This repository is MIT licensed. Some practices are inspired by common
industry patterns and public skill libraries. If a future skill adapts content
from another project, preserve that project's license and attribution in the
same change.

## Install as an Agent Plugins 1.0.0 plugin

This repository publishes **skills only** in the open
[Agent Plugins 1.0.0](https://agent-plugins.org/) format (`plugin.json` +
`skills/`), with `.claude-plugin/marketplace.json` as a catalog index. Each
GitHub release attaches a deterministic Agent Plugins 1.0.0 `.zip` bundle
built with pinned Microsoft APM (`v1.0.2`) plus archive and content-list
SHA-256 checksums.

- **Claude Code:** `/plugin install selamy-agent-skills --marketplace selamy-labs/agent-skills#v0.83.2`
- **Codex CLI:** `codex plugin marketplace add selamy-labs/agent-skills --ref v0.83.2` then `codex plugin add selamy-agent-skills@selamy-labs`
- **Antigravity:** `agy plugin install ./selamy-agent-skills-0.83.2`
- **Gemini CLI:** `gemini skills install ./selamy-agent-skills-0.83.2/skills --scope user`

Pin workloads to a release tag (`v0.83.2`, or another `vX.Y.Z` tag) rather than a
moving branch. The marketplace index temporarily keeps a deprecated skills-only
compatibility alias (`selamy-skills@selamy-labs`) sharing the same `skills/`
root for existing Claude Code consumers; it is scheduled for removal in `v1.0.0`
(no earlier than `2027-03-31`). See `docs/INSTALL.md` for checksum verification,
migration notes, and pinned configuration.

## Install with the skills CLI (any agent)

For cross-agent or ad-hoc installs, the [`skills`](https://github.com/vercel-labs/skills)
CLI installs straight from this monorepo, no per-skill repo needed:

```bash
npx skills add selamy-labs/agent-skills#v0.83.2            # add all skills
npx skills add selamy-labs/agent-skills#v0.83.2 --list     # enumerate available skills
npx skills add selamy-labs/agent-skills#v0.83.2 --skill <name>   # add a single skill
```

It works across agents that read `SKILL.md` (Claude Code, Codex, and others).
Every command above pins release tag `v0.83.2` (`selamy-labs/agent-skills#v0.83.2`)
for reproducible installs; replace `v0.83.2` with another release tag when
upgrading. The marketplace plugin above is the reproducible, pinned channel for
the fleet; this CLI is the one-command path for everyone else. Same monorepo,
two channels.

Publishing a release does not update existing pinned installations. Upgrade
the consumer's marketplace/source manifest tag and expected commit together,
run its normal installer, and verify the resolved `SKILL.md` revision. Ongoing
agent sessions may need to explicitly reload the changed skills. For native
GitHub stack commands, consume the official
[`github/gh-stack` agent skill](https://github.com/github/gh-stack/tree/main/skills/gh-stack)
alongside this catalog's workflow guidance; it is maintained upstream.
