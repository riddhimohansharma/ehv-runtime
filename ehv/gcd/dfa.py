"""
Grammar-Constrained Decoding: Deterministic Finite Automaton (DFA)

Implements the DFA engine described in the EHV v2 paper (Appendix A).
Compiles policy-constrained action grammars into a DFA, then provides
token-level allowed-set queries (O(out-degree) per state, via a per-state
transition index) for logits masking.

Architecture Note:
    This is a *pattern demonstration* against a synthetic vocabulary.
    It does not hook into a real LLM tokenizer. Production deployment
    would map subword tokens to DFA transitions via an adapter layer.
"""

from __future__ import annotations
from dataclasses import dataclass, field


# Sentinel for invalid/dead state
DEAD_STATE = "__DEAD__"


@dataclass
class DFA:
    """
    A Deterministic Finite Automaton for grammar-constrained token generation.

    Attributes:
        states: Set of state names.
        alphabet: Set of valid tokens (vocabulary subset).
        transitions: Mapping of (state, token) → next_state.
        start: The initial state.
        accept: Set of accepting (terminal) states.
    """
    states: set[str]
    alphabet: set[str]
    transitions: dict[tuple[str, str], str]
    start: str
    accept: set[str]
    # Per-state index: state -> {token: next_state}. Derived from
    # `transitions`; rebuilt if `transitions` is replaced or resized, or on
    # invalidate_index(). Edges read from it are re-validated against
    # `transitions`, so an in-place edit can only make the index stricter
    # (removed/redirected edges are never allowed); call invalidate_index()
    # after adding edges in place.
    _out: dict[str, dict[str, str]] = field(
        default_factory=dict, init=False, repr=False, compare=False)
    _out_src: tuple = field(default=(None, -1), init=False, repr=False,
                            compare=False)

    def _index(self) -> dict[str, dict[str, str]]:
        src = (id(self.transitions), len(self.transitions))
        if self._out_src != src:
            out: dict[str, dict[str, str]] = {}
            for (state, token), nxt in self.transitions.items():
                if nxt != DEAD_STATE:
                    out.setdefault(state, {})[token] = nxt
            self._out, self._out_src = out, src
        return self._out

    def invalidate_index(self) -> None:
        self._out_src = (None, -1)

    def transition(self, state: str, token: str) -> str:
        """
        Returns the next state for a given (state, token) pair.
        Returns DEAD_STATE if no valid transition exists.
        """
        if state == DEAD_STATE:
            return DEAD_STATE
        return self.transitions.get((state, token), DEAD_STATE)

    def out_edges(self, state: str) -> dict[str, str]:
        """{token: next_state} for `state`. O(out-degree)."""
        if state == DEAD_STATE:
            return {}
        t = self.transitions
        return {tok: nxt for tok, nxt in self._index().get(state, {}).items()
                if t.get((state, tok)) == nxt}

    def allowed_tokens(self, state: str) -> set[str]:
        """
        Returns the set of tokens that have valid transitions from the
        given state. This is the core query used by the logits masker.

        O(out-degree of state), via the per-state transition index.
        """
        return set(self.out_edges(state))

    def is_accepting(self, state: str) -> bool:
        """Returns True if the state is an accepting (terminal) state."""
        return state in self.accept

    def trace(self, tokens: list[str]) -> list[str]:
        """
        Traces a token sequence through the DFA, returning the full
        state path. Useful for debugging and GBOM logging.
        """
        path = [self.start]
        state = self.start
        for token in tokens:
            state = self.transition(state, token)
            path.append(state)
        return path

    def accepts(self, tokens: list[str]) -> bool:
        """Returns True if the token sequence reaches an accepting state."""
        state = self.start
        for token in tokens:
            state = self.transition(state, token)
            if state == DEAD_STATE:
                return False
        return self.is_accepting(state)


@dataclass
class GrammarRule:
    """A simple production rule: nonterminal → sequence of symbols."""
    nonterminal: str
    production: list[str]


def build_dfa_from_rules(
    rules: list[GrammarRule],
    start_symbol: str = "S"
) -> DFA:
    """
    Builds a prefix-tree (trie) DFA from a list of grammar rules.

    Each rule A → t1 t2 ... tn is a finite terminal string. Every distinct
    prefix (A, t1..ti) gets its own state, so the DFA's language from A is
    exactly the union of A's productions: no state is shared between two
    rules after they diverge (sharing states by position, as an earlier
    version did, over-generates, e.g. `pay internal csv` from the rules
    `pay acme 100` and `export internal csv`). The state reached after the
    last terminal of a rule is accepting; it may also have outgoing edges
    when one production is a prefix of another.

    Terminals only: a symbol in a production is always a token, never
    expanded as a nonterminal. Production systems would use a full
    CFG→NFA→DFA construction plus minimization.
    """
    states: set[str] = set()
    transitions: dict[tuple[str, str], str] = {}
    alphabet: set[str] = set()
    accept: set[str] = set()
    counters: dict[str, int] = {}

    for rule in rules:
        current_state = rule.nonterminal
        states.add(current_state)

        for symbol in rule.production:
            alphabet.add(symbol)
            next_state = transitions.get((current_state, symbol))
            if next_state is None:
                # New prefix -> fresh state, unique per (nonterminal, prefix)
                counters[rule.nonterminal] = counters.get(rule.nonterminal, 0) + 1
                next_state = f"{rule.nonterminal}__{counters[rule.nonterminal]}"
                states.add(next_state)
                transitions[(current_state, symbol)] = next_state
            current_state = next_state

        accept.add(current_state)  # empty production: the nonterminal accepts

    return DFA(
        states=states,
        alphabet=alphabet,
        transitions=transitions,
        start=start_symbol,
        accept=accept,
    )
