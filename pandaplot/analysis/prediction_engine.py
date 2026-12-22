"""
Forecasting engine for a measured series with one X column.

`PredictionEngine.assess` cleans the two columns and checks, for every model,
whether there is enough data. `PredictionEngine.forecast` keeps the last part
of the series aside, fits each candidate model on the rest, measures how well it
forecast the part kept aside, then refits the best model on all points and
forecasts the requested number of steps with a prediction interval.

Every model is fitted on Y rescaled to mean 0 and standard deviation 1 (and the
trend models on X rescaled the same way), so the results do not depend on the
units or offset of either column.

scikit-learn, statsmodels and SciPy take seconds to import, so they are imported
inside the functions that fit a model, never at module level.
`PredictionEngine.load_libraries` makes the same imports ahead of time, for a
caller that must not import them on a worker thread.
"""

import logging
import math
import warnings
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from statistics import NormalDist
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from pandaplot.analysis.prediction_types import (
    FORECAST_INTERVAL_LEVEL,
    FORECAST_MODELS,
    DataAssessment,
    ForecastModel,
    ModelCheck,
    ModelEvaluation,
    PredictionConfig,
    PredictionResult,
    SufficiencyLevel,
)
from pandaplot.utils.errors import UserFacingError

if TYPE_CHECKING:
    from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor

MIN_TEST_POINTS = 2
"""Points always kept aside to check the models, however small the test share."""

MIN_TRAIN_POINTS = 3
"""Points every model needs to learn from at the very least."""

WARNING_FACTOR = 1.5
"""A model whose learning points are below this multiple of its minimum gets a warning."""

NAIVE_MIN_POINTS = 3
SMOOTHING_MIN_POINTS = 10
ARIMA_MIN_POINTS = 30
LAG_MODEL_MIN_ROWS = 20
"""Training rows (points after the first lags) the machine-learning models need."""

_EVEN_SPACING_RTOL = 1e-3
_SIGNIFICANT_DIGITS = 12
_RANDOM_STATE = 0
_ARIMA_MAX_ORDER = 2
_ADF_SIGNIFICANCE = 0.05
_CV_FOLDS = 5


def required_points(model: ForecastModel, config: PredictionConfig) -> int:
    """Return the minimum number of points `model` needs to learn from.

    Args:
        model: The model.
        config: The forecast settings (degree, season length and lags change the minimum).

    Returns:
        The minimum number of learning points.
    """
    season = config.season_length
    minimums: dict[ForecastModel, int] = {
        ForecastModel.NAIVE: NAIVE_MIN_POINTS,
        ForecastModel.LINEAR_TREND: 5 * (config.degree + 1),
        ForecastModel.EXPONENTIAL_SMOOTHING: max(SMOOTHING_MIN_POINTS, 2 * season + 2),
        ForecastModel.ARIMA: ARIMA_MIN_POINTS,
        ForecastModel.RANDOM_FOREST: LAG_MODEL_MIN_ROWS + max(config.n_lags, season),
        ForecastModel.GRADIENT_BOOSTING: LAG_MODEL_MIN_ROWS + max(config.n_lags, season),
    }
    return minimums[model]


def split_sizes(n_points: int, test_fraction: float) -> tuple[int, int]:
    """Return how many points the models learn from and how many are kept aside.

    Args:
        n_points: Usable points.
        test_fraction: Share of the points kept aside, at the end of the series.

    Returns:
        ``(n_train, n_test)``; ``n_test`` is at least `MIN_TEST_POINTS` when there are points.
    """
    if n_points <= 0:
        return 0, 0
    n_test = min(n_points, max(MIN_TEST_POINTS, round(test_fraction * n_points)))
    return n_points - n_test, n_test


@dataclass
class _Series:
    """The usable part of the two columns, sorted by X.

    Attributes:
        x: X values in the column's own type (numbers or dates), with a fresh index.
        y: Y values as floats.
        t: X as floats: the numbers themselves, or seconds since the first date.
        n_rows: Rows in the selected columns.
        n_dropped: Rows skipped because X or Y is missing or not numeric.
        needed_sorting: Whether the rows were not in X order.
        n_repeated: Number of X values equal to the previous one.
        evenly_spaced: Whether consecutive X values are the same distance apart.
        step_description: The X step in words.
        future_x: Returns the X values of the next n steps after the last X value.
    """

    x: pd.Series
    y: np.ndarray
    t: np.ndarray
    n_rows: int
    n_dropped: int
    needed_sorting: bool
    n_repeated: int
    evenly_spaced: bool
    step_description: str
    future_x: Callable[[int], pd.Series]

    def positions(self, x_values: pd.Series) -> np.ndarray:
        """Return `x_values` as floats on the same scale as `t`."""
        return _positions(x_values, self.x)


def _is_datetime(values: pd.Series) -> bool:
    return isinstance(values.dtype, pd.DatetimeTZDtype) or pd.api.types.is_datetime64_any_dtype(values)


def _positions(x_values: pd.Series, reference: pd.Series) -> np.ndarray:
    """Convert X values to floats: numbers as they are, dates as seconds since the first reference date."""
    if _is_datetime(reference):
        if reference.empty:
            return np.array([], dtype=float)
        return ((x_values - reference.iloc[0]) / pd.Timedelta(seconds=1)).to_numpy(dtype=float)
    return x_values.to_numpy(dtype=float, na_value=np.nan)


def _tidy(values: np.ndarray) -> np.ndarray:
    """Round away floating-point noise such as 1.2000000000000002, keeping 12 significant digits."""
    if values.size == 0:
        return values
    magnitude = float(np.max(np.abs(values)))
    if magnitude == 0.0 or not math.isfinite(magnitude):
        return values
    decimals = _SIGNIFICANT_DIGITS - math.floor(math.log10(magnitude)) - 1
    return np.round(values, max(decimals, 0))


def _no_future(_steps: int) -> pd.Series:
    return pd.Series([], dtype=float)


def _prepare(x: pd.Series, y: pd.Series) -> _Series:
    """Keep the rows with a valid X and Y value, sort them by X and describe the X spacing.

    Args:
        x: The X column: numbers or dates. Text that reads as a number is converted.
        y: The Y column. Text that reads as a number is converted; other cells are skipped.

    Returns:
        The usable series.
    """
    n_rows = len(y)
    y_values = pd.to_numeric(y, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    if _is_datetime(x):
        x_values = x.reset_index(drop=True)
        x_valid = x_values.notna().to_numpy()
    else:
        x_values = pd.to_numeric(x, errors="coerce").reset_index(drop=True)
        x_valid = np.isfinite(x_values.to_numpy(dtype=float, na_value=np.nan))
    valid = x_valid & np.isfinite(y_values)

    x_clean = x_values[valid].reset_index(drop=True)
    y_clean = y_values[valid]
    if _is_datetime(x_clean) and not x_clean.empty:
        origin = x_clean.min()
        raw_t = ((x_clean - origin) / pd.Timedelta(seconds=1)).to_numpy(dtype=float)
    else:
        raw_t = x_clean.to_numpy(dtype=float, na_value=np.nan)
    order = np.argsort(raw_t, kind="stable")
    needed_sorting = bool(np.any(np.diff(raw_t) < 0))
    x_sorted = x_clean.iloc[order].reset_index(drop=True)
    y_sorted = y_clean[order]
    t = _positions(x_sorted, x_sorted)
    diffs = np.diff(t)
    n_repeated = int(np.sum(diffs == 0))

    series = _Series(
        x=x_sorted, y=y_sorted, t=t, n_rows=n_rows, n_dropped=int(n_rows - valid.sum()),
        needed_sorting=needed_sorting, n_repeated=n_repeated, evenly_spaced=False,
        step_description="not enough points", future_x=_no_future,
    )
    if len(t) < 2 or n_repeated:
        if n_repeated:
            series.step_description = "some X values repeat"
        return series
    if _is_datetime(x_sorted):
        _describe_date_steps(series, diffs)
    else:
        _describe_number_steps(series, diffs, integer_x=pd.api.types.is_integer_dtype(x_sorted.dtype))
    return series


def _describe_number_steps(series: _Series, diffs: np.ndarray, *, integer_x: bool) -> None:
    step = float(np.median(diffs))
    series.evenly_spaced = bool(np.allclose(diffs, step, rtol=_EVEN_SPACING_RTOL, atol=0.0))
    series.step_description = f"{step:g}" if series.evenly_spaced else f"about {step:g} (the steps differ)"
    last = float(series.t[-1])
    keep_integers = integer_x and step.is_integer() and last.is_integer()

    def future_x(steps: int) -> pd.Series:
        values = last + step * np.arange(1, steps + 1)
        if keep_integers:
            return pd.Series(np.round(values).astype(np.int64))
        return pd.Series(_tidy(values))

    series.future_x = future_x


def _describe_date_steps(series: _Series, diffs: np.ndarray) -> None:
    last = series.x.iloc[-1]
    frequency = None
    if len(series.x) >= 3:
        try:
            frequency = pd.infer_freq(pd.DatetimeIndex(series.x))
        except (TypeError, ValueError):
            frequency = None
    if frequency is not None:
        series.evenly_spaced = True
        series.step_description = f"regular dates (frequency {frequency})"

        def future_by_frequency(steps: int) -> pd.Series:
            return pd.Series(pd.date_range(start=last, periods=steps + 1, freq=frequency)[1:])

        series.future_x = future_by_frequency
        return

    step = float(np.median(diffs))
    step_delta = pd.Timedelta(seconds=step)
    series.evenly_spaced = bool(np.allclose(diffs, step, rtol=_EVEN_SPACING_RTOL, atol=0.0))
    series.step_description = str(step_delta) if series.evenly_spaced else f"about {step_delta} (the steps differ)"

    def future_by_step(steps: int) -> pd.Series:
        return pd.Series([last + step_delta * k for k in range(1, steps + 1)])

    series.future_x = future_by_step


def _assess(series: _Series, config: PredictionConfig, *, same_column: bool = False) -> DataAssessment:
    """Check the prepared series against every model."""
    n_points = len(series.y)
    n_train, n_test = split_sizes(n_points, config.test_fraction)

    issues: list[str] = []
    if same_column:
        issues.append("X and Y are the same column. Choose a different column for X or Y.")
    if n_points == 0:
        issues.append("No row has both a valid X value and a numeric Y value.")
    elif n_train < MIN_TRAIN_POINTS:
        issues.append(
            f"Only {n_points} usable points. At least {MIN_TRAIN_POINTS + MIN_TEST_POINTS} are needed: "
            "some to learn from and some to check the forecast."
        )
    if series.n_repeated:
        issues.append(
            f"{series.n_repeated} X values appear more than once. Each X value must appear only once: "
            "average the repeated rows, or choose another X column."
        )
    if n_points > 0 and float(np.ptp(series.y)) == 0.0:
        issues.append("Y has the same value in every row, so there is nothing to forecast.")
    if n_points > 0 and config.horizon > n_points:
        issues.append(
            f"{config.horizon} steps ahead is further than the {n_points} measured points reach. "
            f"Forecast at most {n_points} steps."
        )

    caveats: list[str] = []
    if series.n_dropped:
        caveats.append(f"{series.n_dropped} rows without a valid X and Y value are skipped.")
    if series.needed_sorting:
        caveats.append("The rows are not in X order; they are sorted by X first.")
    if n_points > 0 and n_points / 2 < config.horizon <= n_points:
        caveats.append("The forecast reaches more than half as far ahead as the data goes back, so it is very uncertain.")

    checks = tuple(_check_model(model, series, config, n_train=n_train, n_test=n_test) for model in FORECAST_MODELS)
    return DataAssessment(
        n_rows=series.n_rows,
        n_points=n_points,
        n_dropped=series.n_dropped,
        n_train=n_train,
        n_test=n_test,
        evenly_spaced=series.evenly_spaced,
        step_description=series.step_description,
        issues=tuple(issues),
        warnings=tuple(caveats),
        checks=checks,
    )


def _check_model(model: ForecastModel, series: _Series, config: PredictionConfig, *, n_train: int, n_test: int) -> ModelCheck:
    required = required_points(model, config)
    if FORECAST_MODELS[model].needs_even_spacing and not series.evenly_spaced and len(series.y) >= 2:
        return ModelCheck(model, SufficiencyLevel.BLOCKED, "Needs evenly spaced X values; the steps between X values differ.", required)
    if n_train < required:
        return ModelCheck(
            model,
            SufficiencyLevel.BLOCKED,
            f"Needs at least {required} points to learn from; {n_train} are left after keeping {n_test} aside to check the forecast.",
            required,
        )
    if n_train < WARNING_FACTOR * required:
        return ModelCheck(
            model,
            SufficiencyLevel.WARNING,
            f"Only {n_train} points to learn from (the minimum is {required}), so the result may be unreliable.",
            required,
        )
    return ModelCheck(model, SufficiencyLevel.OK, "", required)


# ----------------------------------------------------------------------
# Models. Each fitter takes X positions `t` and standardized Y values `z` and
# returns a _Fit whose predict(t_future) gives (mean, lower, upper) in the same
# standardized units.
# ----------------------------------------------------------------------

Prediction = tuple[np.ndarray, np.ndarray, np.ndarray]


@dataclass
class _Fit:
    detail: str
    predict: Callable[[np.ndarray], Prediction]


@contextmanager
def _quiet() -> Generator[None]:
    """Silence the convergence and frequency warnings statsmodels and scikit-learn print while fitting."""
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        yield


def _normal_quantile(level: float) -> float:
    return NormalDist().inv_cdf((1.0 + level) / 2.0)


def _standardize(values: np.ndarray) -> tuple[np.ndarray, float, float]:
    center = float(np.mean(values))
    spread = float(np.std(values))
    if not spread > 0.0:
        spread = 1.0
    return (values - center) / spread, center, spread


def _random_walk_band(mean: np.ndarray, step_sd: float, level: float) -> Prediction:
    """Widen the band like the error of a random walk: by the square root of the number of steps ahead."""
    half = _normal_quantile(level) * step_sd * np.sqrt(np.arange(1, len(mean) + 1))
    return mean, mean - half, mean + half


def _fit_naive(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    last = float(z[-1])
    step_sd = float(np.std(np.diff(z), ddof=1)) if len(z) > 2 else 0.0

    def predict(t_future: np.ndarray) -> Prediction:
        return _random_walk_band(np.full(len(t_future), last), step_sd, level)

    return _Fit(FORECAST_MODELS[ForecastModel.NAIVE].label, predict)


def _powers(u: np.ndarray, degree: int) -> np.ndarray:
    return np.column_stack([u**power for power in range(1, degree + 1)])


def _fit_trend(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    from scipy.stats import t as student_t
    from sklearn.linear_model import LinearRegression

    degree = config.degree
    u, t_center, t_spread = _standardize(t)
    features = _powers(u, degree)
    regression = LinearRegression().fit(features, z)
    residuals = z - regression.predict(features)
    dof = len(z) - (degree + 1)
    residual_sd = math.sqrt(float(np.sum(residuals**2)) / dof) if dof > 0 else 0.0
    design = np.column_stack([np.ones(len(u)), features])
    inverse = np.linalg.pinv(design.T @ design)
    quantile = float(student_t.ppf((1.0 + level) / 2.0, max(dof, 1)))

    def predict(t_future: np.ndarray) -> Prediction:
        future_features = _powers((t_future - t_center) / t_spread, degree)
        mean = regression.predict(future_features)
        future_design = np.column_stack([np.ones(len(t_future)), future_features])
        leverage = np.einsum("ij,jk,ik->i", future_design, inverse, future_design)
        half = quantile * residual_sd * np.sqrt(1.0 + leverage)
        return mean, mean - half, mean + half

    detail = "Straight trend line" if degree == 1 else f"Polynomial trend (degree {degree})"
    return _Fit(detail, predict)


def _fit_smoothing(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel

    season = config.season_length
    seasonal = "add" if season >= 2 else None
    # statsmodels 0.15 needs a pandas Series here: get_prediction() fails on a plain array.
    model = ETSModel(pd.Series(z), error="add", trend="add", seasonal=seasonal, seasonal_periods=season if seasonal else None)
    with _quiet():
        fitted = model.fit(disp=False)
    n_points = len(z)

    def predict(t_future: np.ndarray) -> Prediction:
        with _quiet():
            frame = fitted.get_prediction(start=n_points, end=n_points + len(t_future) - 1).summary_frame(alpha=1.0 - level)
        return frame["mean"].to_numpy(dtype=float), frame["pi_lower"].to_numpy(dtype=float), frame["pi_upper"].to_numpy(dtype=float)

    detail = "Holt-Winters, additive trend" + (f", season of {season} steps" if seasonal else "")
    return _Fit(detail, predict)


def _differencing_order(z: np.ndarray) -> int:
    """Return 0 if the augmented Dickey-Fuller test finds the series stationary, otherwise 1."""
    from statsmodels.tsa.stattools import adfuller

    try:
        with _quiet():
            p_value = adfuller(z, result_object=True).pvalue
    except (ValueError, np.linalg.LinAlgError):
        return 1
    return 0 if p_value < _ADF_SIGNIFICANCE else 1


def _fit_arima(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    from statsmodels.tsa.arima.model import ARIMA

    d = _differencing_order(z)
    best = None
    for p in range(_ARIMA_MAX_ORDER + 1):
        for q in range(_ARIMA_MAX_ORDER + 1):
            try:
                with _quiet():
                    fitted = ARIMA(pd.Series(z), order=(p, d, q), trend="c" if d == 0 else "t").fit()
            except (ValueError, np.linalg.LinAlgError):
                continue
            if math.isfinite(fitted.aic) and (best is None or fitted.aic < best[0].aic):
                best = (fitted, p, q)
    if best is None:
        raise UserFacingError("ARIMA could not be fitted to this series.")
    fitted, p, q = best

    def predict(t_future: np.ndarray) -> Prediction:
        with _quiet():
            forecast = fitted.get_forecast(len(t_future))
            bounds = np.asarray(forecast.conf_int(alpha=1.0 - level), dtype=float)
        return np.asarray(forecast.predicted_mean, dtype=float), bounds[:, 0], bounds[:, 1]

    return _Fit(f"ARIMA({p}, {d}, {q})", predict)


def _lags(config: PredictionConfig) -> tuple[int, ...]:
    lags = tuple(range(1, config.n_lags + 1))
    if config.season_length > config.n_lags:
        lags += (config.season_length,)
    return lags


def _random_forest() -> "RandomForestRegressor":
    from sklearn.ensemble import RandomForestRegressor

    return RandomForestRegressor(n_estimators=100, min_samples_leaf=2, random_state=_RANDOM_STATE, n_jobs=1)


def _gradient_boosting() -> "GradientBoostingRegressor":
    from sklearn.ensemble import GradientBoostingRegressor

    return GradientBoostingRegressor(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=_RANDOM_STATE)


def _fit_lag_model(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float, *, model: ForecastModel) -> _Fit:
    """Fit a tree model on the previous values of the series after removing its straight-line trend.

    Trees cannot extend a trend beyond the values they have seen, so the trend is
    removed first and added back to the forecast. The forecast is recursive: each
    predicted value becomes a lag of the next step. The band uses the error of
    one-step predictions on held-out folds, widened like a random walk.
    """
    from sklearn.model_selection import KFold, cross_val_predict

    build = _random_forest if model is ForecastModel.RANDOM_FOREST else _gradient_boosting
    u, t_center, t_spread = _standardize(t)
    slope, intercept = np.polyfit(u, z, 1)
    remainder = z - (intercept + slope * u)

    lags = _lags(config)
    max_lag = max(lags)
    features = np.column_stack([remainder[max_lag - lag: len(remainder) - lag] for lag in lags])
    target = remainder[max_lag:]
    with _quiet():
        held_out = cross_val_predict(build(), features, target, cv=KFold(n_splits=min(_CV_FOLDS, len(target))))
        regressor = build().fit(features, target)
    step_sd = math.sqrt(float(np.mean((target - held_out) ** 2)))

    def predict(t_future: np.ndarray) -> Prediction:
        history = list(remainder)
        steps: list[float] = []
        with _quiet():
            for _ in range(len(t_future)):
                value = float(regressor.predict(np.array([[history[-lag] for lag in lags]]))[0])
                history.append(value)
                steps.append(value)
        trend = intercept + slope * (t_future - t_center) / t_spread
        return _random_walk_band(trend + np.array(steps), step_sd, level)

    lag_text = f"lags 1-{config.n_lags}" if config.n_lags > 1 else "lag 1"
    if config.season_length > config.n_lags:
        lag_text += f" and {config.season_length}"
    name = "Random forest" if model is ForecastModel.RANDOM_FOREST else "Gradient boosting"
    return _Fit(f"{name} on the detrended series, {lag_text}", predict)


def _fit_random_forest(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    return _fit_lag_model(t, z, config, level, model=ForecastModel.RANDOM_FOREST)


def _fit_gradient_boosting(t: np.ndarray, z: np.ndarray, config: PredictionConfig, level: float) -> _Fit:
    return _fit_lag_model(t, z, config, level, model=ForecastModel.GRADIENT_BOOSTING)


_FITTERS: dict[ForecastModel, Callable[[np.ndarray, np.ndarray, PredictionConfig, float], _Fit]] = {
    ForecastModel.NAIVE: _fit_naive,
    ForecastModel.LINEAR_TREND: _fit_trend,
    ForecastModel.EXPONENTIAL_SMOOTHING: _fit_smoothing,
    ForecastModel.ARIMA: _fit_arima,
    ForecastModel.RANDOM_FOREST: _fit_random_forest,
    ForecastModel.GRADIENT_BOOSTING: _fit_gradient_boosting,
}


def _load_nothing() -> None:
    """The naive forecast needs only NumPy."""


def _load_trend_libraries() -> None:
    from scipy.stats import t  # noqa: F401
    from sklearn.linear_model import LinearRegression  # noqa: F401


def _load_smoothing_libraries() -> None:
    from statsmodels.tsa.exponential_smoothing.ets import ETSModel  # noqa: F401


def _load_arima_libraries() -> None:
    from statsmodels.base import covtype  # noqa: F401 -- statsmodels imports it inside ARIMA.fit()
    from statsmodels.tsa.arima.model import ARIMA  # noqa: F401
    from statsmodels.tsa.stattools import adfuller  # noqa: F401


def _load_lag_model_libraries() -> None:
    from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor  # noqa: F401
    from sklearn.model_selection import KFold, cross_val_predict  # noqa: F401


# The imports each fitter above makes, including the ones a library makes only while fitting,
# so that after `load_libraries` a fitter imports nothing.
_LIBRARY_LOADERS: dict[ForecastModel, Callable[[], None]] = {
    ForecastModel.NAIVE: _load_nothing,
    ForecastModel.LINEAR_TREND: _load_trend_libraries,
    ForecastModel.EXPONENTIAL_SMOOTHING: _load_smoothing_libraries,
    ForecastModel.ARIMA: _load_arima_libraries,
    ForecastModel.RANDOM_FOREST: _load_lag_model_libraries,
    ForecastModel.GRADIENT_BOOSTING: _load_lag_model_libraries,
}


def _fit_and_predict(
    model: ForecastModel, t: np.ndarray, y: np.ndarray, t_future: np.ndarray, config: PredictionConfig, level: float,
) -> tuple[str, np.ndarray, np.ndarray, np.ndarray]:
    """Fit `model` on (t, y) and predict at `t_future`, in the units of y.

    Raises:
        UserFacingError: If the model produces a value that is not a finite number.
    """
    z, center, spread = _standardize(y)
    fit = _FITTERS[model](t, z, config, level)
    mean, lower, upper = fit.predict(t_future)
    values = [center + spread * np.asarray(part, dtype=float) for part in (mean, lower, upper)]
    if not all(np.all(np.isfinite(part)) for part in values):
        raise UserFacingError(f"{FORECAST_MODELS[model].label} produced values that are not numbers.")
    return fit.detail, values[0], values[1], values[2]


class PredictionEngine:
    """Checks data for forecasting and forecasts a series with the best of several models."""

    logger = logging.getLogger("PredictionEngine")

    @staticmethod
    def assess(x: pd.Series, y: pd.Series, config: PredictionConfig) -> DataAssessment:
        """Check whether the two columns hold enough data for each model.

        Cheap enough to run on every change of the panel's inputs.

        Args:
            x: The X column (numbers or dates).
            y: The Y column.
            config: The forecast settings.

        Returns:
            The data check.
        """
        return _assess(_prepare(x, y), config, same_column=_same_column(x, y))

    @staticmethod
    def load_libraries(models: Iterable[ForecastModel]) -> None:
        """Import the libraries that fitting `models` needs.

        Call it on the main thread before running `forecast` on a worker thread, so the
        worker only computes. Importing scikit-learn on a worker thread while the Qt
        event loop runs has crashed the process (a segmentation fault, with the worker
        inside PySide's import hook). The first call takes about half a second; later
        calls return at once.

        Args:
            models: The models a forecast will try.

        Raises:
            ImportError: If a library is not installed.
        """
        for loader in dict.fromkeys(_LIBRARY_LOADERS[model] for model in models):
            loader()

    @staticmethod
    def forecast(x: pd.Series, y: pd.Series, config: PredictionConfig) -> PredictionResult:
        """Compare the candidate models and forecast with the best one.

        Args:
            x: The X column (numbers or dates). Its name is the X label of the result.
            y: The Y column. Its name is the Y label of the result.
            config: The forecast settings.

        Returns:
            The forecast.

        Raises:
            UserFacingError: If the data stops every candidate model, or no candidate could be fitted.
        """
        series = _prepare(x, y)
        assessment = _assess(series, config, same_column=_same_column(x, y))
        if assessment.issues:
            raise UserFacingError(assessment.issues[0])
        candidates = assessment.usable_models(config.models)
        if not candidates:
            reasons = " ".join(f"{FORECAST_MODELS[model].label}: {assessment.check_for(model).message}" for model in config.models)
            raise UserFacingError(f"None of the chosen models can run on this data. {reasons}")

        level = FORECAST_INTERVAL_LEVEL
        evaluations = [PredictionEngine._evaluate(model, series, config, assessment.n_train, level) for model in candidates]
        succeeded = sorted((e for e in evaluations if e.succeeded), key=lambda e: e.rmse if e.rmse is not None else math.inf)
        failed = [e for e in evaluations if not e.succeeded]
        if not succeeded:
            raise UserFacingError(f"None of the chosen models could be fitted to this data. {failed[0].error}")
        best = succeeded[0]

        x_future = series.future_x(config.horizon)
        try:
            detail, mean, lower, upper = _fit_and_predict(best.model, series.t, series.y, series.positions(x_future), config, level)
        except UserFacingError:
            raise
        except Exception as error:
            PredictionEngine.logger.exception("Final fit of %s failed", best.model.value)
            label = FORECAST_MODELS[best.model].label
            raise UserFacingError(f"{label} could not be fitted to all the data.") from error

        return PredictionResult(
            x_label=x.name,
            y_label=y.name,
            config=config,
            assessment=assessment,
            evaluations=tuple(succeeded + failed),
            model=best.model,
            model_detail=detail,
            x_observed=series.x,
            y_observed=series.y,
            x_forecast=x_future,
            forecast=mean,
            lower=lower,
            upper=upper,
            interval_level=level,
        )

    @staticmethod
    def _evaluate(model: ForecastModel, series: _Series, config: PredictionConfig, n_train: int, level: float) -> ModelEvaluation:
        """Fit `model` on the first `n_train` points and measure its forecast of the rest."""
        label = FORECAST_MODELS[model].label
        y_train, y_test = series.y[:n_train], series.y[n_train:]
        try:
            detail, mean, _, _ = _fit_and_predict(model, series.t[:n_train], y_train, series.t[n_train:], config, level)
        except UserFacingError as error:
            return ModelEvaluation(model, label, error=str(error))
        except Exception:  # noqa: BLE001 -- a model that cannot be fitted is reported and the other candidates still run
            PredictionEngine.logger.exception("Fitting %s for validation failed", model.value)
            return ModelEvaluation(model, label, error=f"{label} could not be fitted to this data.")

        errors = y_test - mean
        mae = float(np.mean(np.abs(errors)))
        rmse = math.sqrt(float(np.mean(errors**2)))
        mape = float(np.mean(np.abs(errors) / np.abs(y_test)) * 100.0) if np.all(y_test != 0) else None
        scale = float(np.mean(np.abs(np.diff(y_train)))) if len(y_train) > 1 else 0.0
        mase = mae / scale if scale > 0 else None
        return ModelEvaluation(model, detail, mae=mae, rmse=rmse, mape=mape, mase=mase)


def _same_column(x: pd.Series, y: pd.Series) -> bool:
    """Whether X and Y carry the same label, so the result table could not hold both."""
    return x.name == y.name
