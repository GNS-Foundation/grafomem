# Changelog

All notable changes to `openai-agents-grafomem` are documented here.

## [Unreleased]

### Changed
- The package metadata declares the licence as an SPDX expression (`License-Expression: Apache-2.0`).
  Building from source needs `setuptools` ≥ 77.0.3.

## [0.1.0] — 2027-01-01

First version (ADR-0024). Requires `grafomem` ≥ 0.8.0 and `openai-agents` ≥ 0.30.

- `GrafomemSession` wraps `SQLiteSession`, or `SQLAlchemySession` on PostgreSQL or SQLite, and adds
  `erase()`: delete the session's items, check that they are gone, return a signed receipt.
