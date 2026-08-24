# Architecture Decision Records

An ADR records **one decision, the context that forced it, and what it costs**.
It is written when the decision is made and never edited afterwards. If the
decision changes later, write a new ADR that supersedes the old one and leave
the original in place -- the value of the archive is that it preserves reasoning
that has since been overturned, including the reasoning that turned out wrong.

## When to write one

Write an ADR for anything a future contributor would otherwise have to
reverse-engineer from the code and guess at:

- a choice between two credible alternatives (ThetaData vs. a vendor with a
  hosted API; LightGBM vs. a linear model)
- a constraint accepted deliberately (Decimal-only money; `src/` never imports
  `research/`)
- anything about leakage, look-ahead, or point-in-time correctness -- these
  decisions are invisible in the code and catastrophic to get wrong
- anything that changes the risk surface (sizing rules, halt conditions,
  order-type policy)

Do **not** write one for routine implementation choices that the code already
states plainly.

## Naming

    docs/adr/NNNN-short-kebab-case-title.md

`NNNN` is a zero-padded sequence number, never reused. Example:
`0007-delta-targeted-strike-selection.md`.

## Template

```markdown
# NNNN. Short title in the imperative

- **Status:** proposed | accepted | superseded by [ADR-NNNN](NNNN-....md)
- **Date:** YYYY-MM-DD

## Context

What forced this decision. The constraints, the data, what we tried or
measured. Written so it is intelligible without reading the diff.

## Decision

What we are doing, stated plainly and actively: "We select strikes by delta
target, never by fixed strike distance."

## Consequences

What this makes easy, what it makes hard, and what we are giving up. Include
the consequences we dislike -- an ADR listing only benefits is a advertisement,
not a record.

## Alternatives considered

Each rejected option and the specific reason it lost.
```

## Status lifecycle

`proposed` -> `accepted` -> (later) `superseded by ADR-NNNN`.

A superseded ADR keeps its original text unchanged; only the status line is
updated to point at its replacement.
