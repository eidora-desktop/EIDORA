"""PCA fitting shared by saved reductions and per-run clustering preparation."""


def fit_pca(values, dimensions, *, whiten=False, seed=42, transform=False):
    from sklearn.decomposition import PCA

    estimator = PCA(n_components=dimensions, whiten=whiten, svd_solver="auto", random_state=seed)
    if transform:
        return estimator, estimator.fit_transform(values)
    estimator.fit(values)
    return estimator, None
