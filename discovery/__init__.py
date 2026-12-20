"""Bounded, static-only Python candidate discovery.

Inputs are caller-supplied snapshots, not filesystem paths to open. Scores are
heuristic prioritization signals, not timing, memory or performance evidence.
"""

from .ranking import Candidate, DiscoveryResult, Limits, rank_sources

__all__ = ["Candidate", "DiscoveryResult", "Limits", "rank_sources"]
