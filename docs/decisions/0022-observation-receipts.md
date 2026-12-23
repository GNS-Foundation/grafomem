# 0022 — Observation receipts: the signer signs what another system observed, and says so

**Status:** proposed 2026-12-15, built on the branch that introduces this record, pending the
operator's review. · **Relates to:** [0016](0016-erasure-certificates-are-factual.md),
[0020](0020-erasure-signer-is-not-the-caller.md), [0021](0021-receipts-say-what-the-signer-observed.md).
Trigger: a gateway control plane now records a governance state (a credential provisioned, rotated
or revoked) only after it has observed the gateway behave that way, and states how it observed it
(`connector`, `admin-api` or `data-plane`). Its audit log is append-only but not signed, and it is
written by the same process that makes the claim.

## Question

The same method as 0016 and 0021 ("declared is not behaviour") now runs outside GRAFOMEM. Can the
ledger signer give those observations the properties GRAFOMEM's erasure receipts have (signed,
hash-chained, held by a process the observer does not control) without claiming more than it
knows? The signer cannot see the gateway, so any receipt it issues attests the observer's claim.
0021's lesson is that a receipt must say that inside its signature, not in an annotation.

## Decision

### A. One new endpoint, off by default

`POST /v1/sign/observation {subject, state, level, evidence, observer, observed_at?, ref?, caller?}`
on the existing signer, enabled by `GRAFOMEM_SIGNER_OBSERVATIONS=1` (`LedgerSigner(observations=True)`);
otherwise 404, and `/v1/sign/health` reports `observations: false`. Off by default so an erasure
signer's log never contains anything but erasure receipts; the recommended set-up is a separate
signer deployment (own key, own log, own token) for observations (0020 F2: one key per deployment).

### B. It is a receipt v2, so every existing verifier works unchanged

| Receipt field | Holds |
| --- | --- |
| `scope` | `subject`: an opaque id the observer chooses (e.g. `subscription:<uuid>`) |
| `before` | `evidence-sha256:<hex>`, the signer's sha256 over canonical JSON of `evidence` |
| `after` | `state`: the state the observer recorded (`ACTIVE`, `REVOKED`, `revoke-unverified`, …) |
| `basis` (signed) | `before=caller;scope=caller;after=caller;key=none;kind=observation;level=<level>;observer=<observer>[;observed_at=<instant>]` |

`verify_entries` and the adapter's `verify_log` verify these entries as they are, chained with any
other receipt. `observation_matches(receipt, evidence)` recomputes the digest so anyone holding the
evidence can check it is what was signed. Changing the level (say `admin-api` to `data-plane`) breaks
the signature.

### C. The signer keeps the digest, not the evidence

The evidence stays with the observer (its audit row); the signer stores only the digest, plus the
`ref` annotation pointing back to that row. Evidence is capped at 64 KiB. Observers must not put
credentials in it; the signer cannot check that, and keeping only the digest limits the damage if
one does.

### D. Field validation exists to stop basis forgery

`level` and `observer` match `^[a-z0-9][a-z0-9.-]{0,63}$`, `state` matches
`^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$`, `observed_at` is an ISO-8601 instant, and `subject` is at most
256 characters without `|`. None of them can carry `;`, `=` or `|`, so an observer cannot smuggle
`level=signer` or a second `kind` into the signed basis.

### Not chosen now: the signer observing the gateway itself

The 0021 move would be for the signer to run its own check (for example, the gateway answering 401 to
the revoked credential). That needs the credential or gateway admin rights inside the signer, which
widens what the signer must be trusted with. Revisit if a design partner needs `level` checked by
the signer; until then every observation receipt says `caller`.

## What this buys, stated once

*An observation receipt proves that a named observer reported this state, at this level, over this
evidence, no later than the receipt's timestamp, and that nobody (including the observer) has
altered or removed the report since without it showing.* It does not prove the observation was true:
the signer saw none of it, and the receipt says so. Tamper-evident, never tamper-proof; not
production-ready.

## Consequences

- `tests/test_observation_receipts.py`: off by default (404, nothing logged), bearer token required,
  the basis and mapping above, digest check and an edited evidence caught, a raised level breaking the
  signature, chain and restart, basis-forging fields refused (422, nothing logged), oversized
  evidence refused, entries verifying under the adapter's `verify_log`.
- An observer integration (a client that posts its audit events here) lives with the observer, off
  by default there too, so the observer works without GRAFOMEM.
- No change to erasure receipts, the claim endpoint or the store-observing endpoints.
