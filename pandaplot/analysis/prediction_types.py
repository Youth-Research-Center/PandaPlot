"""
Types and metadata for forecasting a measured series.

A forecast takes one X column (time, or any evenly growing measurement axis)
and one numeric Y column, learns how Y develops along X, and continues it a
number of steps past the last X value. This module defines the catalog of
forecasting models with the metadata the guided UI needs, the configuration of
one forecast, the data check that tells the user whether there is enough data
for each model, and the result container.

It imports only NumPy and pandas, so the panel can use it at startup; the
modelling libraries (scikit-learn, statsmodels) are loaded by
``prediction_engine`` when a forecast actually runs.
"""

from collections.abc import Hashable
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
import pandas as pd

FORECAST_INTERVAL_LEVEL = 0.95
"""Probability that the prediction interval is meant to cover (95 %)."""


class ForecastModel(Enum):
    """Supported forecasting models."""

    NAIVE = "naive"
    LINEAR_TREND = "linear_trend"
    EXPONENTIAL_SMOOTHING = "exponential_smoothing"
    ARIMA = "arima"
    RANDOM_FOREST = "random_forest"
    GRADIENT_BOOSTING = "gradient_boosting"


class SufficiencyLevel(Enum):
    """How well the data supports a model."""

    OK = "ok"
    WARNING = "warning"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class ForecastModelInfo:
    """Static metadata describing a forecasting model.

    Attributes:
        model: The model this entry describes.
        label: Display name.
        description: One or two sentences for the panel.
        needs_even_spacing: Whether the model counts steps instead of X values, so
            the X values must be evenly spaced.
        uses_degree: Whether the polynomial degree setting applies.
        uses_season: Whether the season length setting applies.
        uses_lags: Whether the number of lags setting applies.
    """

    model: ForecastModel
    label: str
    description: str
    needs_even_spacing: bool
    uses_degree: bool = False
    uses_season: bool = False
    uses_lags: bool = False


FORECAST_MODELS: dict[ForecastModel, ForecastModelInfo] = {
    ForecastModel.NAIVE: ForecastModelInfo(
        model=ForecastModel.NAIVE,
        label="Naive (last value)",
        description=(
            "Repeats the last measured value. It is the baseline every other model has to beat: "
            "a model that does worse than this has not learned anything useful."
        ),
        needs_even_spacing=False,
    ),
    ForecastModel.LINEAR_TREND: ForecastModelInfo(
        model=ForecastModel.LINEAR_TREND,
        label="Trend line (regression)",
        description=(
            "Fits a straight line, or a polynomial curve of the chosen degree, through all points and extends it. "
            "Good for steady growth or decline; it ignores repeating patterns."
        ),
        needs_even_spacing=False,
        uses_degree=True,
    ),
    ForecastModel.EXPONENTIAL_SMOOTHING: ForecastModelInfo(
        model=ForecastModel.EXPONENTIAL_SMOOTHING,
        label="Exponential smoothing (Holt-Winters)",
        description=(
            "Follows the level and trend of the series, giving recent points more weight than old ones. "
            "With a season length it also repeats a seasonal pattern."
        ),
        needs_even_spacing=True,
        uses_season=True,
    ),
    ForecastModel.ARIMA: ForecastModelInfo(
        model=ForecastModel.ARIMA,
        label="ARIMA",
        description=(
            "A classic statistical time-series model that predicts each value from the previous values and the "
            "previous errors. PandaPlot tries several small ARIMA models and keeps the best one."
        ),
        needs_even_spacing=True,
    ),
    ForecastModel.RANDOM_FOREST: ForecastModelInfo(
        model=ForecastModel.RANDOM_FOREST,
        label="Random forest (machine learning)",
        description=(
            "A machine-learning model that learns how each value follows from the previous few values (lags), "
            "after removing the straight-line trend. It can learn irregular patterns but needs more data."
        ),
        needs_even_spacing=True,
        uses_season=True,
        uses_lags=True,
    ),
    ForecastModel.GRADIENT_BOOSTING: ForecastModelInfo(
        model=ForecastModel.GRADIENT_BOOSTING,
        label="Gradient boosting (machine learning)",
        description=(
            "Like the random forest, it learns from the previous values (lags) after removing the trend, but builds "
            "its trees one after another, each correcting the errors of the previous ones."
        ),
        needs_even_spacing=True,
        uses_season=True,
        uses_lags=True,
    ),
}


@dataclass(frozen=True)
class PredictionConfig:
    """Settings of one forecast.

    Attributes:
        models: Candidate models. Each is checked on the last part of the data;
            the one with the lowest error makes the forecast.
        horizon: Number of steps to forecast past the last X value.
        test_fraction: Share of the points, at the end of the series, kept aside to
            check the models.
        degree: Polynomial degree of the trend line.
        season_length: Number of steps in one seasonal cycle; 0 for no season.
        n_lags: Number of previous values the machine-learning models learn from.
    """

    models: tuple[ForecastModel, ...]
    horizon: int = 10
    test_fraction: float = 0.2
    degree: int = 1
    season_length: int = 0
    n_lags: int = 5

    def __post_init__(self) -> None:
        """Validate the settings.

        Raises:
            ValueError: If a setting is out of range or the model list is empty or repeats a model.
        """
        if not self.models:
            raise ValueError("PredictionConfig needs at least one model")
        if len(set(self.models)) != len(self.models):
            raise ValueError("PredictionConfig models must not repeat")
        if self.horizon < 1:
            raise ValueError("horizon must be at least 1")
        if not 0.0 < self.test_fraction < 1.0:
            raise ValueError("test_fraction must be between 0 and 1")
        if self.degree < 1:
            raise ValueError("degree must be at least 1")
        if self.season_length < 0 or self.season_length == 1:
            raise ValueError("season_length must be 0 (no season) or at least 2")
        if self.n_lags < 1:
            raise ValueError("n_lags must be at least 1")


@dataclass(frozen=True)
class ModelCheck:
    """Whether the data is enough for one model.

    Attributes:
        model: The checked model.
        level: OK, WARNING (usable with a caveat) or BLOCKED (cannot run).
        message: The caveat or the reason; empty when OK.
        required_points: Minimum number of points the model needs to learn from.
    """

    model: ForecastModel
    level: SufficiencyLevel
    message: str
    required_points: int


@dataclass(frozen=True)
class DataAssessment:
    """The data check shown before a forecast runs.

    Attributes:
        n_rows: Rows in the selected columns.
        n_points: Usable points: rows with a valid X and Y value.
        n_dropped: Rows skipped because X or Y is missing or not numeric.
        n_train: Points the models learn from while they are checked.
        n_test: Points at the end kept aside to check the models.
        evenly_spaced: Whether consecutive X values are the same distance apart.
        step_description: The X step in words, for the panel.
        issues: Problems that stop every model.
        warnings: Caveats that apply to every model.
        checks: One check per model, in catalog order.
    """

    n_rows: int
    n_points: int
    n_dropped: int
    n_train: int
    n_test: int
    evenly_spaced: bool
    step_description: str
    issues: tuple[str, ...]
    warnings: tuple[str, ...]
    checks: tuple[ModelCheck, ...]

    def check_for(self, model: ForecastModel) -> ModelCheck:
        """Return the check of `model`.

        Raises:
            KeyError: If the assessment has no check for `model`.
        """
        for check in self.checks:
            if check.model is model:
                return check
        raise KeyError(model)

    def usable_models(self, models: tuple[ForecastModel, ...]) -> tuple[ForecastModel, ...]:
        """Return the models of `models` that can run on this data, in the given order."""
        if self.issues:
            return ()
        return tuple(model for model in models if self.check_for(model).level is not SufficiencyLevel.BLOCKED)


@dataclass(frozen=True)
class ModelEvaluation:
    """How well one model forecast the points kept aside for checking.

    Errors are in the units of Y. MAPE is None when a checked value is zero, MASE when
    the series never changes between steps.

    Attributes:
        model: The evaluated model.
        detail: The fitted variant, e.g. ``ARIMA(1, 1, 0)``.
        mae: Mean absolute error.
        rmse: Root mean squared error.
        mape: Mean absolute percentage error, in percent.
        mase: Mean absolute scaled error: MAE divided by the average step-to-step change
            of the learning part. Below 1 the model beats repeating the previous value.
        error: Why the model could not be fitted; empty when it was.
    """

    model: ForecastModel
    detail: str
    mae: float | None = None
    rmse: float | None = None
    mape: float | None = None
    mase: float | None = None
    error: str = ""

    @property
    def succeeded(self) -> bool:
        """Whether the model was fitted and checked."""
        return not self.error


@dataclass
class PredictionResult:
    """A finished forecast.

    Attributes:
        x_label: Label of the X column.
        y_label: Label of the Y column.
        config: The settings the forecast ran with.
        assessment: The data check of the input.
        evaluations: One evaluation per candidate model, best first; models that
            could not be fitted come last.
        model: The model that made the forecast.
        model_detail: The fitted variant of `model`, e.g. ``ARIMA(1, 1, 0)``.
        x_observed: The usable X values, sorted, in the column's own type.
        y_observed: The Y values matching `x_observed`.
        x_forecast: X values of the forecast steps, in the column's own type.
        forecast: Forecast values.
        lower: Lower bound of the prediction interval.
        upper: Upper bound of the prediction interval.
        interval_level: Probability the interval is meant to cover.
    """

    x_label: Hashable
    y_label: Hashable
    config: PredictionConfig
    assessment: DataAssessment
    evaluations: tuple[ModelEvaluation, ...]
    model: ForecastModel
    model_detail: str
    x_observed: pd.Series
    y_observed: np.ndarray
    x_forecast: pd.Series
    forecast: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    interval_level: float = field(default=FORECAST_INTERVAL_LEVEL, kw_only=True)

    def column_names(self) -> tuple[str, str, str]:
        """Return the names of the forecast, lower and upper columns.

        Each is made unique against the X and Y labels, which keep their raw value.
        """
        percent = f"{self.interval_level * 100:g}%"
        taken = {str(self.x_label), str(self.y_label)}
        names: list[str] = []
        for base in (f"{self.y_label} forecast", f"{self.y_label} lower {percent}", f"{self.y_label} upper {percent}"):
            name = base
            counter = 2
            while name in taken:
                name = f"{base} ({counter})"
                counter += 1
            taken.add(name)
            names.append(name)
        return names[0], names[1], names[2]

    def to_dataframe(self) -> pd.DataFrame:
        """Return the forecast as a table.

        The measured rows come first (X and Y filled, forecast columns empty), followed by one row per
        forecast step (X and the forecast columns filled, Y empty), so both can be plotted against X.
        """
        forecast_name, lower_name, upper_name = self.column_names()
        n_observed = len(self.y_observed)
        n_forecast = len(self.forecast)
        empty_observed = np.full(n_observed, np.nan)
        x_values = pd.concat(
            [self.x_observed.reset_index(drop=True), self.x_forecast.reset_index(drop=True)], ignore_index=True
        )
        return pd.DataFrame({
            self.x_label: x_values,
            self.y_label: np.concatenate([self.y_observed, np.full(n_forecast, np.nan)]),
            forecast_name: np.concatenate([empty_observed, self.forecast]),
            lower_name: np.concatenate([empty_observed, self.lower]),
            upper_name: np.concatenate([empty_observed, self.upper]),
        })

    def result_name(self) -> str:
        """Return the default name of the dataset that stores this forecast."""
        return f"{self.y_label} forecast ({FORECAST_MODELS[self.model].label})"
