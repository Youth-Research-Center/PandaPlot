"""Tests for FitService custom-function parsing."""

import numpy as np
import pytest

from pandaplot.services.fit.fit_service import FitService


def test_custom_function_with_arcsin_is_not_mangled_into_arcnp_sin():
    service = FitService()

    func, params = service._create_custom_function("a*arcsin(x)+b", "a, b", None)

    x = np.linspace(-0.9, 0.9, 7)
    assert params == ["a", "b"]
    np.testing.assert_allclose(func(x, 2.0, 0.5), 2.0 * np.arcsin(x) + 0.5)


def test_custom_fit_with_arcsin_recovers_parameters():
    service = FitService()
    x_data = np.linspace(-0.9, 0.9, 20)
    y_data = 3.0 * np.arcsin(x_data) - 1.0

    result = service.perform_fit(
        "Custom Function",
        x_data,
        y_data,
        fit_points=10,
        custom_function="a*arcsin(x)+b",
        custom_parameters="a, b",
    )

    assert result is not None
    assert result.params["a"] == pytest.approx(3.0)
    assert result.params["b"] == pytest.approx(-1.0)


def test_custom_function_keeps_explicit_np_prefix():
    service = FitService()

    func, _params = service._create_custom_function("a*np.sin(x)", "a", None)

    x = np.linspace(0.0, 3.0, 5)
    np.testing.assert_allclose(func(x, 2.0), 2.0 * np.sin(x))


@pytest.mark.parametrize(
    ("expression", "reference"),
    [
        ("a*arctan(x)", lambda x, a: a * np.arctan(x)),
        ("a*tanh(x)", lambda x, a: a * np.tanh(x)),
        ("a*sinh(x)+cosh(x)", lambda x, a: a * np.sinh(x) + np.cosh(x)),
        ("a*log10(x)", lambda x, a: a * np.log10(x)),
        ("a*log2(x)", lambda x, a: a * np.log2(x)),
        ("a*abs(x-1)", lambda x, a: a * np.abs(x - 1)),
        ("a*arctan2(x, 2)", lambda x, a: a * np.arctan2(x, 2)),
        ("a*sqrt(x)+exp(-x)", lambda x, a: a * np.sqrt(x) + np.exp(-x)),
        ("a*np.tanh(x)", lambda x, a: a * np.tanh(x)),
    ],
)
def test_custom_function_accepts_bare_numpy_function_names(expression, reference):
    service = FitService()

    func, _params = service._create_custom_function(expression, "a", None)

    x = np.linspace(0.5, 3.0, 6)
    np.testing.assert_allclose(func(x, 1.5), reference(x, 1.5))


def test_custom_function_parameter_takes_precedence_over_function_name():
    service = FitService()

    func, _params = service._create_custom_function("exp*x", "exp", None)

    x = np.linspace(0.0, 1.0, 4)
    np.testing.assert_allclose(func(x, 3.0), 3.0 * x)


@pytest.mark.parametrize(
    ("function", "parameters", "fixed"),
    [
        ("a*x + b", "a, b", ""),
        (" a*np.exp(-b*x) ", " a ,b ", "b=2.1"),
        ("a*arctan2(x, 1) + k", "a", "k=3"),  # a fixed value may name a constant that is not a parameter
        ("a*np.sum([x**n for n in np.arange(3)], axis=0)", "a", None),
        ("(lambda t: a*t)(x)", "a", None),
        ("a*x", "a", "just text"),  # the fit ignores an item without "="
    ],
)
def test_a_usable_custom_function_has_no_problem(function, parameters, fixed):
    assert FitService().custom_function_problem(function, parameters, fixed) is None


@pytest.mark.parametrize(
    ("function", "parameters", "fixed", "part"),
    [
        (None, None, None, "enter a custom function"),
        ("   ", "a", None, "enter a custom function"),
        ("a*x", "  ", None, "enter the parameter names"),
        ("a*x +", "a", None, "typo"),
        ("a = x", "a", None, "typo"),
        ("a*x", "a,", None, "missing next to a comma"),
        ("a*x", "a, 1b", None, "'1b' is not a valid parameter name"),
        ("a*x", "a, lambda", None, "'lambda' is not a valid parameter name"),
        ("a*x", "a, x", None, "'x' stands for the X values"),
        ("a*x", "a, a", None, "'a' is listed twice"),
        ("a*x + b", "a", None, "'b' in the custom function"),
        ("open('f')", "a", None, "'open' in the custom function"),
        ("a*x", "a", "a=", "'a' must be a number"),
        ("a*x", "a", "a=1", "must remain free"),
    ],
)
def test_a_custom_function_problem_names_what_to_correct(function, parameters, fixed, part):
    problem = FitService().custom_function_problem(function, parameters, fixed)
    assert problem is not None
    assert part in problem


def test_checking_a_custom_function_does_not_evaluate_it(monkeypatch):
    monkeypatch.setattr("builtins.eval", lambda *_args: pytest.fail("the custom function was evaluated"))
    assert FitService().custom_function_problem("a*x", "a", None) is None


def test_fixed_parameters_are_not_free():
    assert FitService().custom_free_parameters("a, b, c", "b=1, k=2") == ["a", "c"]
