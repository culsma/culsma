"""Language execution contracts with a lazily loaded simulation driver."""

__all__ = ["StubDriver"]


def __getattr__(name: str):
    if name != "StubDriver":
        raise AttributeError(name)
    from .stub import StubDriver

    globals()[name] = StubDriver
    return StubDriver
