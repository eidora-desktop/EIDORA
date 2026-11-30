"""Vector reduction, isolated from widgets and executed in a cancellable process."""
from pathlib import Path
import time
import warnings

import numpy as np

from EmbeddingsArea.reduction.parameters import METHOD_NAMES, method_settings, check_mds_memory, validate_request
from EmbeddingsArea.reduction.pca import fit_pca
from EmbeddingsArea.reduction.repository import inspect_source, source_arrays, write_result


def compute(path, directory, request, source_id, status=lambda value: None, *, source_label=""):
    from sklearn.decomposition import IncrementalPCA
    from threadpoolctl import threadpool_limits
    import sklearn

    started = time.monotonic()
    directory = Path(directory)
    summary, shape, input_dtype = inspect_source(path)
    validate_request(request, *shape)
    dtype = np.float64 if input_dtype.itemsize == 8 else np.float32
    status("Reading vector data…")
    with source_arrays(path, directory, lambda: None) as (values, ids, names), threadpool_limits(limits=1):
        rows, dimensions = values.shape
        # Keep input batches near 32 MiB, with room for at least k samples.
        batch_size = max(request.dimensions, min(4096, (32 * 1024**2) // (dimensions * np.dtype(dtype).itemsize)))
        for start in range(0, rows, batch_size):
            if not np.isfinite(values[start:start + batch_size]).all():
                raise ValueError("Vectors contain NaN or infinity. Repair them before reducing.")
            if request.method in {"umap", "mds"} and request.metric == "cosine":
                if np.any(np.all(values[start:start + batch_size] == 0, axis=1)):
                    raise ValueError("Cosine distance requires nonzero vectors. Choose another distance or repair the source.")
        recipe = dict(method=request.method, source_run_id=source_id, source_dimensions=dimensions,
                      source_label=source_label, output_label=request.label, item_count=rows,
                      output_mode="copy",
                      source_artifact=Path(path).name, dimensions=request.dimensions,
                      variance_retained=None, whiten=False, normalized=False,
                      sklearn_version=sklearn.__version__, parameters=method_settings(request),
                      random_state=request.seed if request.method != "incremental_pca" else None,
                      input_normalized=summary.get("l2_normalized"),
                      preprocessing_steps=(["Centering"] if request.method in {"pca", "incremental_pca"} else []),
                      transform_stored=request.method in {"pca", "incremental_pca"})
        status(f"Fitting {METHOD_NAMES[request.method]}…")
        if request.method in {"umap", "mds"}:
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter("always")
                output = _nonlinear(values, request, recipe, status)
                output = np.asarray(output, dtype=dtype)
            if output.shape != (rows, request.dimensions) or not np.isfinite(output).all():
                raise ValueError("Reduction produced invalid vectors. Try different settings.")
            recipe["warnings"] = list(dict.fromkeys(str(w.message) for w in captured))
            status("Saving reduced vectors…")
            write_result(directory / "result.npz", output, ids, names,
                         summary, recipe, None, started=started)
            return recipe
        if request.method == "pca":
            estimator, _ = fit_pca(np.asarray(values, dtype=dtype), request.dimensions, seed=request.seed)
        else:
            estimator = IncrementalPCA(n_components=request.dimensions, whiten=False, batch_size=batch_size)
            start, last_report = 0, 0.0
            while start < rows:
                end = min(rows, start + batch_size)
                if rows - end < request.dimensions:
                    end = rows
                estimator.partial_fit(np.asarray(values[start:end], dtype=dtype))
                start = end
                if time.monotonic() - last_report >= .25:
                    status(f"Fitting Incremental PCA: {end:,} / {rows:,} vectors")
                    last_report = time.monotonic()
        ratio = estimator.explained_variance_ratio_
        variance = float(np.clip(np.sum(ratio), 0, 1)) if np.isfinite(ratio).all() else None
        output = np.lib.format.open_memmap(directory / "reduced.npy", mode="w+", dtype=dtype,
                                           shape=(rows, request.dimensions))
        try:
            status("Transforming vectors…")
            last_report = 0.0
            for start in range(0, rows, batch_size):
                end = min(rows, start + batch_size)
                transformed = estimator.transform(np.asarray(values[start:end], dtype=dtype))
                if not np.isfinite(transformed).all():
                    raise ValueError("PCA produced non-finite vectors.")
                output[start:end] = transformed
                if time.monotonic() - last_report >= .25:
                    status(f"Transforming vectors: {end:,} / {rows:,}")
                    last_report = time.monotonic()
            output.flush()
            recipe.update(variance_retained=variance,
                          solver=getattr(estimator, "_fit_svd_solver", "incremental"),
                          batch_size=batch_size if request.method == "incremental_pca" else None)
            status("Saving reduced vectors…")
            write_result(directory / "result.npz", output, ids, names, summary, recipe, estimator, started=started)
        finally:
            output._mmap.close()
    return recipe


def _nonlinear(values, request, recipe, status):
    settings = method_settings(request)
    if request.method == "umap":
        import os
        import tempfile
        from importlib.metadata import version

        os.environ.setdefault("NUMBA_CACHE_DIR", os.path.join(tempfile.gettempdir(), "eidora_numba_cache"))
        import umap

        estimator = umap.UMAP(n_components=request.dimensions, **settings)
        output = estimator.fit_transform(np.asarray(values, dtype=np.float32))
        recipe.update(umap_version=version("umap-learn"),
                      optimizer=getattr(estimator, "_optimizer", None),
                      effective_neighbors=int(getattr(estimator, "_n_neighbors", request.n_neighbors)))
        return output

    from sklearn.manifold import MDS

    check_mds_memory(len(values))
    estimator = MDS(n_components=request.dimensions, **settings)
    output = estimator.fit_transform(np.asarray(values, dtype=np.float64))
    if not np.isfinite(estimator.stress_):
        raise ValueError("Metric MDS produced undefined stress. Check the input distances.")
    recipe.update(stress=float(estimator.stress_), normalized_stress=True,
                  iterations_completed=int(estimator.n_iter_))
    return output
