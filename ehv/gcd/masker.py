"""
Grammar-Constrained Decoding (GCD): Logits Masker
v2 Primary Enforcement Path — replaces ASEL

Two APIs:
  mask_logits / LogitsMasker.mask   prefix-based: replays the prefix from the
                                    start state on every call (O(|prefix|)).
  IncrementalMasker                 stateful: advance() one token per decoding
                                    step, mask() against the current state
                                    (O(out-degree) to find the allowed set).
"""

from typing import Dict, List
from .dfa import DFA, DEAD_STATE

NEG_INF = -float("inf")


def _apply_mask(logits: Dict[str, float], allowed) -> Dict[str, float]:
    return {t: (v if t in allowed else NEG_INF) for t, v in logits.items()}


class LogitsMasker:
    """
    LogitsMasker handles token-level logits masking against a compiled DFA.
    """
    def __init__(self, dfa: DFA):
        self.dfa = dfa

    def mask(self, logits: Dict[str, float], prefix: List[str]) -> Dict[str, float]:
        """
        Masks the given logits based on the token prefix and the DFA.
        Sets illegal transition tokens to -inf.
        """
        return mask_logits(logits, prefix, self.dfa)

    def incremental(self) -> "IncrementalMasker":
        """Returns a stateful masker positioned at the DFA start state."""
        return IncrementalMasker(self.dfa)


class IncrementalMasker:
    """
    Stateful per-sequence masker: call mask() to restrict the next token,
    then advance(token) with the token actually emitted. Once a token outside
    the grammar is advanced, the masker is dead and masks every token
    (fail closed).
    """
    def __init__(self, dfa: DFA):
        self.dfa = dfa
        self.state = dfa.start

    def reset(self) -> None:
        self.state = self.dfa.start

    def allowed(self) -> set:
        return self.dfa.allowed_tokens(self.state)

    def mask(self, logits: Dict[str, float]) -> Dict[str, float]:
        return _apply_mask(logits, self.dfa.out_edges(self.state))

    def advance(self, token: str) -> bool:
        """Consumes `token`; returns False (and goes dead) if it is illegal."""
        self.state = self.dfa.transition(self.state, token)
        return self.state != DEAD_STATE

    def is_dead(self) -> bool:
        return self.state == DEAD_STATE

    def is_complete(self) -> bool:
        """True iff the tokens advanced so far form a complete sentence."""
        return self.dfa.is_accepting(self.state)


def mask_logits(logits: Dict[str, float], prefix: List[str], dfa: DFA) -> Dict[str, float]:
    """
    Masks the given logits dictionary to set non-allowed token values to -inf.
    """
    state = dfa.start
    for t in prefix:
        state = dfa.transition(state, t)
        if state == DEAD_STATE:
            # If state is dead/invalid, all tokens are blocked (set to -inf)
            return {token: NEG_INF for token in logits}
    return _apply_mask(logits, dfa.out_edges(state))
