# Documentation

Documentation for the **Chicago BiFold Access Hub**: an offline-tolerant gateway that puts phones, a timesheet and an operations console in front
of a shared Microsoft Access database. Start with the [root README](../README.md) for the one-page overview, then use this index.

| | |
|---|---|
| **Last verified against the code** | 2026-10-09, branch `refactor/access-gateway` |
| **Convention** | Each document states its own status and date. Generated documents say so at the top and must not be hand-edited. |

## Read by audience

| You are… | Start here | Then |
|---|---|---|
| **New engineer** | [Architecture](architecture/ARCHITECTURE.md) | [Development guide](engineering/DEVELOPMENT-GUIDE.md) · [Data architecture](architecture/DATA-ARCHITECTURE.md) · [Decision records](architecture/adr/README.md) · [Glossary](GLOSSARY.md) |
| **Operating a client site** | [Runbook](RUNBOOK.md) | [Monitoring](operations/MONITORING-AND-ALERTING.md) · [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) · [Network setup](NETWORK_SETUP.md) · [Configuration](operations/CONFIGURATION-REFERENCE.md) |
| **Installing or releasing** | [Deployment and release](release/DEPLOYMENT-AND-RELEASE.md) | [Client install guide](../deploy/installer/CLIENT-INSTALL.md) · [Installer README](../deploy/installer/README.md) · [Database upgrade](../deploy/installer/DATABASE-UPGRADE.md) · [Required Access changes](CLIENT_DATABASE_CHANGES.md) |
| **Reviewing security** | [Security](security/SECURITY.md) | [API reference](api/API-REFERENCE.md) · [ADR-0005](architecture/adr/0005-stateless-signed-tokens-for-sessions.md), [0006](architecture/adr/0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md), [0010](architecture/adr/0010-staged-enforcement-of-worker-auth.md) |
| **Testing a change** | [Testing strategy](engineering/TESTING-STRATEGY.md) | [Manual test plan](MANUAL-TEST-PLAN.md) |
| **Deciding what to do next** | [Roadmap and technical debt](ROADMAP.md) | [Changelog](../CHANGELOG.md) |
| **An executive or the owner** | [Business and risk analysis](BUSINESS-ANALYSIS.md) *(2026-09 snapshot)* | [Roadmap](ROADMAP.md) §5 — the strategic questions |

## The set

### Current — maintained against the code

| Document | Covers |
|---|---|
| [architecture/ARCHITECTURE.md](architecture/ARCHITECTURE.md) | Goals, constraints, C4 context/container/component views, runtime views, deployment view, cross-cutting concepts, quality scenarios, stack |
| [architecture/DATA-ARCHITECTURE.md](architecture/DATA-ARCHITECTURE.md) | Data stores, flows, Access tables touched, SQLite schemas, consistency model, retention |
| [architecture/adr/](architecture/adr/README.md) | 12 architecture decision records with context, consequences and alternatives |
| [api/API-REFERENCE.md](api/API-REFERENCE.md) | **Generated.** Every endpoint, its auth class, and the list of unauthenticated routes |
| [security/SECURITY.md](security/SECURITY.md) | Security posture, controls, STRIDE threat model, secrets, **known gaps (S-0…S-16)**, hardening checklist, incident response |
| [operations/CONFIGURATION-REFERENCE.md](operations/CONFIGURATION-REFERENCE.md) | Every environment variable and runtime setting, with code and installed defaults |
| [operations/MONITORING-AND-ALERTING.md](operations/MONITORING-AND-ALERTING.md) | `/health` semantics, signals, proposed SLIs, alerts that exist and that are missing |
| [operations/BACKUP-AND-DISASTER-RECOVERY.md](operations/BACKUP-AND-DISASTER-RECOVERY.md) | What must survive, backup limits, proposed RPO/RTO, recovery procedures |
| [release/DEPLOYMENT-AND-RELEASE.md](release/DEPLOYMENT-AND-RELEASE.md) | Artefacts, versioning, release flow, smoke test, updates, rollback, checklist |
| [engineering/DEVELOPMENT-GUIDE.md](engineering/DEVELOPMENT-GUIDE.md) | Setup, conventions, how to add endpoints/types/migrations/settings, domain rules |
| [engineering/TESTING-STRATEGY.md](engineering/TESTING-STRATEGY.md) | Pyramid, suites and measured results, isolation guarantees, gaps, definition of done |
| [ROADMAP.md](ROADMAP.md) | Prioritised work items R-0…R-25, technical-debt register, strategic questions |
| [GLOSSARY.md](GLOSSARY.md) | Business and technical vocabulary |
| [RUNBOOK.md](RUNBOOK.md) | Day-to-day operation and playbooks |
| [NETWORK_SETUP.md](NETWORK_SETUP.md) | Hub PC, shares, firewall, office PCs, email network needs |
| [CLIENT_DATABASE_CHANGES.md](CLIENT_DATABASE_CHANGES.md) | The additive changes the Hub requires in the client's Access file |

### Historical — kept for the reasoning, not as current truth

| Document | Date | Status |
|---|---|---|
| [BUSINESS-ANALYSIS.md](BUSINESS-ANALYSIS.md) | 2026-09-06 | Accurate in its verdict (one process on one PC is the weak point); predates unified login, timesheet write-through, email and the installer. |
| [DEPLOY-READINESS.md](DEPLOY-READINESS.md) | 2026-09-05 | Gap list for the first cutover; most blockers it names are resolved. |
| [REFACTOR-PLAN.md](REFACTOR-PLAN.md) | 2026-09 | The rebuild plan, phases 0–5. Complete. Its Postgres-mirror preference was not implemented ([ADR-0003](architecture/adr/0003-local-read-mirror-in-sqlite.md)). |
| [MANUAL-TEST-PLAN.md](MANUAL-TEST-PLAN.md) | 2026-09-06 | Still useful for the core transactions; **needs refresh** for newer features ([Roadmap R-14](ROADMAP.md)). Refers to an older dev-database path. |
| [EMAIL-INTEGRATION-PLAN.md](EMAIL-INTEGRATION-PLAN.md) | 2026-10-05 | Marked *proposed*; the work shipped in `c7df744`. Decisions are in [ADR-0009](architecture/adr/0009-durable-email-outbox-and-fail-soft-notifications.md). |
| [INQUIRY-MODULE-PROBLEM-DEFINITION.md](INQUIRY-MODULE-PROBLEM-DEFINITION.md) | 2026-10-07 | Marked *draft*; the first inquiry module has shipped. Open questions in its §10 may still be live. |
| [superpowers/specs, plans](superpowers/) | 2026-09-06 / 09-19 | Design specs and implementation plans for one-port deploy and `.hubpkg` modules. Rationale is summarised in ADR-0007 and ADR-0008. |
| [design/](design/) | 2026-09 | Mockups and a code-only UI review (2026-09-22). |

## Where each component documents itself

| Component | README |
|---|---|
| Hub service | [access-hub/README.md](../access-hub/README.md) |
| Timesheet module | [Timesheet/README.md](../Timesheet/README.md) |
| Worker app | [inventory/README.md](../inventory/README.md), [inventory/ARCHITECTURE.md](../inventory/ARCHITECTURE.md) *(describes the retired Sheets design)* |
| Installer and updater | [deploy/installer/README.md](../deploy/installer/README.md) |

## Maintaining these documents

- **Every claim should be checkable.** Cite the file, test, or commit. Say "not verified" when it is not.
- **Generated files:** run `python access-hub/tools/gen_api_reference.py` after any route change; `--check` is CI-ready.
- **When to update what:** a new setting → [Configuration](operations/CONFIGURATION-REFERENCE.md); a new endpoint or auth change → regenerate the API reference and re-read [Security](security/SECURITY.md); a design decision → a new ADR (never edit an accepted one's decision); a release → [Changelog](../CHANGELOG.md); a found gap → [Roadmap](ROADMAP.md).
- **Date and verify** the status block at the top of a document whenever you rewrite it.
