"""Tests for analysis module."""

import pandas as pd

from analysis.statistical import (
    analyze_access_disparity,
    calculate_population_metrics,
    create_boolean_columns,
    run_manova,
)


class TestCreateBooleanColumns:
    """Tests for create_boolean_columns function."""

    def test_create_boolean_columns_basic(self):
        """Test creating boolean columns."""
        df = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 25.3],
                "AC_10": [0, 0, 15.0, 25.3],
                "AC_15": [20.0, 0, 15.0, 0],
                "P1_001N": [100, 200, 150, 180],
                "TC": [1, 0, 1, 0],
            }
        )

        trip_time_cols = ["AC_5", "AC_10", "AC_15"]
        result = create_boolean_columns(df, trip_time_cols, cumulative=True)

        # Check boolean columns were created
        assert "AC_5_bool" in result.columns
        assert "AC_10_bool" in result.columns
        assert "AC_15_bool" in result.columns

        # Check population columns were created
        assert "AC_5_pop" in result.columns
        assert "AC_10_pop" in result.columns
        assert "AC_15_pop" in result.columns

        # Check disadvantage boolean
        assert "TC_bool" in result.columns

    def test_create_boolean_columns_cumulative(self):
        """Test cumulative boolean columns."""
        df = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 0],
                "AC_10": [0, 0, 15.0, 0],
                "AC_15": [20.0, 0, 0, 0],
                "P1_001N": [100, 200, 150, 180],
                "TC": [1, 0, 1, 0],
            }
        )

        trip_time_cols = ["AC_5", "AC_10", "AC_15"]
        result = create_boolean_columns(df, trip_time_cols, cumulative=True)

        # AC_10_bool should be True if AC_5 > 0 OR AC_10 > 0
        assert result.loc[1, "AC_10_bool"]  # AC_5 > 0
        assert result.loc[2, "AC_10_bool"]  # AC_10 > 0

    def test_create_boolean_columns_non_cumulative(self):
        """Test non-cumulative boolean columns."""
        df = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 0],
                "AC_10": [0, 0, 15.0, 0],
                "P1_001N": [100, 200, 150, 180],
                "TC": [1, 0, 1, 0],
            }
        )

        trip_time_cols = ["AC_5", "AC_10"]
        result = create_boolean_columns(df, trip_time_cols, cumulative=False)

        # AC_10_bool should only be True if AC_10 > 0 (not AC_5)
        assert not result.loc[1, "AC_10_bool"]  # Only AC_5 > 0
        assert result.loc[2, "AC_10_bool"]  # AC_10 > 0

    def test_create_boolean_columns_population(self):
        """Test population-weighted columns."""
        df = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 0],
                "P1_001N": [100, 200, 150, 180],
                "TC": [1, 0, 1, 0],
            }
        )

        trip_time_cols = ["AC_5"]
        result = create_boolean_columns(df, trip_time_cols)

        # AC_5_pop should be population if AC_5 > 0, else 0
        assert result.loc[0, "AC_5_pop"] == 0
        assert result.loc[1, "AC_5_pop"] == 200


class TestRunManova:
    """Tests for run_manova function."""

    def test_run_manova_basic(self):
        """Test running MANOVA."""
        data = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 25.3, 15.0],
                "AC_10": [0, 0, 15.0, 25.3, 20.0],
                "TC_bool": [True, False, True, False, True],
            }
        )

        dependent_vars = ["AC_5", "AC_10"]
        independent_var = "TC_bool"

        fit = run_manova(data, dependent_vars, independent_var)

        assert fit is not None
        # Check that MANOVA was fit
        assert hasattr(fit, "mv_test")

    def test_run_manova_with_formula(self):
        """Test running MANOVA with custom formula."""
        data = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 25.3],
                "AC_10": [0, 0, 15.0, 25.3],
                "TC_bool": [True, False, True, False],
            }
        )

        formula = "AC_5 + AC_10 ~ TC_bool"
        fit = run_manova(data, [], "", formula=formula)

        assert fit is not None


class TestAnalyzeAccessDisparity:
    """Tests for analyze_access_disparity function."""

    def test_analyze_access_disparity_basic(self):
        """Test analyzing access disparity."""
        data = pd.DataFrame(
            {
                "AC_10_bool": [False, True, False, True, False, True],
                "TC_bool": [True, True, False, False, True, False],
                "P1_001N": [100, 200, 150, 180, 120, 160],
            }
        )

        tab, table = analyze_access_disparity(
            data,
            access_col="AC_10_bool",
            disadvantage_col="TC_bool",
            invert_access=True,
        )

        assert isinstance(tab, pd.DataFrame)
        assert table is not None
        # Check that table has expected structure
        assert hasattr(table, "table_orig")

    def test_analyze_access_disparity_not_inverted(self):
        """Test analyzing access disparity without inverting."""
        data = pd.DataFrame(
            {
                "AC_10_bool": [False, True, False, True],
                "TC_bool": [True, True, False, False],
                "P1_001N": [100, 200, 150, 180],
            }
        )

        tab, table = analyze_access_disparity(
            data,
            access_col="AC_10_bool",
            disadvantage_col="TC_bool",
            invert_access=False,
        )

        assert isinstance(tab, pd.DataFrame)
        assert table is not None


class TestCalculatePopulationMetrics:
    """Tests for calculate_population_metrics function."""

    def test_calculate_population_metrics_basic(self):
        """Test calculating population metrics."""
        data = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 25.3],
                "AC_10": [0, 0, 15.0, 25.3],
                "AC_5_pop": [0, 200, 0, 180],
                "AC_10_pop": [0, 0, 150, 180],
                "P1_001N": [100, 200, 150, 180],
            }
        )

        trip_time_cols = ["AC_5", "AC_10"]
        result = calculate_population_metrics(data, trip_time_cols)

        assert isinstance(result, pd.DataFrame)
        assert "mean" in result.columns
        assert "std" in result.columns

    def test_calculate_population_metrics_grouped(self):
        """Test calculating population metrics grouped by variable."""
        data = pd.DataFrame(
            {
                "AC_5": [0, 10.5, 0, 25.3],
                "AC_5_pop": [0, 200, 0, 180],
                "P1_001N": [100, 200, 150, 180],
                "TC_bool": [True, True, False, False],
            }
        )

        trip_time_cols = ["AC_5"]
        result = calculate_population_metrics(data, trip_time_cols, groupby_col="TC_bool")

        assert isinstance(result, pd.DataFrame)
        assert "TC_bool" in result.columns or "TC_bool" in result.index.names


class TestTwoByTwo:
    """Population-weighted 2x2 against hand-computed values (S2)."""

    # rows: [not disadvantaged, disadvantaged]; columns: [access, no access]
    COUNTS = [[30, 70], [20, 80]]

    def blocks(self):
        # Four blocks whose populations add up to COUNTS.
        return pd.DataFrame(
            {
                "DISADV": [False, False, True, True, True],
                "AC_10_bool": [True, False, True, False, False],
                "P1_001N": [30, 70, 20, 50, 30],
            }
        )

    def test_population_2x2(self):
        import numpy as np

        from analysis.statistical import population_2x2

        tab = population_2x2(self.blocks(), "DISADV", "AC_10_bool")
        np.testing.assert_array_equal(tab, np.array(self.COUNTS, dtype=float))

    def test_population_2x2_empty_cell_is_zero(self):
        from analysis.statistical import population_2x2

        df = self.blocks()
        df["AC_10_bool"] = True
        tab = population_2x2(df, "DISADV", "AC_10_bool")
        assert tab.tolist() == [[100.0, 0.0], [100.0, 0.0]]

    def test_summary_matches_hand_computation(self):
        import math

        import pytest

        from analysis.statistical import summarize_2x2

        s = summarize_2x2(self.COUNTS)
        a, b, c, d = 30, 70, 20, 80
        rr = (a / (a + b)) / (c / (c + d))  # 1.5
        se = math.sqrt(1 / a - 1 / (a + b) + 1 / c - 1 / (c + d))
        z = 1.959963984540054
        assert rr == pytest.approx(1.5)
        assert s["risk_ratio"]["estimate"] == pytest.approx(rr)
        assert s["risk_ratio"]["ci95"][0] == pytest.approx(math.exp(math.log(rr) - z * se))
        assert s["risk_ratio"]["ci95"][1] == pytest.approx(math.exp(math.log(rr) + z * se))
        # Hand values: CI = exp(ln 1.5 -/+ 1.96 * sqrt(0.0633...)) = 0.9160 .. 2.4564
        assert s["risk_ratio"]["ci95"][0] == pytest.approx(0.9160, abs=1e-4)
        assert s["risk_ratio"]["ci95"][1] == pytest.approx(2.4564, abs=1e-4)
        assert s["odds_ratio"]["estimate"] == pytest.approx((a * d) / (b * c))
        # Pearson chi2 without continuity correction: expected cells 25/75/25/75
        assert s["chi2"]["statistic"] == pytest.approx(8 / 3)
        assert s["chi2"]["df"] == 1
        assert s["counts"]["disadvantaged"] == {"access": 20, "no_access": 80, "total": 100}
        assert s["counts"]["total"] == 200
        assert s["share_with_access"] == {"not_disadvantaged": 0.3, "disadvantaged": 0.2}

    def test_access_2x2_results_keys(self):
        from analysis.statistical import access_2x2_results

        df = self.blocks()
        df["AC_60_bool"] = True
        res = access_2x2_results(df, "DISADV", (10,))
        assert list(res) == ["10min"]
        assert abs(res["10min"]["risk_ratio"]["estimate"] - 1.5) < 1e-12

    def test_summarize_manova(self):
        import numpy as np

        from analysis.statistical import summarize_manova

        rng = np.random.default_rng(0)
        df = pd.DataFrame(
            {
                "AC_5": rng.random(40),
                "AC_10": rng.random(40),
                "DISADV": [True, False] * 20,
            }
        )
        out = summarize_manova(df, ["AC_5", "AC_10"], "DISADV")
        assert out["formula"] == "AC_5 + AC_10 ~ DISADV"
        assert out["n"] == 40
        assert 0 <= out["tests"]["Wilks' lambda"]["pvalue"] <= 1


class TestResultsRecord:
    def test_key_order_matches_v1_tiles(self, tmp_path):
        import json

        from analysis.results import build_record, write_record

        rec = build_record(
            "vtest",
            "d",
            {"equity_flag": "x"},
            {},
            source="s",
            inputs={},
            checks={},
            n_blocks=1,
            generated="2026-12-06",
        )
        assert list(rec) == [
            "version",
            "description",
            "rerunnable",
            "source",
            "method",
            "n_blocks",
            "inputs",
            "checks",
            "results",
            "generated",
            "generator",
        ]
        out = write_record(rec, tmp_path / "vtest" / "results.json")
        assert json.loads(out.read_text()) == rec

    def test_ejblocks_record(self, tmp_path):
        from analysis.results import ejblocks_record, input_record

        f = tmp_path / "in.txt"
        f.write_text("x")
        df = pd.DataFrame(
            {
                "GEOID20": [str(i) for i in range(8)],
                "AC_5": [0, 1, 0, 0, 1, 0, 0, 0],
                "AC_10": [1, 1, 0, 0, 1, 0, 1, 0],
                "P1_001N": [10, 20, 30, 40, 5, 15, 25, 35],
                "DISADV": [False, False, False, False, True, True, True, True],
            }
        )
        rec = ejblocks_record(
            df,
            "vtest",
            description="d",
            method={},
            inputs={"x": input_record(f)},
            trip_times=[5, 10],
            report_minutes=(10,),
            manova=False,
        )
        c = rec["results"]["10min"]["counts"]
        assert c["not_disadvantaged"] == {"access": 30, "no_access": 70, "total": 100}
        assert c["disadvantaged"] == {"access": 30, "no_access": 50, "total": 80}
        assert rec["checks"]["population_total"] == 180
        assert "manova" not in rec
        assert len(rec["inputs"]["x"]["sha256"]) == 64

    def test_ejblocks_record_with_manova(self):
        import numpy as np

        from analysis.results import ejblocks_record

        rng = np.random.default_rng(1)
        n = 60
        df = pd.DataFrame(
            {
                "GEOID20": [str(i) for i in range(n)],
                "AC_5": rng.random(n),
                "AC_10": rng.random(n) + 1,
                "P1_001N": rng.integers(1, 100, n),
                "DISADV": rng.random(n) > 0.5,
            }
        )
        rec = ejblocks_record(
            df,
            "vtest",
            description="d",
            method={},
            inputs={},
            trip_times=[5, 10],
            report_minutes=(10,),
        )
        assert list(rec)[-3:] == ["manova", "generated", "generator"]
        assert rec["manova"]["formula"] == "AC_5 + AC_10 ~ DISADV"
