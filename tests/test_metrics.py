import os
import tempfile
import unittest

from _support import write

from onelook import metrics
from onelook.metrics import Confusion, Item


def items(*pairs):
    return [Item(gold=bool(g), score=s, id=f"i{n}") for n, (g, s) in enumerate(pairs)]


# gold, score. At threshold 0.5: tp=3 (0.9, 0.8, 0.6), fp=1 (0.7), fn=0, tn=2.
SIX = items((1, 0.9), (1, 0.8), (0, 0.7), (1, 0.6), (0, 0.4), (0, 0.2))


class ScoreTests(unittest.TestCase):
    def test_hand_computed_values(self):
        result = metrics.score_at(SIX, 0.5)
        self.assertEqual(result.confusion, Confusion(tp=3, fp=1, fn=0, tn=2))
        self.assertEqual(result.n, 6)
        self.assertEqual(result.precision, 3 / 4)
        self.assertEqual(result.recall, 1.0)
        self.assertAlmostEqual(result.f1, 6 / 7)
        self.assertAlmostEqual(result.accuracy, 5 / 6)
        self.assertEqual(result.threshold, 0.5)
        self.assertIsNone(result.threshold_tuned_on_same_data)
        self.assertIsNone(result.warning)

    def test_threshold_is_inclusive(self):
        self.assertEqual(metrics.confusion(SIX, 0.6), Confusion(tp=3, fp=1, fn=0, tn=2))
        self.assertEqual(metrics.confusion(SIX, 0.61), Confusion(tp=2, fp=1, fn=1, tn=2))

    def test_another_threshold(self):
        result = metrics.score_at(SIX, 0.75)
        self.assertEqual(result.confusion, Confusion(tp=2, fp=0, fn=1, tn=3))
        self.assertEqual(result.precision, 1.0)
        self.assertAlmostEqual(result.recall, 2 / 3)
        self.assertAlmostEqual(result.f1, 0.8)

    def test_from_predictions(self):
        data = [
            Item(gold=True, pred=True),
            Item(gold=True, pred=False),
            Item(gold=False, pred=True),
            Item(gold=False, pred=False),
            Item(gold=False, pred=False),
        ]
        result = metrics.score_predictions(data)
        self.assertEqual(result.confusion, Confusion(tp=1, fp=1, fn=1, tn=2))
        self.assertEqual((result.precision, result.recall, result.f1), (0.5, 0.5, 0.5))
        self.assertEqual(result.accuracy, 0.6)
        self.assertIsNone(result.threshold)
        self.assertEqual(metrics.confusion(data), result.confusion)

    def test_empty_input(self):
        result = metrics.score_at([], 0.5)
        self.assertEqual(result.confusion, Confusion())
        self.assertEqual(result.n, 0)
        for value in (result.precision, result.recall, result.f1, result.accuracy):
            self.assertIsNone(value)
        self.assertIsNone(result.interval("accuracy"))
        self.assertEqual(metrics.errors([], 0.5).all, ())

    def test_no_gold_positives(self):
        data = items((0, 0.9), (0, 0.1))
        result = metrics.score_at(data, 0.5)
        self.assertEqual(result.confusion, Confusion(tp=0, fp=1, fn=0, tn=1))
        self.assertEqual(result.precision, 0.0)
        self.assertIsNone(result.recall)
        self.assertEqual(result.f1, 0.0)
        self.assertEqual(result.accuracy, 0.5)

    def test_nothing_predicted_positive(self):
        result = metrics.score_at(items((1, 0.2), (0, 0.1)), 0.5)
        self.assertIsNone(result.precision)
        self.assertEqual(result.recall, 0.0)
        self.assertEqual(result.f1, 0.0)

    def test_all_negative_and_all_predicted_negative(self):
        result = metrics.score_at(items((0, 0.2), (0, 0.1)), 0.5)
        self.assertIsNone(result.f1)
        self.assertEqual(result.accuracy, 1.0)

    def test_missing_fields_are_errors(self):
        with self.assertRaises(ValueError):
            metrics.score_at([Item(gold=True, pred=True)], 0.5)
        with self.assertRaises(ValueError):
            metrics.score_predictions([Item(gold=True, score=0.5)])
        with self.assertRaises(ValueError):
            metrics.score_at(SIX, float("nan"))

    def test_to_dict(self):
        self.assertEqual(
            metrics.score_at(items((1, 0.9), (0, 0.1)), 0.5).to_dict(),
            {
                "n": 2, "tp": 1, "fp": 0, "fn": 0, "tn": 1,
                "precision": 1.0, "recall": 1.0, "f1": 1.0, "accuracy": 1.0,
                "threshold": 0.5, "threshold_tuned_on_same_data": None,
            },
        )


class ErrorListTests(unittest.TestCase):
    def test_every_miss_is_listed(self):
        found = metrics.errors(SIX, 0.75)
        self.assertEqual([i.id for i in found.false_positives], [])
        self.assertEqual([i.id for i in found.false_negatives], ["i3"])
        found = metrics.errors(SIX, 0.3)
        self.assertEqual([i.id for i in found.false_positives], ["i2", "i4"])
        self.assertEqual([i.id for i in found.all], ["i2", "i4"])

    def test_from_predictions(self):
        data = [Item(gold=True, pred=False, id="a"), Item(gold=False, pred=True, id="b")]
        found = metrics.errors(data)
        self.assertEqual([i.id for i in found.false_positives], ["b"])
        self.assertEqual([i.id for i in found.false_negatives], ["a"])


class BestThresholdTests(unittest.TestCase):
    def test_hand_computed_search(self):
        # F1 by threshold: 0.9 -> 1/2, 0.8 -> 4/5, 0.7 -> 2/3, 0.6 -> 6/7,
        # 0.4 -> 3/4, 0.2 -> 2/3.
        choice = metrics.best_f1_threshold(SIX)
        self.assertEqual(choice.threshold, 0.6)
        self.assertEqual(choice.candidates, 6)
        self.assertAlmostEqual(choice.result.f1, 6 / 7)
        self.assertEqual(choice.result.confusion, Confusion(tp=3, fp=1, fn=0, tn=2))

    def test_result_is_flagged_as_tuned_on_the_same_data(self):
        choice = metrics.best_f1_threshold(SIX)
        self.assertTrue(choice.result.threshold_tuned_on_same_data)
        self.assertIn("same data", choice.result.warning)
        self.assertIn("warning", choice.result.to_dict())

    def test_flag_follows_the_data_the_choice_is_applied_to(self):
        choice = metrics.best_f1_threshold(SIX)
        same = metrics.score_at(list(reversed(SIX)), choice)
        self.assertTrue(same.threshold_tuned_on_same_data)
        other = metrics.score_at(items((1, 0.7), (0, 0.65), (1, 0.3)), choice)
        self.assertFalse(other.threshold_tuned_on_same_data)
        self.assertIsNone(other.warning)
        self.assertEqual(other.confusion, Confusion(tp=1, fp=1, fn=1, tn=0))
        # A bare number carries no provenance.
        self.assertIsNone(metrics.score_at(SIX, choice.threshold).threshold_tuned_on_same_data)

    def test_equal_scores_stay_together(self):
        choice = metrics.best_f1_threshold(items((1, 0.5), (0, 0.5), (1, 0.5)))
        self.assertEqual(choice.candidates, 1)
        self.assertEqual(choice.threshold, 0.5)
        self.assertAlmostEqual(choice.result.f1, 4 / 5)

    def test_tie_between_thresholds_takes_the_highest(self):
        # 0.9 -> tp1 fp0 fn1 = 2/3; 0.6 -> tp2 fp2 fn0 = 2/3.
        data = items((1, 0.9), (0, 0.8), (0, 0.7), (1, 0.6))
        choice = metrics.best_f1_threshold(data)
        self.assertEqual(choice.threshold, 0.9)
        self.assertAlmostEqual(choice.result.f1, 2 / 3)

    def test_no_gold_positives(self):
        choice = metrics.best_f1_threshold(items((0, 0.9), (0, 0.1)))
        self.assertIsNone(choice.threshold)
        self.assertIsNone(choice.result.f1)
        self.assertEqual(choice.result.confusion, Confusion(tn=2))
        self.assertEqual(metrics.errors(items((0, 0.9)), choice).all, ())

    def test_empty_input(self):
        choice = metrics.best_f1_threshold([])
        self.assertIsNone(choice.threshold)
        self.assertEqual(choice.candidates, 0)
        self.assertEqual(choice.result.n, 0)

    def test_search_agrees_with_brute_force(self):
        data = items(
            (1, 0.91), (0, 0.85), (1, 0.85), (1, 0.6), (0, 0.6), (0, 0.55),
            (1, 0.4), (0, 0.3), (0, 0.3), (1, 0.1), (0, 0.05),
        )
        best = max(
            sorted({i.score for i in data}, reverse=True),
            key=lambda t: metrics.score_at(data, t).f1,
        )
        choice = metrics.best_f1_threshold(data)
        self.assertEqual(choice.threshold, best)
        self.assertEqual(choice.result.f1, metrics.score_at(data, best).f1)


class WilsonTests(unittest.TestCase):
    def assertInterval(self, actual, expected, places=4):
        self.assertAlmostEqual(actual[0], expected[0], places=places)
        self.assertAlmostEqual(actual[1], expected[1], places=places)

    def test_known_values(self):
        # 5 of 10: centre 0.5, half-width z*sqrt(0.025 + z^2/400)/(1 + z^2/10).
        self.assertInterval(metrics.wilson_interval(5, 10), (0.2366, 0.7634))
        # 81 of 263, the worked example in Newcombe (1998), method 3.
        self.assertInterval(metrics.wilson_interval(81, 263), (0.2553, 0.3662))
        # 0 of n: upper limit is z^2 / (n + z^2).
        self.assertInterval(metrics.wilson_interval(0, 10), (0.0, 0.2775))
        self.assertInterval(metrics.wilson_interval(10, 10), (0.7225, 1.0))

    def test_exact_bounds_at_the_extremes(self):
        self.assertEqual(metrics.wilson_interval(0, 7)[0], 0.0)
        self.assertEqual(metrics.wilson_interval(7, 7)[1], 1.0)

    def test_other_confidence_levels(self):
        narrow = metrics.wilson_interval(50, 100, confidence=0.90)
        wide = metrics.wilson_interval(50, 100, confidence=0.99)
        self.assertInterval(narrow, (0.4188, 0.5812))
        self.assertInterval(wide, (0.3753, 0.6247))

    def test_symmetry(self):
        low, high = metrics.wilson_interval(3, 20)
        mirrored = metrics.wilson_interval(17, 20)
        self.assertAlmostEqual(low, 1 - mirrored[1])
        self.assertAlmostEqual(high, 1 - mirrored[0])

    def test_no_trials_and_bad_arguments(self):
        self.assertIsNone(metrics.wilson_interval(0, 0))
        for arguments in [(5, 4), (-1, 4), (1, -1)]:
            with self.assertRaises(ValueError):
                metrics.wilson_interval(*arguments)
        with self.assertRaises(ValueError):
            metrics.wilson_interval(1, 2, confidence=1.0)

    def test_result_interval(self):
        result = metrics.score_at(SIX, 0.5)
        self.assertEqual(result.interval("precision"), metrics.wilson_interval(3, 4))
        self.assertEqual(result.interval("recall"), metrics.wilson_interval(3, 3))
        self.assertEqual(result.interval("accuracy"), metrics.wilson_interval(5, 6))
        with self.assertRaises(ValueError):
            result.interval("f1")


class LoadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name

    def test_csv(self):
        path = write(
            self.root,
            "pairs.csv",
            "id,text,gold,score,extra\r\n"
            'p1,"Acme, Inc. / ACME",1,0.93,x\r\n'
            "p2,Foo / Bar,no,0.12,y\r\n"
            "\r\n"
            "p3,,TRUE,0.5,\r\n",
        )
        loaded = metrics.load_items(path)
        self.assertEqual(
            loaded,
            [
                Item(gold=True, score=0.93, id="p1", text="Acme, Inc. / ACME"),
                Item(gold=False, score=0.12, id="p2", text="Foo / Bar"),
                Item(gold=True, score=0.5, id="p3", text=None),
            ],
        )

    def test_jsonl_with_pred(self):
        path = write(
            self.root,
            "pairs.jsonl",
            '{"id": 1, "gold": true, "pred": true}\n'
            "\n"
            '{"id": 2, "gold": 0, "pred": "yes", "score": 0.7}\n',
        )
        loaded = metrics.load_items(path)
        self.assertEqual(loaded[0], Item(gold=True, pred=True, id="1"))
        self.assertEqual(loaded[1], Item(gold=False, pred=True, score=0.7, id="2"))
        self.assertEqual(metrics.score_predictions(loaded).confusion, Confusion(tp=1, fp=1))

    def test_csv_with_byte_order_mark(self):
        path = write(self.root, "bom.csv", b"\xef\xbb\xbfgold,score\n1,0.5\n")
        self.assertEqual(metrics.load_items(path), [Item(gold=True, score=0.5)])

    def test_bad_rows_name_the_line(self):
        cases = {
            "a.csv": "gold,score\n1,0.5\nmaybe,0.2\n",
            "b.csv": "gold,score\n1,high\n",
            "c.csv": "gold,score\n1,\n",
            "d.csv": "label,score\n1,0.4\n",
            "e.jsonl": '{"gold": 1, "score": 0.5}\n{broken\n',
            "f.jsonl": '{"gold": 1, "score": "nan"}\n',
            "g.jsonl": "[1, 2]\n",
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(ValueError) as caught:
                metrics.load_items(write(self.root, name, text))
            self.assertIn("line", str(caught.exception))

    def test_unsupported_format(self):
        with self.assertRaises(ValueError):
            metrics.load_items(os.path.join(self.root, "pairs.xlsx"))


if __name__ == "__main__":
    unittest.main()
