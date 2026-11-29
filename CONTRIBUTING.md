# Contributing

This repository is the Chicago BiFold Access Hub: the Hub service, the worker app, the timesheet module and the Windows installer.
The full guide is [`docs/engineering/DEVELOPMENT-GUIDE.md`](docs/engineering/DEVELOPMENT-GUIDE.md); this page is the short version.

## Before you start

1. Read [`docs/architecture/ARCHITECTURE.md`](docs/architecture/ARCHITECTURE.md) and skim the [decision records](docs/architecture/adr/README.md).
2. Set up a virtual environment and a **copy** of the Access database (see the guide §2). Never point development or tests at the client's live database.

## The loop

1. Branch from `refactor/access-gateway`.
2. Write a failing test, then the change.
3. Run the default suite: `cd access-hub && python -m pytest -q` (plus `python -m pytest Timesheet/tests -q` if you touched the timesheet).
4. If you added, removed or re-secured a route: `python access-hub/tools/gen_api_reference.py` and commit the result.
5. Commit with a conventional message (`feat(scope):`, `fix(scope):`, `docs:` …). Explain *why* in the body.
6. Open a pull request. Describe what changed, how you tested it, and anything the reviewer should check on a real Access copy.

## Ground rules

- **Access is the system of record.** Do not add a second place where people maintain business data; make the Hub follow Access.
- **Fail closed at gates, fail soft at edges.** Auth and validation reject; notifications, verification and write-through never break the caller.
- **Never commit** `.env`, `*.db`, `*.accdb`, `production/`, `dist/`, `build/`, credentials, or client data.
- **Schema changes to Access** are additive, idempotent, numbered migrations, applied to the dev copy first.
- **Security issues:** report privately — see [`SECURITY.md`](SECURITY.md).

## Definition of done

See [`docs/engineering/TESTING-STRATEGY.md`](docs/engineering/TESTING-STRATEGY.md#7-definition-of-done-for-a-change).
