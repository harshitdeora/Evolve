"""Static, unverified optimization candidates; execution is always external."""

from .strategies import Candidate, generate_candidates

__all__ = ["Candidate", "generate_candidates"]
