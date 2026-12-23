# SPDX-License-Identifier: AGPL-3.0-only
"""Project knowledge: documents a person adds to a project, with versions, evidence, search and relationships.

One canonical document is stored once; each project holds its own association with it (title, tags, notes,
classification, versions it imported). Everything a caller reads is reached through the association of the asking
project, so no answer can reveal that another project holds the same file. This package is a product service: it
grants no authority, accepts no result and never treats model output or a proposed relationship as a fact.
"""
