---
name: prd-reliability-standard
description: "Use when writing or reviewing a PRD, product specification, or technical design document. Requires a concrete reliability section in every PRD (target, failure modes, graceful degradation, self-recovery, and operator notification) and a point-by-point answer in every design."
---

# PRD and Design Reliability Standard

Resilience is a product requirement before it is an implementation detail. Every
PRD or product specification must include a dedicated **Reliability** section
(inside Non-Functional Requirements), and every corresponding technical design
or implementation plan must answer each point with concrete mechanisms and
checks.

## The Five Required PRD Points

Every PRD reliability section must state all five items in measurable, testable
terms:

1. **Reliability target:** A measurable availability, correctness, or freshness
   target with a time window and explicit error budget (or an explicit
   offline/local target), plus which components must fail independently so one
   broken dependency does not take down healthy paths.
2. **What can fail:** Concrete failure classes relevant to the system —
   upstream feeds or APIs, backend/service outages, network loss, power loss or
   host restarts, process crashes/freezes, bad or oversized data/snapshots,
   storage failures, and quota or spend-cap pauses.
3. **Graceful degradation (smaller useful mode):** Exactly what the user or
   caller sees and can still do while each failure lasts. State how freshness
   or partial failure is labeled honestly (never display stale or cached state
   as live) and what is withheld when unsafe.
4. **Autonomous self-recovery:** How the system heals without manual
   intervention once the fault clears — bounded backoff, automatic reconnect,
   crash/watchdog restart, atomic snapshot or state preservation so bad input
   cannot overwrite last known-good state, rollback path, and explicit RTO/RPO
   bounds.
5. **Who is told:** The responsible owner or role, notification channel,
   duration or severity threshold before interrupting a human, and quiet-hours
   or tiering rules so recovered transients do not page while persistent
   failures are never silent.

For tiny projects, one plain sentence per point is enough.

## Design Point-by-Point Traceability

Each technical design or implementation plan must answer **every** PRD
reliability point — not copy the PRD prose:

- **Map each failure row to a concrete mechanism:** timeouts, retries with
  bounded backoff, circuit breakers, isolated failure domains, cached/offline
  fallbacks, durable checkpoints, watchdogs, spend/quota guards, alert rules,
  and rollback commands.
- **Attach a concrete check to each row:** fault-injection test, kill-mid-work
  recovery test, corrupt-input rejection test, alert drill, or rollback test.
- **Separate design/offline tests from live proof:** a unit test or IaC plan
  proves local logic or declared config, not live recovery or alert delivery;
  compose with `evidence-claim-boundaries`.
- **Make gaps explicit:** if a point is deferred or awaits an owner decision
  (such as alert routing or spend-cap behavior), record it as an open question
  or time-bounded waiver with a safe default rather than leaving it blank.

## Review Gate (Before Implementation)

Before approving a PRD + design pair for build:

- [ ] The PRD contains a numbered Reliability requirement covering all five
  points (target, failure modes, degraded mode, self-recovery, who is told).
- [ ] Every target and threshold has a number, window, or explicit bound (no
  bare slogans like "highly available").
- [ ] Every failure mode names its degraded user-visible state and honest
  staleness/error label.
- [ ] Recovery specifies automatic behavior, state protection, and RTO/RPO.
- [ ] Alerting names a real owner, channel, and persistence threshold, avoiding
  pages on self-recovered transients (compose with
  `criticality-tiered-reporting`).
- [ ] The design answers each PRD reliability point with a mechanism and a
  named verification check.

## Anti-Patterns

- **"99.9% uptime" with no failure modes, degraded UI, or error budget:** a
  number without failure behavior is decoration.
- **Deferring resilience to "hardening later":** failure domains, honest
  staleness labels, and durable checkpoints shape the initial architecture.
- **Silent failure or noisy paging:** dropping persistent outages silently hides
  broken systems; paging on every transient retry trains owners to mute alerts.
- **Restating the PRD in the design:** repeating "the system will recover
  automatically" without specifying backoff bounds, watchdog restart, or
  checkpoint replay fails traceability.
- **Equating offline tests with live recovery proof:** keep CI fault-injection
  separate from live failover and alert-delivery drills.

## Composes With

- `criticality-tiered-reporting`: alert severity tiers and noise suppression.
- `restart-resilience`: resuming in-flight, queued, and scheduled work after
  abrupt crashes.
- `graceful-shutdown-stateful-agents`: draining cleanly on `SIGTERM` and
  surviving `SIGKILL`.
- `instrumented-service-scaffold`: telemetry, runtime flags, and release
  controls from the first commit.
- `evidence-claim-boundaries`: keeping offline/CI proof separate from live
  runtime or alerting claims.
