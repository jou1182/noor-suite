"""Radar → NMIS bridge (001 W1): read a radar SQLite *copy* and write ``noor.tender-candidate/v1``.

The radar app (Etimad monitoring) stays in its own repository; this bridge only reads the
``tenders`` table of a database copy it is given, never the live file, and never logs in,
downloads or buys anything (principle VII). In this edition the contract carries
``synthetic: true``, so the bridge refuses a database not marked synthetic (see
``radar_bridge.synthetic``); real tenders wait for the personal edition (proposal 3.1.0).
"""
