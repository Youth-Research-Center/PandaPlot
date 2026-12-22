"""Tests for the prediction types: settings validation and the result table."""

import numpy as np
import pandas as pd
import pytest

from pandaplot.analysis import (
    FORECAST_MODELS,
    DataAssessment,
    ForecastModel,
    PredictionConfig,
    PredictionResult,
)


def _assessment() -> DataAssessment:
    return DataAssessment(
        n_rows=3, n_points=3, n_dropped=0, n_train=1, n_test=2, evenly_spaced=True, step_description="1",
        issues=(), warnings=(), checks=(),
    )


def _result(x_label, y_label, *, x_observed=None, x_forecast=None) -> PredictionResult:
    return PredictionResult(
        x_label=x_label,
        y_label=y_label,
        config=PredictionConfig(models=(ForecastModel.NAIVE,), horizon=2),
        assessment=_assessment(),
        evaluations=(),
        model=ForecastModel.NAIVE,
        model_detail="Naive (last value)",
        x_observed=x_observed if x_observed is not None else pd.Series([1.0, 2.0, 3.0]),
        y_observed=np.array([10.0, 11.0, 12.0]),
        x_forecast=x_forecast if x_forecast is not None else pd.Series([4.0, 5.0]),
        forecast=np.array([12.0, 12.0]),
        lower=np.array([11.0, 10.5]),
        upper=np.array([13.0, 13.5]),
    )


class TestPredictionConfig:
    def test_defaults(self):
        config = PredictionConfig(models=(ForecastModel.ARIMA,))
        assert (config.horizon, config.test_fraction, config.degree, config.season_length, config.n_lags) == (10, 0.2, 1, 0, 5)

    @pytest.mark.parametrize(
        "settings",
        [
            {"models": ()},
            {"models": (ForecastModel.NAIVE, ForecastModel.NAIVE)},
            {"horizon": 0},
            {"test_fraction": 0.0},
            {"test_fraction": 1.0},
            {"degree": 0},
            {"season_length": 1},
            {"season_length": -2},
            {"n_lags": 0},
        ],
    )
    def test_invalid_settings_are_rejected(self, settings):
        arguments = {"models": (ForecastModel.NAIVE,), **settings}
        with pytest.raises(ValueError):
            PredictionConfig(**arguments)

    def test_every_model_has_catalog_metadata(self):
        assert set(FORECAST_MODELS) == set(ForecastModel)
        assert all(info.model is model for model, info in FORECAST_MODELS.items())


class TestPredictionResult:
    def test_raw_int_and_none_labels_are_kept(self):
        table = _result(None, 7).to_dataframe()

        assert list(table.columns) == [None, 7, "7 forecast", "7 lower 95%", "7 upper 95%"]
        assert table[None].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]
        assert table[7].iloc[:3].tolist() == [10.0, 11.0, 12.0]

    def test_derived_names_do_not_collide_with_the_x_label(self):
        result = _result("y forecast", "y")
        assert result.column_names() == ("y forecast (2)", "y lower 95%", "y upper 95%")
        assert list(result.to_dataframe().columns) == ["y forecast", "y", "y forecast (2)", "y lower 95%", "y upper 95%"]

    def test_date_x_stays_a_date_column(self):
        observed = pd.Series(pd.date_range("2024-01-01", periods=3, freq="D"))
        future = pd.Series(pd.date_range("2024-01-04", periods=2, freq="D"))

        table = _result("day", "visits", x_observed=observed, x_forecast=future).to_dataframe()

        assert pd.api.types.is_datetime64_any_dtype(table["day"])
        assert table["day"].tolist() == list(pd.date_range("2024-01-01", periods=5, freq="D"))

    def test_result_name_names_the_model(self):
        assert _result("t", "temperature").result_name() == "temperature forecast (Naive (last value))"
