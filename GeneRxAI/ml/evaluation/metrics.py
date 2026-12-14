"""Evaluation metrics for classification, regression and ranking.

Every metric returned here is computed on data the model has not seen.  The
training pipeline never reports training-set performance as test performance.
"""
from __future__ import annotations

from typing import Any

import numpy as np


def _as_arrays(y_true, y_pred, y_score=None):
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    if y_score is not None:
        y_score = np.asarray(y_score)
    return y_true, y_pred, y_score


def classification_metrics(y_true, y_pred, y_score=None, labels=None) -> dict[str, Any]:
    from sklearn.metrics import (
        accuracy_score,
        average_precision_score,
        balanced_accuracy_score,
        confusion_matrix,
        f1_score,
        precision_recall_fscore_support,
        roc_auc_score,
    )

    y_true, y_pred, y_score = _as_arrays(y_true, y_pred, y_score)
    metrics: dict[str, Any] = {}
    metrics["test_accuracy"] = float(accuracy_score(y_true, y_pred))
    try:
        metrics["test_balanced_accuracy"] = float(balanced_accuracy_score(y_true, y_pred))
    except ValueError:
        metrics["test_balanced_accuracy"] = None

    present = sorted(set(np.unique(y_true).tolist()))
    average = "binary" if len(present) <= 2 else "macro"
    metrics["test_precision"] = float(precision_recall_fscore_support(y_true, y_pred, average=average, zero_division=0)[0])
    metrics["test_recall"] = float(precision_recall_fscore_support(y_true, y_pred, average=average, zero_division=0)[1])
    metrics["test_f1"] = float(f1_score(y_true, y_pred, average=average, zero_division=0))
    metrics["test_f1_macro"] = float(f1_score(y_true, y_pred, average="macro", zero_division=0))
    metrics["test_confusion_matrix"] = confusion_matrix(y_true, y_pred, labels=labels).tolist()
    metrics["class_balance_test"] = {
        str(label): int((y_true == label).sum()) for label in present
    }

    if y_score is not None and len(present) == 2:
        try:
            metrics["test_roc_auc"] = float(roc_auc_score(y_true, y_score))
            metrics["test_pr_auc"] = float(average_precision_score(y_true, y_score))
            metrics["test_baseline_pr_auc"] = float(np.mean(y_true))
        except ValueError:
            metrics["test_roc_auc"] = None
            metrics["test_pr_auc"] = None
    elif y_score is not None and len(present) > 2:
        try:
            metrics["test_roc_auc_ovr"] = float(roc_auc_score(y_true, y_score, multi_class="ovr"))
        except ValueError:
            metrics["test_roc_auc_ovr"] = None
    return metrics


def regression_metrics(y_true, y_pred) -> dict[str, Any]:
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    metrics = {
        "test_mae": float(mean_absolute_error(y_true, y_pred)),
        "test_rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
        "test_r2": float(r2_score(y_true, y_pred)) if len(y_true) > 1 else None,
        "baseline_mae_mean_predictor": float(np.mean(np.abs(y_true - y_true.mean()))) if len(y_true) else None,
    }
    return metrics


def ranking_metrics(y_true, y_score, group_keys=None, k_values=(5, 10, 20)) -> dict[str, Any]:
    """Precision@K / Recall@K / NDCG@K.

    When ``group_keys`` is provided the ranking is evaluated per group (for
    example: rank candidate drugs within each disease), which is the setting the
    repurposing module actually uses.
    """
    y_true = np.asarray(y_true)
    y_score = np.asarray(y_score, dtype=float)
    if group_keys is None:
        groups = {"__all__": np.arange(len(y_true))}
    else:
        groups: dict[Any, list[int]] = {}
        for index, key in enumerate(group_keys):
            groups.setdefault(key, []).append(index)

    results: dict[str, Any] = {}
    for k in k_values:
        precisions, recalls, ndcgs = [], [], []
        for _, indices in groups.items():
            idx = np.asarray(indices)
            if idx.size == 0:
                continue
            relevant = y_true[idx]
            if relevant.sum() == 0:
                continue
            order = np.argsort(-y_score[idx])
            top = order[: min(k, order.size)]
            hits = relevant[top].sum()
            precisions.append(hits / min(k, order.size))
            recalls.append(hits / relevant.sum())
            gains = relevant[order]
            discounts = 1.0 / np.log2(np.arange(2, gains.size + 2))
            dcg = float((gains * discounts).sum())
            ideal = np.sort(relevant)[::-1]
            idcg = float((ideal * discounts[: ideal.size]).sum())
            if idcg > 0:
                ndcgs.append(dcg / idcg)
        results[f"precision@{k}"] = float(np.mean(precisions)) if precisions else None
        results[f"recall@{k}"] = float(np.mean(recalls)) if recalls else None
        results[f"ndcg@{k}"] = float(np.mean(ndcgs)) if ndcgs else None
    results["ranking_groups_evaluated"] = len(groups)
    return results


def permutation_importance(model, X, y, feature_names, n_repeats: int = 8, random_state: int = 42) -> list[dict]:
    """Model-agnostic global importance (used when SHAP is unavailable)."""
    from sklearn.inspection import permutation_importance as sklearn_permutation

    result = sklearn_permutation(
        model, X, y, n_repeats=n_repeats, random_state=random_state, scoring=None
    )
    rows = [
        {
            "feature": feature_names[i],
            "importance_mean": float(result.importances_mean[i]),
            "importance_std": float(result.importances_std[i]),
        }
        for i in range(len(feature_names))
    ]
    return sorted(rows, key=lambda row: -row["importance_mean"])


def summarize(metrics: dict) -> str:
    """One-line human summary used in job logs."""
    keys = ["test_roc_auc", "test_pr_auc", "test_f1", "test_accuracy", "precision@10", "test_r2", "test_rmse"]
    parts = [f"{key}={metrics[key]:.4f}" for key in keys if isinstance(metrics.get(key), (int, float))]
    return " | ".join(parts) if parts else "no metrics computed"
