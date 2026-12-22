# SPDX-License-Identifier: AGPL-3.0-only
"""Exclusive Inference Mode: give one large local model this machine for a while, then put everything back.

It is a resource manager, not an authority. Starting a model here does not register, admit or route it, and its output
stays model output. Only programs the operator listed by full path are paused; nothing is ever terminated except the
model server this mode started itself. See ``docs/local-intelligence/EXCLUSIVE_INFERENCE_MODE.md``.
"""
