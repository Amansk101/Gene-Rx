"""Shared training machinery: candidate estimators, tuning, evaluation, registry."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .. import config
from ..evaluation import metrics as eval_metrics
from ..io_utils import environment_fingerprint, save_artifact
from ..preprocessing.pipeline import (
    build_preprocessor,
    clean_frame,
    feature_names_out,
    split_frame,
    validate_dataframe,
)

logger = logging.getLogger("generx.ml.training")


class InsufficientData(RuntimeError):
    """Raised when a dataset cannot support a defensible training run."""

    def __init__(self, task: str, reason: str, *, rows: int = 0, required: int = 0):
        self.task = task
        self.reason = reason
        self.rows = rows
        self.required = required
        super().__init__(f"[{task}] {reason} ({rows}/{required} rows)")


@dataclass
class TrainingOutcome:
    task: str
    algorithm: str
    library: str
    pipeline: Any
    metrics: dict[str, Any]
    hyperparameters: dict[str, Any]
    feature_names: list[str]
    numeric_features: list[str]
    categorical_features: list[str]
    label_column: str
    train_rows: int
    test_rows: int
    validation_report: dict[str, Any]
    label_source: str
    notes: list[str] = field(default_factory=list)
    training_seconds: float = 0.0
    candidate_scores: list[dict[str, Any]] = field(default_factory=list)
    score_interpretation: str = ""
    limitations: str = ""
    environment: dict[str, Any] = field(default_factory=dict)
    model_classes: list[str] = field(default_factory=list)

    def as_metrics_payload(self) -> dict[str, Any]:
        payload = dict(self.metrics)
        payload["candidate_comparison"] = self.candidate_scores
        payload["validation"] = self.validation_report
        payload["training_seconds"] = self.training_seconds
        return payload


def available_optional_engines() -> dict[str, bool]:
    engines = {}
    for module in ("xgboost", "shap", "rdkit", "torch"):
        try:
            __import__(module)
            engines[module] = True
        except Exception:  # noqa: BLE001
            engines[module] = False
    return engines


def candidate_models(task: str, seed: int) -> list[tuple[str, str, Any, dict]]:
    """Return (name, library, estimator, param_grid) candidates for a task.

    Only implementations that are actually installed are returned, and the
    chosen set is recorded with the model version so the training run is
    reproducible.
    """
    from sklearn.ensemble import (
        GradientBoostingClassifier,
        HistGradientBoostingClassifier,
        RandomForestClassifier,
    )
    from sklearn.linear_model import LogisticRegression

    candidates: list[tuple[str, str, Any, dict]] = []

    if task in {"drug_repurposing", "adverse_reaction", "drug_interaction"}:
        candidates.append(
            (
                "LogisticRegression",
                "scikit-learn",
                LogisticRegression(max_iter=2000, class_weight="balanced", random_state=seed),
                {"clf__C": [0.1, 0.5, 1.0, 2.0]},
            )
        )
        candidates.append(
            (
                "RandomForestClassifier",
                "scikit-learn",
                RandomForestClassifier(
                    n_estimators=300, class_weight="balanced_subsample", random_state=seed, n_jobs=-1
                ),
                {
                    "clf__max_depth": [None, 6, 10],
                    "clf__min_samples_leaf": [1, 3, 8],
                    "clf__max_features": ["sqrt", 0.5],
                },
            )
        )
        candidates.append(
            (
                "HistGradientBoostingClassifier",
                "scikit-learn",
                HistGradientBoostingClassifier(random_state=seed),
                {
                    "clf__learning_rate": [0.05, 0.1],
                    "clf__max_iter": [150, 300],
                    "clf__max_depth": [None, 4],
                },
            )
        )
        candidates.append(
            (
                "GradientBoostingClassifier",
                "scikit-learn",
                GradientBoostingClassifier(random_state=seed),
                {"clf__n_estimators": [120, 250], "clf__learning_rate": [0.05, 0.1], "clf__max_depth": [2, 3]},
            )
        )
        try:
            from xgboost import XGBClassifier  # type: ignore

            candidates.append(
                (
                    "XGBClassifier",
                    "xgboost",
                    XGBClassifier(
                        random_state=seed,
                        n_estimators=300,
                        tree_method="hist",
                        eval_metric="logloss",
                        n_jobs=-1,
                    ),
                    {"clf__max_depth": [3, 6], "clf__learning_rate": [0.05, 0.1], "clf__subsample": [0.8, 1.0]},
                )
            )
        except Exception:  # noqa: BLE001
            logger.info("xgboost is not installed; skipping the XGBoost candidate")

    elif task == "drug_response":
        candidates.append(
            (
                "LogisticRegression",
                "scikit-learn",
                LogisticRegression(max_iter=3000, class_weight="balanced", random_state=seed),
                {"clf__C": [0.1, 1.0, 3.0]},
            )
        )
        candidates.append(
            (
                "RandomForestClassifier",
                "scikit-learn",
                RandomForestClassifier(n_estimators=300, class_weight="balanced_subsample", random_state=seed, n_jobs=-1),
                {"clf__max_depth": [None, 5], "clf__min_samples_leaf": [1, 2]},
            )
        )
        candidates.append(
            (
                "HistGradientBoostingClassifier",
                "scikit-learn",
                HistGradientBoostingClassifier(random_state=seed),
                {"clf__learning_rate": [0.05, 0.1], "clf__max_iter": [150, 250]},
            )
        )
    return candidates


def _scoring_metric(task: str) -> str:
    if task in {"drug_repurposing", "adverse_reaction", "drug_interaction"}:
        return "average_precision"
    return "f1_macro"


@dataclass
class Trainer:
    """Runs a reproducible, leakage-aware training experiment."""

    bundle: Any
    task: str
    seed: int = config.RANDOM_SEED
    model_name: str = ""
    search_iterations: int = 12
    cv_folds: int = 3
    test_size: float = config.TEST_SIZE

    def run(self) -> TrainingOutcome:
        from sklearn.model_selection import GridSearchCV, GroupKFold, RandomizedSearchCV
        from sklearn.pipeline import Pipeline

        bundle = self.bundle
        required_rows = config.MIN_TRAIN_ROWS.get(self.task, 30)
        frame = bundle.frame
        if frame is None or frame.empty:
            raise InsufficientData(self.task, "No training rows could be built from the imported records", 0, required_rows)

        report = validate_dataframe(
            frame,
            required_columns=bundle.numeric_features + [bundle.label_column],
            label_column=bundle.label_column,
            min_rows=required_rows,
        )
        if not report.is_valid:
            raise InsufficientData(
                self.task, "; ".join(report.warnings) or "Validation failed", len(frame), required_rows
            )

        dedup_key = list(getattr(bundle, "dedup_key", []) or [])
        if not dedup_key:
            dedup_key = [c for c in ("drug_id", "disease_id", "drug_a_id", "drug_b_id") if c in frame.columns]
        cleaned = clean_frame(frame, subset=dedup_key)
        bundle.notes.append(f"Removed {report.duplicate_rows} duplicate row(s) before splitting.")

        train_df, test_df = split_frame(
            cleaned,
            label_column=bundle.label_column,
            test_size=self.test_size,
            random_state=self.seed,
            group_column=bundle.group_column,
        )
        if train_df[bundle.label_column].nunique() < 2:
            raise InsufficientData(
                self.task,
                "The training split contains a single class; more positive and negative examples are required",
                len(train_df),
                required_rows,
            )

        numeric = [c for c in bundle.numeric_features if c in cleaned.columns]
        categorical = [c for c in bundle.categorical_features if c in cleaned.columns]
        numeric = [c for c in numeric if c not in report.constant_columns]
        categorical = [c for c in categorical if c not in report.constant_columns]
        if not numeric and not categorical:
            raise InsufficientData(self.task, "No usable feature columns remain after validation", len(frame), required_rows)

        X_train = train_df[numeric + categorical]
        y_train = train_df[bundle.label_column]
        X_test = test_df[numeric + categorical]
        y_test = test_df[bundle.label_column]

        groups = train_df[bundle.group_column] if bundle.group_column and bundle.group_column in train_df.columns else None
        cv = GroupKFold(n_splits=min(self.cv_folds, max(groups.nunique(), 2))) if groups is not None else "cv"

        scoring = _scoring_metric(self.task)
        candidate_scores: list[dict[str, Any]] = []
        best = None
        started = time.time()

        for name, library, estimator, grid in candidate_models(self.task, self.seed):
            pipeline = Pipeline(
                [("prep", build_preprocessor(numeric, categorical)), ("clf", estimator)]
            )
            try:
                n_combinations = int(np.prod([len(v) for v in grid.values()])) if grid else 1
                if grid and n_combinations > self.search_iterations:
                    search = RandomizedSearchCV(
                        pipeline,
                        param_distributions=grid,
                        n_iter=self.search_iterations,
                        scoring=scoring,
                        cv=cv,
                        random_state=self.seed,
                        n_jobs=-1,
                        refit=True,
                    )
                else:
                    search = GridSearchCV(
                        pipeline, param_grid=grid, scoring=scoring, cv=cv, n_jobs=-1, refit=True
                    )
                search.fit(X_train, y_train, **({"groups": groups} if groups is not None else {}))
                candidate_scores.append(
                    {
                        "name": name,
                        "library": library,
                        "cv_score": float(search.best_score_),
                        "scoring": scoring,
                        "best_params": {k: str(v) for k, v in (search.best_params_ or {}).items()},
                    }
                )
                if best is None or search.best_score_ > best[1]:
                    best = (name, float(search.best_score_), library, search.best_estimator_, search.best_params_)
            except Exception as exc:  # noqa: BLE001 - a failing candidate must not kill the run
                logger.warning("Candidate %s failed: %s", name, exc)
                candidate_scores.append({"name": name, "library": library, "error": str(exc)})

        if best is None:
            raise InsufficientData(
                self.task,
                "All candidate algorithms failed to train on the available data",
                len(train_df),
                required_rows,
            )

        name, cv_score, library, fitted, best_params = best
        y_pred = fitted.predict(X_test)
        y_score = None
        if hasattr(fitted, "predict_proba"):
            proba = fitted.predict_proba(X_test)
            if proba.shape[1] == 2:
                y_score = proba[:, 1]
            else:
                y_score = proba

        metrics = eval_metrics.classification_metrics(
            y_test, y_pred, y_score, labels=sorted(set(y_train.unique()) | set(y_test.unique()))
        )
        metrics["cv_score"] = cv_score
        metrics["cv_scoring"] = scoring
        metrics["test_rows"] = int(len(y_test))
        metrics["train_rows"] = int(len(y_train))
        if groups is not None:
            metrics["split_strategy"] = f"GroupShuffleSplit by {bundle.group_column}"
            metrics["overlapping_groups_train_test"] = int(
                len(set(train_df[bundle.group_column]) & set(test_df[bundle.group_column]))
            )
        else:
            metrics["split_strategy"] = "stratified random split"

        if self.task == "drug_repurposing" and "disease_id" in test_df.columns:
            ranking = eval_metrics.ranking_metrics(
                y_test.to_numpy(), np.asarray(y_score if y_score is not None else y_pred, dtype=float),
                group_keys=test_df["disease_id"].to_numpy(),
            )
            metrics.update(ranking)

        feature_names = feature_names_out(fitted.named_steps["prep"], numeric, categorical)
        global_importance = eval_metrics.permutation_importance(
            fitted, X_test, y_test, numeric + categorical, n_repeats=6, random_state=self.seed
        )
        metrics["top_features"] = global_importance[:15]

        outcome = TrainingOutcome(
            task=self.task,
            algorithm=name,
            library=library,
            pipeline=fitted,
            metrics=metrics,
            hyperparameters={k: str(v) for k, v in (best_params or {}).items()},
            feature_names=feature_names,
            numeric_features=numeric,
            categorical_features=categorical,
            label_column=bundle.label_column,
            train_rows=int(len(y_train)),
            test_rows=int(len(y_test)),
            validation_report=report.as_dict(),
            label_source=bundle.label_source,
            notes=list(bundle.notes),
            training_seconds=round(time.time() - started, 2),
            candidate_scores=candidate_scores,
            model_classes=[str(c) for c in sorted(set(y_train.unique()) | set(y_test.unique()))],
            environment=environment_fingerprint(),
        )
        outcome.score_interpretation = _score_interpretation(self.task)
        outcome.limitations = _limitations(self.task)
        return outcome


def _score_interpretation(task: str) -> str:
    if task == "drug_repurposing":
        return (
            "Scores rank candidate drug–disease pairs for research prioritisation. They are not calibrated "
            "probabilities of clinical effectiveness."
        )
    if task == "adverse_reaction":
        return (
            "Scores estimate how closely a drug–reaction pair matches reporting-disproportionality patterns in FAERS. "
            "They do not establish causation."
        )
    if task == "drug_interaction":
        return (
            "Scores estimate whether documentation of an interaction exists. They do not grade severity or "
            "clinical significance."
        )
    return (
        "Scores estimate the CPIC evidence class for a gene–drug–phenotype context. They are not a prediction of "
        "individual patient response."
    )


def _limitations(task: str) -> str:
    common = (
        "Trained on public biomedical data snapshots; performance is bounded by the coverage, curation quality and "
        "biases of those sources. Requires expert review; not a medical device; no dosing or prescribing output."
    )
    specifics = {
        "drug_repurposing": " Negative examples are sampled from unobserved pairs, so some are likely undiscovered relationships (label noise).",
        "adverse_reaction": " Labels derive from spontaneous reporting, which is subject to under-reporting and reporting bias.",
        "drug_interaction": " Only the existence of documentation is modelled; severity and clinical management are not predicted.",
        "drug_response": " Gene-level actionability is modelled, not individual pharmacokinetics or clinical outcome.",
    }
    return common + specifics.get(task, "")


def train_and_save(bundle, task: str, version: str, seed: int = config.RANDOM_SEED, **kwargs) -> tuple[TrainingOutcome, str]:
    """Train and persist an artifact; returns the outcome and the artifact path."""
    trainer = Trainer(bundle=bundle, task=task, seed=seed, **kwargs)
    outcome = trainer.run()
    slug = {
        "drug_repurposing": "drug-repurposing-engine",
        "drug_response": "drug-response-engine",
        "adverse_reaction": "adverse-reaction-engine",
        "drug_interaction": "interaction-engine",
    }[task]
    path = save_artifact(
        {
            "pipeline": outcome.pipeline,
            "feature_names": outcome.feature_names,
            "numeric_features": outcome.numeric_features,
            "categorical_features": outcome.categorical_features,
            "label_column": outcome.label_column,
            "model_classes": outcome.model_classes,
            "task": task,
            "algorithm": outcome.algorithm,
            "metrics": outcome.metrics,
            "hyperparameters": outcome.hyperparameters,
            "trained_at": outcome.environment.get("timestamp_utc"),
            "score_interpretation": outcome.score_interpretation,
            "limitations": outcome.limitations,
        },
        slug,
        version,
    )
    return outcome, str(path)


def build_frame_summary(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "no rows"
    return f"{len(df)} rows × {df.shape[1]} columns"
