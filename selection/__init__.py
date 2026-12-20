"""Eligibility-gated selection over caller-supplied evidence."""

from .pareto import Candidate, Objective, SelectionResult, select

__all__ = ["Candidate", "Objective", "SelectionResult", "select"]
