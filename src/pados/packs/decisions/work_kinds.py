# SPDX-License-Identifier: AGPL-3.0-only
"""The algorithms that a person can use from the web.

DANP, the Choquet integral and ROV are contracts without an implementation (``pados.packs.algorithms.registry``), so they are not offered.
"""
from pados.packs.decisions import dematel, drsa, fcm

WORK_KINDS = (dematel.KIND, drsa.KIND, fcm.KIND)
