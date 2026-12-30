"""JoUReady deterministic review CLI for the Noor thread (001 W4/W5, 003 FR-304).

New code written for the suite (001 plan.md: ``jr_cli``). It runs deterministic checks only
(no model, no network), reads files only inside an allowed root, and emits
``noor.review-report/v1`` (proposed), ``noor.seal/v1`` and ``noor.gap-proposal/v1``.
"""
