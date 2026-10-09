# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately to the maintainer through the repository owner's GitHub profile
([`Darshil-yup`](https://github.com/Darshil-yup)) — use GitHub's *Report a vulnerability* option on this repository if it is
enabled, otherwise a direct private message. Include:

- what you found and where (file, endpoint, or screen),
- the steps to reproduce it, and
- what an attacker could do with it.

You can expect an acknowledgement, a short assessment, and — for a confirmed issue — a fix scheduled according to its
severity. Please allow time for the fix to reach client installations (it ships as an update package) before disclosing publicly.

## Scope

This repository contains the Access Hub service, the worker app, the timesheet module and the Windows installer.
It is designed for deployment on a **trusted private network**, not the public internet. Reports that depend on exposing
the Hub directly to the internet are in scope as hardening feedback, but are not treated as vulnerabilities in the supported deployment.

## Supported versions

Only the most recent release receives fixes. Clients are moved forward with a `.hubpkg` update module or the full installer.

## What is already documented

The system's security design, threat model, known gaps with severities, secrets handling and a go-live hardening
checklist are in [`docs/security/SECURITY.md`](docs/security/SECURITY.md). Please check it first: a known gap listed
there is already tracked in [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Secrets in this repository

No credentials, databases or client data should ever be committed. `.env`, `*.db`, `production/`, `dist/` and `build/` are
ignored. If you find a secret in the history, report it privately as above so it can be rotated, not just deleted.
