"""Plain reduction settings and results."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ReductionRequest:
    method: str = "pca"
    dimensions: int = 48
    label: str = ""
    metric: str = "euclidean"
    n_neighbors: int = 30
    min_dist: float = 0.0
    seed: int = 42
    n_init: int = 1
    max_iter: int = 300
    tolerance: float = 1e-6


@dataclass(frozen=True)
class ReductionResult:
    run_id: str
    variance_retained: float | None
    dimensions: int
    warning: str = ""
    recipe: dict = field(default_factory=dict)
