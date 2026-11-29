from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from DiscoveryArea.discovery_methods.base import ProgressCallback, DiscoveryMethodBase, ProjectionExecutionResult


def incremental_batch_size(dimensions: int) -> int:
    # Match Vector Data reduction: at most 4096 rows or 32 MiB of float32 input.
    return max(2, min(4096, (32 * 1024**2) // (dimensions * 4)))


class PCADiscoveryMethod(DiscoveryMethodBase):
    method_id = "pca"
    name = "PCA"

    def fit_transform(
        self,
        vectors: np.ndarray,
        parameters: Mapping[str, object],
        progress_callback: ProgressCallback | None = None,
    ) -> ProjectionExecutionResult:
        data = np.asarray(vectors, dtype=np.float32)
        if data.ndim != 2 or data.shape[0] < 2 or data.shape[1] < 2:
            raise ValueError("PCA requires at least two vectors with at least two dimensions.")
        from DiscoveryArea.method_catalog import DiscoveryMethodCatalog
        from sklearn.decomposition import PCA

        requested = DiscoveryMethodCatalog().normalize_parameters(self.method_id, dict(parameters))
        if requested["incremental"]:
            return self._fit_incremental(data, requested, progress_callback)
        kwargs = dict(requested)
        kwargs.pop("incremental")
        kwargs["iterated_power"] = kwargs.pop("power_iterations")
        if kwargs["svd_solver"] == "arpack" and min(data.shape) <= 2:
            raise ValueError("The ARPACK solver needs more than two items and input dimensions.")
        if progress_callback is not None:
            progress_callback(45)
        reducer = PCA(n_components=2, **kwargs)
        coordinates = reducer.fit_transform(data)
        if progress_callback is not None:
            progress_callback(75)
        effective = dict(requested)
        effective.update({
            "output_dimensions": 2,
            "svd_solver": getattr(reducer, "_fit_svd_solver", requested["svd_solver"]),
        })
        return ProjectionExecutionResult(
            np.asarray(coordinates, dtype=np.float32),
            requested_parameters=requested,
            effective_parameters=effective,
            repeatability=("repeatable_with_recorded_seed" if requested["random_state"] is not None
                           else "solver_dependent_unseeded"),
        )

    @staticmethod
    def _fit_incremental(data, requested, progress_callback):
        from sklearn.decomposition import IncrementalPCA

        rows, dimensions = data.shape
        batch_size = incremental_batch_size(dimensions)
        reducer = IncrementalPCA(n_components=2, whiten=requested["whiten"], batch_size=batch_size)
        if progress_callback is not None:
            progress_callback(45)
        start = 0
        while start < rows:
            end = min(rows, start + batch_size)
            # Merge a one-row tail into the last fit batch.
            if rows - end < 2:
                end = rows
            reducer.partial_fit(data[start:end])
            start = end
            if progress_callback is not None:
                progress_callback(45 + int(20 * end / rows))
        coordinates = np.empty((rows, 2), dtype=np.float32)
        for start in range(0, rows, batch_size):
            end = min(rows, start + batch_size)
            coordinates[start:end] = reducer.transform(data[start:end])
            if progress_callback is not None:
                progress_callback(65 + int(10 * end / rows))
        return ProjectionExecutionResult(
            coordinates,
            requested_parameters=requested,
            effective_parameters={
                "incremental": True, "whiten": requested["whiten"],
                "output_dimensions": 2, "svd_solver": "incremental", "batch_size": batch_size,
            },
            repeatability="deterministic_for_input_order",
        )
