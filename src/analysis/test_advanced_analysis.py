"""Teste sintetice rapide: python -m unittest src.analysis.test_advanced_analysis."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.model.train_model import INDICATORS
from .company_profile import financial_metrics, annual_change, get_history
from .peer_comparison import compare_peers
from .company_prediction import training_pairs, next_year_features, train_and_evaluate
from . import anomaly_profile


def make_data():
    rows = []
    rng = np.random.default_rng(42)
    for i in range(160):
        for year in range(2020, 2025):
            if i == 0 and year == 2022:
                continue
            ca = float(rng.integers(10_000, 100_000))
            result = float(rng.integers(-3000, 10000))
            row = {col: 100.0 for col in INDICATORS}
            row.update(cui=str(i + 100), an=year, caen="6201" if i != 159 else "6202",
                       familie="uu", cifra_afaceri=ca, profit_net=max(0, result),
                       pierdere_neta=max(0, -result), salariati=float(i % 5))
            rows.append(row)
    return pd.DataFrame(rows)


class AdvancedAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.data = make_data()

    def test_missing_values(self):
        frame = self.data.iloc[:1].copy()
        frame[["profit_net", "pierdere_neta", "active_imobilizate", "cifra_afaceri"]] = np.nan
        result = financial_metrics(frame).iloc[0]
        self.assertTrue(pd.isna(result["rezultat_net"]))
        self.assertTrue(pd.isna(result["marja_neta_pct"]))
        self.assertTrue(pd.isna(result["indatorare_pct"]))
        self.assertTrue(pd.isna(annual_change(100, 0)))
        self.assertEqual(annual_change(80, 100), -20)

    def test_peer_comparison(self):
        with patch("src.analysis.company_profile.balances", return_value=self.data), \
             patch("src.analysis.peer_comparison.balances", return_value=self.data):
            report = compare_peers("RO100", 2024)
            self.assertEqual(report["n_peers"], 158)
            self.assertEqual(report["caen"], "6201")
            self.assertEqual(report["an"], 2024)
            with self.assertRaises(ValueError):
                compare_peers("100", 2022)

    def test_training_is_temporal(self):
        pairs = training_pairs(self.data, 2023)
        self.assertLessEqual(int(pairs["an"].max()), 2023)
        self.assertFalse(((pairs["cui"] == "100") & (pairs["an"] == 2023)).any())
        self.assertFalse(pairs.duplicated(["cui", "an"]).any())
        history = self.data.loc[self.data["cui"].eq("100") & self.data["an"].le(2023)]
        future = next_year_features(history)
        self.assertEqual(future["an"].tolist(), [2024])
        self.assertEqual(future["are_t2"].tolist(), [0])
        self.assertTrue(future["tinta_profit"].isna().all())
        self.assertTrue(future["tinta_directie"].isna().all())

    def test_models_fit(self):
        from threadpoolctl import threadpool_limits
        pairs = training_pairs(self.data, 2024)
        with threadpool_limits(limits=2):
            for target, regression in (("tinta_profit", False), ("tinta_directie", False),
                                       ("ca_t", True), ("rezultat_t", True)):
                model, schema, features, metrics = train_and_evaluate(pairs, 2024, target, regression)
                self.assertGreater(metrics["n_test"], 0)
                self.assertEqual(len(schema), 0)
                self.assertNotIn("ca_t", features)
                self.assertNotIn("rezultat_t", features)
                self.assertNotIn("ca_p1", features)

    def test_unknown_company(self):
        with patch("src.analysis.company_profile.balances", return_value=self.data):
            self.assertTrue(get_history("99999").empty)
        with self.assertRaises(ValueError):
            next_year_features(self.data.iloc[:0])

    def test_anomaly_missing(self):
        report = pd.DataFrame({"cui": ["100"], "an": [2024], "familie": ["uu"], "scor_anomalie": [.65]})
        with patch.object(anomaly_profile, "read_anomalies", return_value=report), \
             patch.object(anomaly_profile, "print_profile", return_value={"cui": "999"}):
            self.assertIsNone(anomaly_profile.explain_anomaly("999")["anomalie"])


if __name__ == "__main__":
    unittest.main()
