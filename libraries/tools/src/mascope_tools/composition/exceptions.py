class CompositionFinderException(Exception):
    pass


class CompositionSearchStopped(CompositionFinderException):
    """A composition search ended because its caller asked it to, with no answer."""


class CompositionFinderWarning(UserWarning):
    pass
