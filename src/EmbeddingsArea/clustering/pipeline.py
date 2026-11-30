"""Array-oriented preparation and computation, executed outside the GUI process."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import time
import warnings
from contextlib import ExitStack
import numpy as np
from EmbeddingsArea.clustering.base import normalize_parameters
from EmbeddingsArea.clustering.cpu import clustering_cpu_budget
from EmbeddingsArea.clustering.parameters import PREPROCESSING
from EmbeddingsArea.clustering.registry import ClusteringRegistry


def source_snapshot(project, run_id):
    from EmbeddingsArea.repository import EmbeddingRunRepository
    from MetadataArea.repository import MetadataRepository
    from EmbeddingsArea.runtime.readers import resolve_run_dir
    runs = EmbeddingRunRepository(project.paths.embeddings / "embeddings.db")
    run = runs.get_run(run_id)
    if run is None or not run.artifact_path:
        raise ValueError("The source embedding no longer exists or is incomplete.")
    path = Path(run.artifact_path)
    if not path.is_file():
        path = resolve_run_dir(path)
    if not path.exists():
        raise FileNotFoundError(path)
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    artifacts = [(str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in files]
    metadata = MetadataRepository(project.paths.metadata_database, project.paths.metadata_columns)
    from project.item_repository import ItemRepository

    valid_ids = set(ItemRepository(metadata.database_path).active_ids())
    _, linked_ids = runs.input_metadata_ids_by_ordinal(run_id)
    mapping = {ordinal: item_id for ordinal, item_id in linked_ids.items() if item_id in valid_ids}
    signature = hashlib.sha256(json.dumps([artifacts, sorted(mapping.items())]).encode()).hexdigest()
    return path, mapping, signature


def _filter_rows(matrix, object_ids, mapping):
    values = np.asarray(matrix, dtype=np.float32)
    ids = np.asarray(object_ids)
    if values.ndim != 2 or not values.shape[1]:
        raise ValueError("Embeddings must be a two-dimensional matrix.")
    if ids.ndim != 1 or len(ids) != len(values) or ids.dtype.kind not in "iu" or len(np.unique(ids)) != len(ids):
        raise ValueError("Malformed or duplicate embedding object IDs.")
    canonical = np.asarray([mapping.get(int(i), -1) for i in ids], dtype=np.int64)
    finite = np.isfinite(values).all(axis=1)
    matched = canonical >= 0
    reasons = {"non_finite": int((~finite).sum()), "unmatched": int((finite & ~matched).sum()), "zero_vectors": 0}
    keep = finite & matched
    values, canonical = values[keep], canonical[keep]
    if len(np.unique(canonical)) != len(canonical):
        raise ValueError("Duplicate canonical metadata IDs in embedding inputs.")
    return values, canonical, reasons


def _normalize_rows(values, canonical, reasons, p, metric):
    if p["normalize"] or metric == "cosine":
        norms = np.linalg.norm(values.astype(np.float64), axis=1)
        keep = norms > 0
        reasons["zero_vectors"] += int((~keep).sum())
        values, canonical, norms = values[keep], canonical[keep], norms[keep]
        if p["normalize"]:
            values = (values / norms[:, None]).astype(np.float32)
    return values, canonical


def _apply_pca(values, canonical, reasons, p, metric, cpu_budget, status=lambda value: None):
    if p["pca"]:
        status("Reducing dimensions with PCA")
        from EmbeddingsArea.reduction.pca import fit_pca
        from threadpoolctl import threadpool_limits
        if p["components"] > min(values.shape):
            raise ValueError(f"PCA components cannot exceed {min(values.shape)} for these eligible embeddings.")
        budget = clustering_cpu_budget() if cpu_budget is None else cpu_budget
        with threadpool_limits(limits={"blas": budget, "openmp": 1}):
            estimator, values = fit_pca(values, p["components"], whiten=p["whiten"], seed=p["seed"], transform=True)
        p["resolved_solver"] = estimator._fit_svd_solver
        p["steps"] = (["L2 normalization"] if p["normalize"] else []) + ["Centering", "PCA"] + (["Whitening"] if p["whiten"] else [])
        if not np.isfinite(values).all():
            raise ValueError("PCA produced non-finite values; disable whitening or reduce components.")
        if metric == "cosine":
            keep = np.linalg.norm(values, axis=1) > 0
            reasons["zero_vectors"] += int((~keep).sum())
            values, canonical = values[keep], canonical[keep]
    return values, canonical


def prepare(matrix, object_ids, mapping, preprocessing, metric, *, cpu_budget=None, status=lambda value: None):
    values, canonical, reasons = _filter_rows(matrix, object_ids, mapping)
    if not len(values):
        raise ValueError("No embeddings matched prepared metadata rows.")
    p = normalize_parameters(PREPROCESSING, preprocessing)
    values, canonical = _normalize_rows(values, canonical, reasons, p, metric)
    if len(values) < 2:
        raise ValueError("At least two eligible embeddings are required for clustering.")
    values, canonical = _apply_pca(values, canonical, reasons, p, metric, cpu_budget, status)
    return values, canonical, reasons, p


def validate_output(labels, ids, strengths=None):
    labels, ids = np.asarray(labels), np.asarray(ids)
    if labels.ndim != 1 or ids.ndim != 1 or len(labels) != len(ids):
        raise ValueError("Clustering results do not align with metadata rows.")
    if labels.dtype.kind not in "iu" or (labels < -1).any():
        raise ValueError("Clustering labels must be integers with only -1 reserved for noise.")
    if ids.dtype.kind not in "iu" or len(np.unique(ids)) != len(ids):
        raise ValueError("Clustering metadata IDs must be unique integers.")
    if strengths is not None and (np.shape(strengths) != labels.shape or not np.isfinite(strengths).all()):
        raise ValueError("Invalid clustering membership strengths.")


def compute(project, record, directory, status=lambda value: None):
    from EmbeddingsArea.runtime.readers import load_embedding_matrix_with_ids
    import sklearn
    started = time.monotonic()
    status("Loading embeddings")
    path, mapping, signature = source_snapshot(project, record["run_id"])
    method = ClusteringRegistry().require_method(record["method_id"])
    parameters = record["method_settings"].get(method.id, {})
    cpu_budget = record.get("cpu_budget", clustering_cpu_budget())
    with warnings.catch_warnings(record=True) as captured, ExitStack() as inputs:
        warnings.simplefilter("always")
        if method.id == "minibatch_kmeans":
            from EmbeddingsArea.clustering.streaming import prepared_minibatch_input
            status("Preparing embeddings")
            values, metadata_ids, reasons, preprocessing, item_count = inputs.enter_context(
                prepared_minibatch_input(path, directory, mapping, record["preprocessing"], cpu_budget=cpu_budget, status=status)
            )
        else:
            matrix, ids, _ = load_embedding_matrix_with_ids(path)
            item_count = len(matrix)
            status("Preparing embeddings")
            values, metadata_ids, reasons, preprocessing = prepare(matrix, ids, mapping, record["preprocessing"], parameters.get("metric", "euclidean"), cpu_budget=cpu_budget, status=status)
        eligible_count = len(values)
        status("Fitting " + method.name)
        output = method.fit(values, parameters, cpu_budget=cpu_budget)
    status("Finalizing results")
    validate_output(output.labels, metadata_ids, output.strengths)
    if source_snapshot(project, record["run_id"])[2] != signature:
        raise ValueError("Source embeddings or metadata links changed. Retry clustering.")
    directory = Path(directory)
    np.save(directory / "labels.npy", output.labels)
    np.save(directory / "metadata_ids.npy", metadata_ids)
    if output.strengths is not None:
        np.save(directory / "strengths.npy", output.strengths)
    return dict(method_name=method.name, parameters=method.validate(parameters, eligible_count),
                preprocessing=preprocessing, source_signature=signature, source_artifact=str(path),
                backend="scikit-learn", backend_version=sklearn.__version__, algorithm_version=1,
                item_count=item_count, matched_item_count=len(metadata_ids),
                assigned_item_count=int((output.labels >= 0).sum()), noise_count=int((output.labels == -1).sum()),
                cluster_count=len(np.unique(output.labels[output.labels >= 0])),
                skipped_item_count=sum(reasons.values()), skipped_reasons=reasons,
                diagnostics=output.diagnostics, warnings=list(dict.fromkeys(str(w.message) for w in captured)),
                duration_seconds=time.monotonic()-started)
