"""Reduction validation, storage estimates and cancellation signal."""
import math


METHOD_NAMES = {"pca": "PCA", "incremental_pca": "Incremental PCA", "umap": "UMAP", "mds": "Metric MDS"}
METRICS = ("euclidean", "cosine", "manhattan")


def maximum_dimensions(rows, dimensions):
    # PCA initialization for UMAP also needs at least as many rows as components.
    return min(dimensions - 1, rows - 1)


def method_settings(request):
    if request.method in {"pca", "incremental_pca"}:
        return {"whiten": False, "random_state": request.seed if request.method == "pca" else None}
    settings = {"metric": request.metric, "random_state": request.seed}
    if request.method == "umap":
        settings.update(n_neighbors=request.n_neighbors, min_dist=request.min_dist,
                        spread=1.0, init="pca", n_jobs=1, compatibility_layout=False)
    else:
        settings.update(metric_mds=True, n_init=request.n_init, max_iter=request.max_iter,
                        eps=request.tolerance, normalized_stress=True, init="random", n_jobs=1)
    return settings


def mds_distance_bytes(rows):
    """One float64 distance matrix; fitting needs additional working memory."""
    return rows * rows * 8


def check_mds_memory(rows):
    """Reject a distance matrix that would exhaust currently available RAM."""
    import psutil

    required = mds_distance_bytes(rows)
    if required > int(psutil.virtual_memory().available * .8):
        raise MemoryError(
            f"Not enough available RAM for Metric MDS. One distance matrix needs "
            f"{required / 1000**3:.1f} GB, plus working memory. Use PCA or fewer vectors.")


class ReductionCancelled(Exception):
    pass


def validate_request(request, rows, dimensions):
    if request.method not in METHOD_NAMES:
        raise ValueError("Choose PCA, UMAP or Metric MDS.")
    maximum = maximum_dimensions(rows, dimensions)
    if not isinstance(request.dimensions, int) or not 1 <= request.dimensions <= maximum:
        raise ValueError(f"Target dimensions must be between 1 and {maximum} for this source.")
    if request.method in {"umap", "mds"}:
        if rows < 3:
            raise ValueError("UMAP and Metric MDS require at least three vectors.")
        if request.metric not in METRICS:
            raise ValueError("Choose Euclidean, cosine or Manhattan distance.")
    if not isinstance(request.seed, int) or not 0 <= request.seed <= 2147483647:
        raise ValueError("Random seed must be between 0 and 2147483647.")
    if request.method == "umap":
        if not isinstance(request.n_neighbors, int) or not 2 <= request.n_neighbors < rows:
            raise ValueError(f"Neighbors must be between 2 and {rows - 1}.")
        if not math.isfinite(request.min_dist) or not 0 <= request.min_dist <= 1:
            raise ValueError("Minimum distance must be between 0 and 1.")
    if request.method == "mds":
        if any(not isinstance(value, int) or value < 1 for value in (request.n_init, request.max_iter)):
            raise ValueError("Initializations and iterations must be positive integers.")
        if not math.isfinite(request.tolerance) or request.tolerance <= 0:
            raise ValueError("Convergence tolerance must be a positive finite number.")


def storage_estimate(rows, dimensions, target, source_itemsize):
    """Vector payload only; 64-bit inputs use float64, other inputs use float32."""
    output_itemsize = 8 if source_itemsize == 8 else 4
    return rows * dimensions * source_itemsize, rows * target * output_itemsize
