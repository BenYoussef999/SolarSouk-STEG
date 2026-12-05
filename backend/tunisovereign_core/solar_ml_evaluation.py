"""Precision/Recall/F1 benchmark for the SolarSouk anomaly detector."""
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix
from backend.tunisovereign_core.solar_ml import SolarAnomalyDetector
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset


class SolarAnomalyEvaluation:
    def __init__(self, contamination: float = 0.01, random_state: int = 42):
        self.contamination, self.random_state = contamination, random_state

    def run(self, train_seed: int = 42, test_seed: int = 7) -> dict:
        train = generate_solar_dataset(seed=train_seed, inject_anomalies=False)
        test = generate_solar_dataset(seed=test_seed, inject_anomalies=True)
        detector = SolarAnomalyDetector(contamination=self.contamination, random_state=self.random_state).fit(train)
        scored = detector.score(test)
        y_true, y_pred = test["label"].astype(int), scored["is_anomaly"].astype(int)
        precision, recall, f1, _ = precision_recall_fscore_support(
            y_true, y_pred, average="binary", zero_division=0)
        tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
        return {
            "samples": int(len(test)), "actual_anomalies": int(y_true.sum()),
            "detected_anomalies": int(y_pred.sum()),
            "precision": round(float(precision), 4), "recall": round(float(recall), 4),
            "f1_score": round(float(f1), 4),
            "confusion_matrix": {"true_negative": int(tn), "false_positive": int(fp),
                                 "false_negative": int(fn), "true_positive": int(tp)},
            "note": "Synthetic benchmark only; replace with labelled field telemetry for real-world metrics.",
        }

    def run_multi_seed(self, test_seeds=(7, 11, 23, 31, 42, 57, 64, 88), train_seed: int = 42) -> dict:
        """Mean +/- std of precision/recall/F1 over several independent synthetic test sets, so the
        reported score does not depend on one lucky seed."""
        import numpy as np
        runs = [self.run(train_seed=train_seed, test_seed=s) for s in test_seeds]
        out = {"test_seeds": list(test_seeds), "contamination": self.contamination}
        for k in ("precision", "recall", "f1_score"):
            vals = np.array([r[k] for r in runs])
            out[k] = {"mean": round(float(vals.mean()), 4), "std": round(float(vals.std()), 4)}
        return out


if __name__ == "__main__":
    import json
    ev = SolarAnomalyEvaluation()
    print(json.dumps({"single_seed": ev.run(), "multi_seed": ev.run_multi_seed()}, indent=2))
