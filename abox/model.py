"""The model seam. A real LLM would be another class with `next_turn`."""


class ScriptedModel:
    def __init__(self, script):
        self._turns = iter(script)

    def next_turn(self, steps):
        """Return the next turn, or None when finished.

        `steps` is the trace so far. A script ignores it; an LLM adapter would
        turn it into messages.
        """
        return next(self._turns, None)
