"""The one exception the command layer knows how to render."""


class ClusterError(Exception):
    """An operation failed for a reason the operator can act on.

    Raised instead of exiting, so that the logic modules stay callable and the
    cli.py layer keeps sole responsibility for how a failure is presented.
    """

    def __init__(self, *lines):
        self.lines = tuple(str(line) for line in lines)
        super().__init__("\n".join(self.lines))
