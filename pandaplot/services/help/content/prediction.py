"""Help topics for forecasting (the Prediction panel).

Titles and summaries of the model topics are read from ``FORECAST_MODELS`` when
``topics()`` is called, and the minimum amounts of data come from the engine's
own constants, so the help cannot drift from what the data check enforces. The
explanations, keywords and related links are written here.
"""

from pandaplot.analysis.prediction_engine import (
    ARIMA_MIN_POINTS,
    LAG_MODEL_MIN_ROWS,
    MIN_TEST_POINTS,
    MIN_TRAIN_POINTS,
    NAIVE_MIN_POINTS,
    SMOOTHING_MIN_POINTS,
    WARNING_FACTOR,
)
from pandaplot.analysis.prediction_types import FORECAST_INTERVAL_LEVEL, FORECAST_MODELS, ForecastModel, ForecastModelInfo
from pandaplot.services.help.content.panel_defaults import FORECAST_LAGS, FORECAST_TEST_PERCENT
from pandaplot.services.help.help_types import PANEL_TOPIC_PREDICTION, HelpCategory, HelpTopic

PREDICTION_TOPIC_OVERVIEW = "prediction.overview"

PREDICTION_TOPIC_IDS: dict[ForecastModel, str] = {model: f"prediction.{model.value}" for model in ForecastModel}

_INTERVAL_PERCENT = f"{FORECAST_INTERVAL_LEVEL * 100:g}%"

_MINIMUMS: dict[ForecastModel, str] = {
    ForecastModel.NAIVE: f"{NAIVE_MIN_POINTS} points to learn from.",
    ForecastModel.LINEAR_TREND: "5 points per coefficient: 10 for a straight line, 15 for degree 2, and so on.",
    ForecastModel.EXPONENTIAL_SMOOTHING: (
        f"{SMOOTHING_MIN_POINTS} points to learn from, or two full seasons plus 2 points when a season length is set "
        "(26 for a season of 12), whichever is more. Evenly spaced X values."
    ),
    ForecastModel.ARIMA: f"{ARIMA_MIN_POINTS} points to learn from. Evenly spaced X values.",
    ForecastModel.RANDOM_FOREST: (
        f"{LAG_MODEL_MIN_ROWS} points plus the number of lags (or the season length, if it is longer). "
        f"With the default {FORECAST_LAGS.default} lags that is {LAG_MODEL_MIN_ROWS + int(FORECAST_LAGS.default)}. Evenly spaced X values."
    ),
    ForecastModel.GRADIENT_BOOSTING: (
        f"{LAG_MODEL_MIN_ROWS} points plus the number of lags (or the season length, if it is longer). "
        f"With the default {FORECAST_LAGS.default} lags that is {LAG_MODEL_MIN_ROWS + int(FORECAST_LAGS.default)}. Evenly spaced X values."
    ),
}

_EXPLANATIONS: dict[ForecastModel, str] = {
    ForecastModel.NAIVE: (
        "The naive forecast says that every future value equals the last measured value. It sounds too simple to be useful, "
        "but for many noisy series it is hard to beat, which is exactly why it is the yardstick: the MASE error of every "
        "other model compares it with this kind of forecast.\n\n"
        "Its prediction interval grows with the square root of the number of steps ahead, like the spread of a random walk, "
        "using the typical size of the step-to-step changes in the data."
    ),
    ForecastModel.LINEAR_TREND: (
        "The trend line is ordinary least-squares regression of Y on X (scikit-learn's LinearRegression). With degree 1 it is "
        "a straight line; a higher degree adds X², X³ and so on, which lets the curve bend. It uses the actual X values, so it "
        "also works when the X values are not evenly spaced.\n\n"
        "A polynomial of a high degree can follow the data closely and still shoot off wildly just past the last point. Prefer "
        "the lowest degree that follows the general shape. The prediction interval comes from the scatter of the points "
        "around the line, and widens the further the forecast is from the middle of the data."
    ),
    ForecastModel.EXPONENTIAL_SMOOTHING: (
        "Exponential smoothing keeps a running estimate of the current level and trend of the series. After each new point "
        "it moves those estimates part of the way towards what it just saw, so recent points count more than old ones. "
        "The forecast continues the last level along the last trend.\n\n"
        "With a season length (for example 12 for monthly data or 7 for daily data with a weekly rhythm) it also learns a "
        "repeating pattern and adds it to the forecast; this is the Holt-Winters method. PandaPlot uses the additive form "
        "from statsmodels, where the trend and the season are added rather than multiplied."
    ),
    ForecastModel.ARIMA: (
        "ARIMA stands for AutoRegressive Integrated Moving Average. It predicts each value from a few previous values (the "
        "AR part, p of them) and from a few previous forecast errors (the MA part, q of them). If the series drifts up or "
        "down, it is first replaced by its differences, the changes from one step to the next (the I part, d).\n\n"
        "PandaPlot decides d with the augmented Dickey-Fuller test (d = 0 if the series looks stable, otherwise 1), then tries "
        "every combination of p and q from 0 to 2 and keeps the one with the lowest AIC, a score that rewards a good fit but "
        "penalises extra parameters. The result shows the chosen orders, for example ARIMA(1, 1, 0). This version has no "
        "seasonal part; for seasonal data, try exponential smoothing with a season length."
    ),
    ForecastModel.RANDOM_FOREST: (
        "A random forest is a machine-learning model made of many decision trees, each trained on a random sample of the data; "
        "their answers are averaged. Here each tree learns how a value follows from the previous values, the lags. With a "
        "season length longer than the number of lags, the value one season back is used as well.\n\n"
        "Trees cannot predict values outside the range they were trained on, so PandaPlot first removes a straight-line "
        "trend, lets the forest forecast what is left, and adds the trend back. The forecast is built step by step: each "
        "forecast value becomes a lag for the next step, so errors can build up. The prediction interval uses the error "
        "of one-step predictions on data the forest did not see (5-fold cross-validation) and widens with the square root "
        "of the number of steps."
    ),
    ForecastModel.GRADIENT_BOOSTING: (
        "Gradient boosting also uses decision trees, but builds them one after another: each new tree is trained to correct "
        "the errors that the trees before it still make. It often fits patterns more precisely than a random forest, and can "
        "also overfit them more easily on small datasets.\n\n"
        "As with the random forest, PandaPlot removes a straight-line trend first, learns from the lags, forecasts step by "
        "step and adds the trend back. The prediction interval is built the same way."
    ),
}

_KEYWORDS: dict[ForecastModel, tuple[str, ...]] = {
    ForecastModel.NAIVE: ("baseline", "persistence", "last value", "random walk"),
    ForecastModel.LINEAR_TREND: ("linear regression", "trend", "polynomial", "least squares", "extrapolate"),
    ForecastModel.EXPONENTIAL_SMOOTHING: ("holt", "holt-winters", "ets", "smoothing", "seasonal", "season"),
    ForecastModel.ARIMA: ("arima", "autoregressive", "moving average", "box-jenkins", "aic", "dickey-fuller"),
    ForecastModel.RANDOM_FOREST: ("machine learning", "ml", "random forest", "decision trees", "lags", "scikit-learn"),
    ForecastModel.GRADIENT_BOOSTING: ("machine learning", "ml", "gradient boosting", "boosted trees", "lags", "scikit-learn"),
}


def _model_topic(info: ForecastModelInfo) -> HelpTopic:
    return HelpTopic(
        id=PREDICTION_TOPIC_IDS[info.model],
        title=info.label,
        category=HelpCategory.PREDICTION,
        summary=info.description,
        explanation=_EXPLANATIONS[info.model],
        assumptions=f"Needs at least {_MINIMUMS[info.model]}",
        keywords=("forecast", "prediction", "predict", *_KEYWORDS[info.model]),
        related=(PREDICTION_TOPIC_OVERVIEW, PANEL_TOPIC_PREDICTION),
        group="Models",
    )


def topics() -> list[HelpTopic]:
    """Return the help topics of this module.

    Returns:
        The topics, in display order.
    """
    overview = HelpTopic(
        id=PREDICTION_TOPIC_OVERVIEW,
        title="How forecasting works and how much data it needs",
        category=HelpCategory.PREDICTION,
        summary=(
            "A forecast learns how a column develops along X and continues it. PandaPlot checks the models on the last part of "
            "your data first, so you can see how much to trust the forecast."
        ),
        explanation=(
            "A forecast is only as good as the data behind it. Before anything runs, the Data Check in the Prediction panel "
            "counts the usable points (rows where both X and the forecast column hold a valid value), checks whether the X "
            "values are evenly spaced, and compares the count with the minimum of each model. A model with too few points is "
            f"marked Not available; one with fewer than {WARNING_FACTOR:g} times its minimum gets a Warning.\n\n"
            f"The models are checked on the last {int(FORECAST_TEST_PERCENT.default)}% of the points by default (at least "
            f"{MIN_TEST_POINTS} points), which they do not see while learning. Each model forecasts those points from the "
            "points before them, and its errors are measured. This copies the real situation, where the future is unknown. "
            "The model with the lowest RMSE then learns from all the points and makes the forecast. In total at least "
            f"{MIN_TRAIN_POINTS + MIN_TEST_POINTS} usable points are needed.\n\n"
            "Models that count steps (exponential smoothing, ARIMA and the machine-learning models) need X values that are "
            "evenly spaced, such as one row per day, per month or per second. Dates whose spacing follows the calendar, such as "
            "month ends, count as evenly spaced. Rows are sorted by X first. Each X value must appear only once.\n\n"
            f"The forecast comes with a {_INTERVAL_PERCENT} prediction interval: if the model is right about how the series "
            "behaves, a future value should fall inside it about 19 times out of 20. It widens the further ahead you forecast. "
            "It does not cover surprises the data has never shown, such as a sudden change of conditions."
        ),
        parameters=(
            ("RMSE", "Root mean squared error, in the units of the forecast column. Large errors count more."),
            ("MAE", "Mean absolute error, in the units of the forecast column: the typical size of an error."),
            (
                "MASE",
                (
                    "Mean absolute scaled error: the MAE divided by the average step-to-step change of the learning part. "
                    "Below 1, the model beat simply repeating the previous value; at 1 or above, it did not."
                ),
            ),
        ),
        formula="RMSE = √(mean((y - ŷ)²))\nMAE = mean(|y - ŷ|)\nMASE = MAE / mean(|yₜ - yₜ₋₁|)",
        example=(
            "Ten years of monthly sales are 120 points. With the default settings the models learn from the first 96 months "
            "and are checked on the last 24. If exponential smoothing with a season length of 12 has the lowest RMSE, it "
            "learns from all 120 months and forecasts the next 10."
        ),
        keywords=(
            "forecast", "prediction", "predict", "future", "machine learning", "time series", "enough data", "validation",
            "test set", "hold-out", "prediction interval", "rmse", "mae", "mase",
        ),
        related=(PANEL_TOPIC_PREDICTION, *PREDICTION_TOPIC_IDS.values()),
    )
    return [overview, *(_model_topic(info) for info in FORECAST_MODELS.values())]
