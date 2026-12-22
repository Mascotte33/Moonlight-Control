from __future__ import annotations


class FaultSimError(RuntimeError):
    pass


class RefusedError(FaultSimError):
    pass
