"""Tests for PredictionEngine: the data check and the forecast."""

import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import (
    FORECAST_MODELS,
    ForecastModel,
    PredictionConfig,
    PredictionEngine,
    SufficiencyLevel,
    prediction_engine,
)
from pandaplot.analysis.prediction_engine import (
    ARIMA_MIN_POINTS,
    LAG_MODEL_MIN_ROWS,
    SMOOTHING_MIN_POINTS,
    required_points,
    split_sizes,
)
from pandaplot.utils.errors import UserFacingError

ALL_MODELS = tuple(FORECAST_MODELS)


def _config(*models: ForecastModel, **settings) -> PredictionConfig:
    return PredictionConfig(models=models or ALL_MODELS, **settings)


def _line(n: int, *, start: float = 0.0, step: float = 1.0, slope: float = 2.0, offset: float = 5.0, noise: float = 0.05):
    rng = np.random.default_rng(3)
    x = start + step * np.arange(n)
    y = offset + slope * (x - start) + rng.normal(0.0, noise, n)
    return pd.Series(x, name="x"), pd.Series(y, name="y")


def _monthly_seasonal(n: int = 120):
    rng = np.random.default_rng(1)
    steps = np.arange(n)
    x = pd.Series(pd.date_range("2015-01-31", periods=n, freq="ME"), name="month")
    y = pd.Series(10 + 0.5 * steps + 3 * np.sin(2 * np.pi * steps / 12) + rng.normal(0, 0.3, n), name="sales")
    return x, y


def _seasonal_truth(start: int, count: int) -> np.ndarray:
    steps = np.arange(start, start + count)
    return 10 + 0.5 * steps + 3 * np.sin(2 * np.pi * steps / 12)


class TestRequiredPoints:
    def test_minimums_follow_the_settings(self):
        assert required_points(ForecastModel.NAIVE, _config()) == 3
        assert required_points(ForecastModel.LINEAR_TREND, _config(degree=1)) == 10
        assert required_points(ForecastModel.LINEAR_TREND, _config(degree=3)) == 20
        assert required_points(ForecastModel.EXPONENTIAL_SMOOTHING, _config()) == SMOOTHING_MIN_POINTS
        assert required_points(ForecastModel.EXPONENTIAL_SMOOTHING, _config(season_length=12)) == 26
        assert required_points(ForecastModel.ARIMA, _config()) == ARIMA_MIN_POINTS
        assert required_points(ForecastModel.RANDOM_FOREST, _config(n_lags=5)) == LAG_MODEL_MIN_ROWS + 5
        assert required_points(ForecastModel.GRADIENT_BOOSTING, _config(n_lags=5, season_length=12)) == LAG_MODEL_MIN_ROWS + 12

    @pytest.mark.parametrize(
        ("n_points", "fraction", "expected"),
        [(0, 0.2, (0, 0)), (5, 0.2, (3, 2)), (100, 0.2, (80, 20)), (120, 0.25, (90, 30)), (7, 0.1, (5, 2))],
    )
    def test_split_keeps_at_least_two_points_aside(self, n_points, fraction, expected):
        assert split_sizes(n_points, fraction) == expected


class TestAssess:
    def test_long_evenly_spaced_series_is_enough_for_every_model(self):
        x, y = _line(200)
        assessment = PredictionEngine.assess(x, y, _config())

        assert assessment.issues == ()
        assert assessment.warnings == ()
        assert assessment.evenly_spaced is True
        assert (assessment.n_points, assessment.n_train, assessment.n_test) == (200, 160, 40)
        assert {check.model: check.level for check in assessment.checks} == dict.fromkeys(ALL_MODELS, SufficiencyLevel.OK)

    @pytest.mark.parametrize("model", ALL_MODELS)
    def test_each_model_is_blocked_below_its_minimum_and_warned_just_above_it(self, model):
        config = _config(model)
        required = required_points(model, config)

        def check_with_train_points(n_train: int):
            # The learning part grows by 0 or 1 point per extra point, so every size is reachable.
            n_points = next(n for n in range(n_train, 3 * n_train + 10) if split_sizes(n, config.test_fraction)[0] == n_train)
            x, y = _line(n_points)
            return PredictionEngine.assess(x, y, config).check_for(model)

        blocked = check_with_train_points(required - 1)
        warned = check_with_train_points(required)
        fine = check_with_train_points(int(np.ceil(required * 1.5)))

        assert blocked.level is SufficiencyLevel.BLOCKED
        assert f"at least {required} points" in blocked.message
        assert warned.level is SufficiencyLevel.WARNING
        assert fine.level is SufficiencyLevel.OK

    def test_uneven_x_blocks_only_the_models_that_count_steps(self):
        rng = np.random.default_rng(0)
        x = pd.Series(np.sort(rng.uniform(0, 100, 80)), name="x")
        y = pd.Series(2 * x + rng.normal(0, 1, 80), name="y")

        assessment = PredictionEngine.assess(x, y, _config())

        assert assessment.evenly_spaced is False
        levels = {check.model: check.level for check in assessment.checks}
        assert levels[ForecastModel.NAIVE] is SufficiencyLevel.OK
        assert levels[ForecastModel.LINEAR_TREND] is SufficiencyLevel.OK
        for model in (ForecastModel.EXPONENTIAL_SMOOTHING, ForecastModel.ARIMA, ForecastModel.RANDOM_FOREST, ForecastModel.GRADIENT_BOOSTING):
            assert levels[model] is SufficiencyLevel.BLOCKED
            assert "evenly spaced" in assessment.check_for(model).message

    def test_month_end_dates_count_as_evenly_spaced(self):
        x, y = _monthly_seasonal(48)
        assessment = PredictionEngine.assess(x, y, _config())
        assert assessment.evenly_spaced is True
        assert "ME" in assessment.step_description

    def test_timezone_aware_hourly_dates_are_evenly_spaced(self):
        x = pd.Series(pd.date_range("2024-03-30", periods=60, freq="h", tz="Europe/Zagreb"), name="time")
        y = pd.Series(np.arange(60.0) + np.sin(np.arange(60)), name="load")
        assert PredictionEngine.assess(x, y, _config()).evenly_spaced is True

    def test_repeated_x_values_stop_every_model(self):
        x = pd.Series([1.0, 2.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0], name="x")
        y = pd.Series(np.arange(8.0), name="y")
        assessment = PredictionEngine.assess(x, y, _config())
        assert any("appear more than once" in issue for issue in assessment.issues)
        assert assessment.usable_models(ALL_MODELS) == ()

    def test_constant_y_stops_every_model(self):
        x, _ = _line(40)
        assessment = PredictionEngine.assess(x, pd.Series(np.full(40, 7.0), name="y"), _config())
        assert any("same value in every row" in issue for issue in assessment.issues)

    def test_too_few_points_stop_every_model(self):
        x, y = _line(4)
        assessment = PredictionEngine.assess(x, y, _config())
        assert any("At least 5 are needed" in issue for issue in assessment.issues)

    def test_horizon_beyond_the_data_is_an_issue_and_beyond_half_a_warning(self):
        x, y = _line(40)
        assert any("Forecast at most 40 steps" in issue for issue in PredictionEngine.assess(x, y, _config(horizon=41)).issues)
        half = PredictionEngine.assess(x, y, _config(horizon=30))
        assert half.issues == ()
        assert any("more than half as far ahead" in warning for warning in half.warnings)

    def test_same_column_for_x_and_y_is_an_issue(self):
        x, _ = _line(40)
        assessment = PredictionEngine.assess(x, x.copy(), _config())
        assert any("same column" in issue for issue in assessment.issues)

    def test_missing_and_text_cells_are_skipped_and_numeric_text_is_used(self):
        x = pd.Series([0, 1, 2, 3, 4, 5, 6, 7, None, 9, 10, 11], name="x", dtype=object)
        y = pd.Series(["1.5", 2, 3, "abc", 5, 6, 7, 8, 9, 10, (1, 2), "nan"], name="y", dtype=object)

        assessment = PredictionEngine.assess(x, y, _config(ForecastModel.NAIVE))

        assert assessment.n_rows == 12
        assert assessment.n_points == 8
        assert assessment.n_dropped == 4
        assert "4 rows without a valid X and Y value are skipped." in assessment.warnings

    def test_unsorted_rows_are_sorted_with_a_warning(self):
        x, y = _line(40)
        order = np.random.default_rng(5).permutation(40)
        assessment = PredictionEngine.assess(x.iloc[order], y.iloc[order], _config())
        assert assessment.evenly_spaced is True
        assert "The rows are not in X order; they are sorted by X first." in assessment.warnings


class TestForecast:
    def test_trend_line_continues_a_line_on_offset_x_and_large_y(self):
        """Translation and scale invariance: X far from zero, Y around a billion."""
        x, y = _line(40, start=1000.0, step=0.5, slope=3e7, offset=1e9, noise=1e4)

        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=4))

        expected_x = 1000.0 + 0.5 * np.arange(40, 44)
        np.testing.assert_allclose(result.x_forecast.to_numpy(), expected_x)
        np.testing.assert_allclose(result.forecast, 1e9 + 3e7 * (expected_x - 1000.0), rtol=1e-4)
        assert np.all(result.lower < result.forecast)
        assert np.all(result.forecast < result.upper)

    def test_tiny_values_are_forecast_as_well_as_large_ones(self):
        x, y = _line(40, slope=2e-9, offset=1e-8, noise=1e-12)
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=3))
        np.testing.assert_allclose(result.forecast, 1e-8 + 2e-9 * np.arange(40, 43), rtol=1e-3)

    def test_compare_all_on_monthly_seasonal_data_forecasts_the_season(self):
        x, y = _monthly_seasonal(120)

        result = PredictionEngine.forecast(x, y, _config(horizon=12, season_length=12))

        truth = _seasonal_truth(120, 12)
        assert np.max(np.abs(result.forecast - truth)) < 1.5
        assert np.mean((truth >= result.lower) & (truth <= result.upper)) >= 0.75
        assert result.x_forecast.tolist() == list(pd.date_range("2025-01-31", periods=12, freq="ME"))
        assert result.evaluations[0].model is result.model
        rmse = [evaluation.rmse for evaluation in result.evaluations]
        assert rmse == sorted(rmse)
        assert {evaluation.model for evaluation in result.evaluations} == set(ALL_MODELS)
        best = result.evaluations[0]
        assert best.mase is not None and best.mase < 1.0
        naive = next(evaluation for evaluation in result.evaluations if evaluation.model is ForecastModel.NAIVE)
        assert best.rmse < naive.rmse

    def test_integer_x_stays_integer(self):
        x = pd.Series(np.arange(1990, 2030), name="year")
        y = pd.Series(100 + 3.0 * np.arange(40) + np.random.default_rng(2).normal(0, 0.1, 40), name="population")

        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=3))

        assert result.x_forecast.tolist() == [2030, 2031, 2032]
        assert result.x_forecast.dtype == np.int64

    def test_decimal_steps_have_no_floating_point_noise(self):
        x, y = _line(40, step=0.1)
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=3))
        assert result.x_forecast.tolist() == [4.0, 4.1, 4.2]

    def test_uneven_x_continues_with_the_median_step(self):
        x = pd.Series([0.0, 1.0, 2.5, 3.0, 4.0, 5.5, 6.0, 7.0, 8.0, 9.5, 10.0, 11.0, 12.0, 13.5], name="x")
        y = pd.Series(3.0 * x + 1.0, name="y")
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=2))
        assert result.x_forecast.tolist() == [14.5, 15.5]
        np.testing.assert_allclose(result.forecast, [44.5, 47.5], rtol=1e-6)

    def test_naive_repeats_the_last_value_with_a_widening_band(self):
        x, y = _line(30)
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.NAIVE, horizon=5))
        np.testing.assert_allclose(result.forecast, np.full(5, y.iloc[-1]))
        widths = result.upper - result.lower
        assert np.all(np.diff(widths) > 0)

    def test_arima_reports_its_orders(self):
        rng = np.random.default_rng(4)
        x = pd.Series(np.arange(80.0), name="t")
        y = pd.Series(np.cumsum(0.5 + rng.normal(0, 1, 80)), name="level")
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.ARIMA, horizon=5))
        assert result.model_detail.startswith("ARIMA(")
        assert np.all(np.isfinite(result.forecast))

    @pytest.mark.parametrize("model", [ForecastModel.RANDOM_FOREST, ForecastModel.GRADIENT_BOOSTING])
    def test_machine_learning_models_extend_the_trend_and_are_reproducible(self, model):
        x, y = _monthly_seasonal(96)
        config = _config(model, horizon=6, season_length=12)

        first = PredictionEngine.forecast(x, y, config)
        second = PredictionEngine.forecast(x, y, config)

        np.testing.assert_array_equal(first.forecast, second.forecast)
        assert "and 12" in first.model_detail
        assert np.max(np.abs(first.forecast - _seasonal_truth(96, 6))) < 3.0
        assert first.forecast.mean() > y.iloc[-12:].mean()

    def test_a_model_that_fails_is_reported_and_the_others_still_run(self, monkeypatch):
        def broken(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setitem(prediction_engine._FITTERS, ForecastModel.ARIMA, broken)
        x, y = _line(60)

        result = PredictionEngine.forecast(x, y, _config(ForecastModel.ARIMA, ForecastModel.LINEAR_TREND, horizon=3))

        assert result.model is ForecastModel.LINEAR_TREND
        failed = result.evaluations[-1]
        assert failed.model is ForecastModel.ARIMA
        assert failed.succeeded is False
        assert failed.error == "ARIMA could not be fitted to this data."
        assert "boom" not in failed.error

    def test_every_model_failing_raises_a_user_facing_error(self, monkeypatch):
        def broken(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setitem(prediction_engine._FITTERS, ForecastModel.NAIVE, broken)
        x, y = _line(30)
        with pytest.raises(UserFacingError, match="None of the chosen models could be fitted"):
            PredictionEngine.forecast(x, y, _config(ForecastModel.NAIVE))

    def test_a_blocked_single_model_raises_with_the_reason(self):
        x, y = _line(20)
        with pytest.raises(UserFacingError, match="ARIMA: Needs at least 30 points"):
            PredictionEngine.forecast(x, y, _config(ForecastModel.ARIMA))

    def test_compare_all_skips_the_blocked_models(self):
        x, y = _line(20)  # 16 points to learn from: too few for ARIMA (30) and the lag models (25)
        result = PredictionEngine.forecast(x, y, _config(horizon=3))
        assert {evaluation.model for evaluation in result.evaluations} == {
            ForecastModel.NAIVE, ForecastModel.LINEAR_TREND, ForecastModel.EXPONENTIAL_SMOOTHING,
        }

    def test_data_issues_raise_a_user_facing_error(self):
        x = pd.Series([1.0, 1.0, 2.0, 3.0, 4.0, 5.0], name="x")
        with pytest.raises(UserFacingError, match="appear more than once"):
            PredictionEngine.forecast(x, pd.Series(np.arange(6.0), name="y"), _config())

    def test_result_table_holds_measured_rows_then_forecast_rows(self):
        x, y = _line(20)
        result = PredictionEngine.forecast(x, y, _config(ForecastModel.LINEAR_TREND, horizon=3))

        table = result.to_dataframe()

        assert list(table.columns) == ["x", "y", "y forecast", "y lower 95%", "y upper 95%"]
        assert len(table) == 23
        pd.testing.assert_series_equal(table["y"].iloc[:20], y.astype(float), check_names=True)
        assert table["y"].iloc[20:].isna().all()
        assert table["y forecast"].iloc[:20].isna().all()
        np.testing.assert_allclose(table["y forecast"].iloc[20:].to_numpy(), result.forecast)
        np.testing.assert_allclose(table["y lower 95%"].iloc[20:].to_numpy(), result.lower)
        np.testing.assert_allclose(table["y upper 95%"].iloc[20:].to_numpy(), result.upper)
        assert result.result_name() == "y forecast (Trend line (regression))"


def test_importing_the_engine_does_not_import_the_modelling_libraries():
    """scikit-learn, statsmodels and SciPy cost seconds at import; they load only when a forecast runs."""
    code = (
        "import sys; "
        "import pandaplot.analysis.prediction_engine; "
        "loaded = [m for m in ('sklearn', 'statsmodels', 'scipy') if m in sys.modules]; "
        "assert not loaded, f'imported eagerly: {loaded}'"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=60)
    assert result.returncode == 0, result.stderr


_FORECAST_AFTER_LOADING = """
import sys
import numpy as np
import pandas as pd
from pandaplot.analysis import ForecastModel, PredictionConfig, PredictionEngine

HEAVY = ("sklearn", "statsmodels", "scipy")
model = ForecastModel(sys.argv[1])
config = PredictionConfig(models=(model,), season_length=12)
steps = np.arange(120)
x = pd.Series(pd.date_range("2015-01-31", periods=120, freq="ME"), name="month")
y = pd.Series(10 + 0.5 * steps + 3 * np.sin(2 * np.pi * steps / 12) + np.random.default_rng(1).normal(0, 0.3, 120), name="sales")
PredictionEngine.load_libraries(config.models)
before = set(sys.modules)
result = PredictionEngine.forecast(x, y, config)
assert result.model is model, result.model
late = sorted(name for name in set(sys.modules) - before if name.split(".")[0] in HEAVY)
assert not late, f"imported while forecasting: {late}"
"""


@pytest.mark.parametrize("model", ALL_MODELS, ids=lambda model: model.value)
def test_after_load_libraries_a_forecast_imports_no_modelling_library(model):
    """The Prediction panel imports on the main thread so the worker thread only computes."""
    result = subprocess.run(
        [sys.executable, "-c", _FORECAST_AFTER_LOADING, model.value], capture_output=True, text=True, check=False, timeout=120,
    )
    assert result.returncode == 0, result.stderr


def test_load_libraries_for_the_naive_forecast_imports_nothing_heavy():
    code = (
        "import sys; "
        "from pandaplot.analysis import ForecastModel, PredictionEngine; "
        "PredictionEngine.load_libraries([ForecastModel.NAIVE]); "
        "loaded = [m for m in ('sklearn', 'statsmodels', 'scipy') if m in sys.modules]; "
        "assert not loaded, f'imported: {loaded}'"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=60)
    assert result.returncode == 0, result.stderr
