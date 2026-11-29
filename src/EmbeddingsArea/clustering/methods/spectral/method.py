from EmbeddingsArea.clustering.adapter import SklearnClusteringMethod
from EmbeddingsArea.clustering.parameters import SEED, choice, integer, number


class SpectralClusteringMethod(SklearnClusteringMethod):
    id = "spectral"
    name = "Spectral Clustering"
    description = "Group embeddings through a similarity graph. Best suited to small or medium datasets."
    parameters = (
        integer("n_clusters", "Number of clusters", 8),
        choice("affinity", "Similarity", "nearest_neighbors", ("nearest_neighbors", "rbf")),
        integer("n_neighbors", "Neighbors", 10, minimum=2, when=(("affinity", ("nearest_neighbors",)),)),
        number("gamma", "RBF gamma", 1.0, minimum=1e-12, advanced=False,
               when=(("affinity", ("rbf",)),)),
        choice("assign_labels", "Label assignment", "kmeans", ("kmeans", "cluster_qr", "discretize"), advanced=True),
        integer("n_init", "Label initializations", 10, advanced=True,
                when=(("assign_labels", ("kmeans",)),)),
        SEED,
    )

    def validate(self, parameters, row_count):
        p = super().validate(parameters, row_count)
        if p["n_clusters"] >= row_count:
            raise ValueError("Spectral cluster count must be smaller than the number of eligible embeddings.")
        if p["affinity"] == "nearest_neighbors" and p["n_neighbors"] > row_count:
            raise ValueError("Neighbors cannot exceed the number of eligible embeddings.")
        return p

    def estimator_parameters(self, p, *, cpu_budget=1):
        p = super().estimator_parameters(p, cpu_budget=cpu_budget)
        p.pop("gamma" if p["affinity"] == "nearest_neighbors" else "n_neighbors")
        if p["assign_labels"] != "kmeans":
            p.pop("n_init")
        return {**p, "eigen_solver": "arpack", "n_jobs": cpu_budget}

    def create_estimator(self, parameters):
        from sklearn.cluster import SpectralClustering
        return SpectralClustering(**parameters)
