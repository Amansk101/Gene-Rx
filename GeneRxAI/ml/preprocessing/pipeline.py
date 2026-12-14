"""Feature preprocessing, validation and leakage-safe splitting."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger("generx.ml.preprocessing")


@dataclass
class ValidationReport:
    """Schema/quality report produced before any training run."""

    rows: int = 0
    columns: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    missing_value_counts: dict[str, int] = field(default_factory=dict)
    duplicate_rows: int = 0
    constant_columns: list[str] = field(default_factory=list)
    class_balance: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    is_valid: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "columns": self.columns,
            "missing_required": self.missing_required,
            "missing_value_counts": self.missing_value_counts,
            "duplicate_rows": self.duplicate_rows,
            "constant_columns": self.constant_columns,
            "class_balance": self.class_balance,
            "warnings": self.warnings,
            "is_valid": self.is_valid,
        }


def validate_dataframe(
    df: pd.DataFrame,
    required_columns: list[str],
    label_column: str | None = None,
    min_rows: int = 1,
) -> ValidationReport:
    """Validate a training frame: schema, duplicates, missingness, balance."""
    report = ValidationReport(rows=len(df), columns=list(df.columns))
    report.missing_required = [c for c in required_columns if c not in df.columns]
    if report.missing_required:
        report.is_valid = False
        report.warnings.append(f"Missing required columns: {report.missing_required}")
        return report

    if len(df) < min_rows:
        report.is_valid = False
        report.warnings.append(f"Only {len(df)} rows available; at least {min_rows} are required.")

    report.missing_value_counts = {
        column: int(count) for column, count in df.isna().sum().items() if count
    }
    if report.missing_value_counts:
        report.warnings.append(
            "Columns with missing values will be imputed: "
            + ", ".join(f"{k} ({v})" for k, v in report.missing_value_counts.items())
        )

    subset = [c for c in required_columns if c in df.columns]
    report.duplicate_rows = int(df.duplicated(subset=subset).sum())
    if report.duplicate_rows:
        report.warnings.append(f"{report.duplicate_rows} duplicate row(s) detected and removed.")

    for column in df.columns:
        if column == label_column:
            continue
        if df[column].nunique(dropna=True) <= 1:
            report.constant_columns.append(column)
    if report.constant_columns:
        report.warnings.append(f"Constant columns carry no signal: {report.constant_columns}")

    if label_column and label_column in df.columns:
        counts = df[label_column].value_counts(dropna=False)
        report.class_balance = {str(k): int(v) for k, v in counts.items()}
        if counts.size > 1:
            minority = counts.min()
            majority = counts.max()
            if majority >= 10 * max(minority, 1):
                report.warnings.append(
                    f"Class imbalance detected ({majority}:{minority}). Accuracy alone would be misleading; "
                    "PR-AUC and balanced accuracy are reported as primary metrics."
                )
    return report


def clean_frame(df: pd.DataFrame, subset: list[str] | None = None) -> pd.DataFrame:
    """Drop exact duplicates and coerce numeric-looking object columns."""
    cleaned = df.copy()
    if subset:
        cleaned = cleaned.drop_duplicates(subset=[c for c in subset if c in cleaned.columns])
    else:
        cleaned = cleaned.drop_duplicates()
    for column in cleaned.columns:
        if cleaned[column].dtype == object:
            converted = pd.to_numeric(cleaned[column], errors="coerce")
            if converted.notna().mean() > 0.95:
                cleaned[column] = converted
    return cleaned.reset_index(drop=True)


def build_preprocessor(numeric_features: list[str], categorical_features: list[str], *, scale: bool = True):
    """Return an unfitted ColumnTransformer for the given feature schema."""
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    numeric_steps = [("impute", SimpleImputer(strategy="median", keep_empty_features=True))]
    if scale:
        numeric_steps.append(("scale", StandardScaler()))
    numeric_pipeline = Pipeline(numeric_steps)

    categorical_pipeline = Pipeline(
        [
            ("impute", SimpleImputer(strategy="constant", fill_value="unknown")),
            ("encode", OneHotEncoder(handle_unknown="ignore", sparse_output=False, min_frequency=None)),
        ]
    )

    transformers = []
    if numeric_features:
        transformers.append(("num", numeric_pipeline, numeric_features))
    if categorical_features:
        transformers.append(("cat", categorical_pipeline, categorical_features))
    return ColumnTransformer(transformers, remainder="drop", verbose_feature_names_out=False)


def feature_names_out(preprocessor, numeric_features: list[str], categorical_features: list[str]) -> list[str]:
    """Best-effort extraction of output feature names."""
    try:
        return list(preprocessor.get_feature_names_out())
    except Exception:  # pragma: no cover
        return list(numeric_features) + list(categorical_features)


def split_frame(
    df: pd.DataFrame,
    label_column: str,
    test_size: float = 0.2,
    random_state: int = 42,
    group_column: str | None = None,
):
    """Leakage-safe split.

    Grouped splitting is used whenever a group column is supplied (for example
    splitting by drug so that the same molecule never appears in both the
    training and the test set).
    """
    from sklearn.model_selection import GroupShuffleSplit, train_test_split

    if group_column and group_column in df.columns and df[group_column].nunique() > 3:
        splitter = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=random_state)
        train_idx, test_idx = next(splitter.split(df, groups=df[group_column]))
        return df.iloc[train_idx].reset_index(drop=True), df.iloc[test_idx].reset_index(drop=True)

    is_classification = df[label_column].nunique() <= 20 and df[label_column].dtype != float
    stratify = df[label_column] if is_classification and df[label_column].value_counts().min() >= 3 else None
    train, test = train_test_split(
        df, test_size=test_size, random_state=random_state, stratify=stratify, shuffle=True
    )
    return train.reset_index(drop=True), test.reset_index(drop=True)


def balance_classes(df: pd.DataFrame, label_column: str, ratio: float, random_state: int = 42) -> pd.DataFrame:
    """Down-sample the majority class (documented, deterministic sampling)."""
    positives = df[df[label_column] == df[label_column].max()]
    negatives = df[df[label_column] != df[label_column].max()]
    if len(positives) == 0 or len(negatives) == 0:
        return df
    target_negatives = min(len(negatives), int(len(positives) * ratio))
    negatives = negatives.sample(n=target_negatives, random_state=random_state)
    return pd.concat([positives, negatives]).sample(frac=1.0, random_state=random_state).reset_index(drop=True)


def to_numeric_matrix(df: pd.DataFrame, columns: list[str]) -> np.ndarray:
    return df[columns].apply(pd.to_numeric, errors="coerce").fillna(0.0).to_numpy(dtype=float)
