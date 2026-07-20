"""The one exception the command layer knows how to render."""


class ClusterError(Exception):
    """An operation failed for a reason the operator can act on.

    Raised instead of exiting, so that the logic modules stay callable and the
    cli.py layer keeps sole responsibility for how a failure is presented.
    Multi-line messages are indented by the renderer, so a follow-up sentence
    explaining what to do next is worth including.
    """
