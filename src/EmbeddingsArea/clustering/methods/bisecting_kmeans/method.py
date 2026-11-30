from EmbeddingsArea.clustering.adapter import SklearnClusteringMethod
from EmbeddingsArea.clustering.base import ClusteringParameter
from EmbeddingsArea.clustering.parameters import SEED, choice, integer, number


class BisectingKMeansClusteringMethod(SklearnClusteringMethod):
    id = "bisecting_kmeans"
    name = "Bisecting K-Means"
    description = "Repeatedly split a group into two until the requested number of centroid-based groups is reached."
    parameters = (
        integer("n_clusters", "Number of clusters", 8),
        choice("bisecting_strategy", "Split strategy", "biggest_inertia",
               ("biggest_inertia", "largest_cluster"), advanced=True),
        choice("init", "Initialization", "random", ("random", "k-means++"), advanced=True),
        ClusteringParameter("n_init", "Initializations per split", "int", 1, minimum=1,
                            maximum=2147483647, advanced=True,
                            description="Try several initializations for each split and keep the best result"),
        integer("max_iter", "Maximum iterations per split", 300, advanced=True),
        number("tol", "Tolerance", 1e-4), SEED,
        choice("algorithm", "Solver", "lloyd", ("lloyd", "elkan"), advanced=True),
    )

    def create_estimator(self, parameters):
        from sklearn.cluster import BisectingKMeans
        return BisectingKMeans(**parameters)
