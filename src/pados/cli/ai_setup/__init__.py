# SPDX-License-Identifier: AGPL-3.0-only
"""``pados ai setup``: turning on AI with numbered choices, for a person who does not know the single commands.

It decides nothing new. It calls the functions of ``pados model measure``, ``register`` and ``authorize`` and of the
provider setup in their order, finds the ids, folders and digests itself, and asks the person before each change. An
authorization needs a person at a real terminal who types ``yes``; there is no option that answers for them.
"""
