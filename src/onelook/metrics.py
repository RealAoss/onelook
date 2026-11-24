"""Scoring helpers for binary decisions: matched or not, positive or not.

All of this is plain arithmetic over labelled items. Quantities that are
undefined are returned as ``None`` rather than as 0 or 1:

* precision is ``None`` when nothing was predicted positive,
* recall is ``None`` when there are no gold positives,
* F1 is ``None`` when there are no gold positives and no predicted
  positives (otherwise ``2*tp / (2*tp + fp + fn)``),
* accuracy is ``None`` when there are no items.

With a threshold, an item is predicted positive when ``score >= threshold``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from dataclasses import dataclass
from statistics import NormalDist
from typing import Iterable, Sequence

TUNED_WARNING = (
    "threshold was chosen on the same data it is reported on; "
    "the result is the best any threshold reaches on this data, not an estimate for unseen data"
)

_TRUE = {"1", "true", "yes"}
_FALSE = {"0", "false", "no"}


@dataclass(frozen=True)
class Item:
    """One labelled example. ``score`` or ``pred`` (or both) should be set."""

    gold: bool
    score: float | None = None
    pred: bool | None = None
    id: str | None = None
    text: str | None = None


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


@dataclass(frozen=True)
class Confusion:
    """Confusion counts and the measures that follow from them."""

    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def n(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def precision(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fn)

    @property
    def f1(self) -> float | None:
        return _ratio(2 * self.tp, 2 * self.tp + self.fp + self.fn)

    @property
    def accuracy(self) -> float | None:
        return _ratio(self.tp + self.tn, self.n)


@dataclass(frozen=True)
class Result:
    """Scores for one set of items at one threshold (or from ``pred``).

    ``threshold_tuned_on_same_data`` is True when the threshold came from
    :func:`best_f1_threshold` run on these same items, False when it came
    from a search on different items, and None when the threshold was given
    as a plain number (onelook cannot know where a number came from).
    """

    confusion: Confusion
    threshold: float | None = None
    threshold_tuned_on_same_data: bool | None = None

    @property
    def n(self) -> int:
        return self.confusion.n

    @property
    def precision(self) -> float | None:
        return self.confusion.precision

    @property
    def recall(self) -> float | None:
        return self.confusion.recall

    @property
    def f1(self) -> float | None:
        return self.confusion.f1

    @property
    def accuracy(self) -> float | None:
        return self.confusion.accuracy

    @property
    def warning(self) -> str | None:
        return TUNED_WARNING if self.threshold_tuned_on_same_data else None

    def interval(self, measure: str, confidence: float = 0.95) -> tuple[float, float] | None:
        """Wilson interval for ``"precision"``, ``"recall"`` or ``"accuracy"``.

        F1 is not a simple proportion, so no interval is offered for it.
        """
        c = self.confusion
        counts = {
            "precision": (c.tp, c.tp + c.fp),
            "recall": (c.tp, c.tp + c.fn),
            "accuracy": (c.tp + c.tn, c.n),
        }
        if measure not in counts:
            raise ValueError(f"no interval for {measure!r}; use precision, recall or accuracy")
        return wilson_interval(*counts[measure], confidence=confidence)

    def to_dict(self) -> dict:
        """A JSON-ready dict, suitable as a metrics file for ``onelook run``."""
        c = self.confusion
        out = {
            "n": c.n,
            "tp": c.tp,
            "fp": c.fp,
            "fn": c.fn,
            "tn": c.tn,
            "precision": c.precision,
            "recall": c.recall,
            "f1": c.f1,
            "accuracy": c.accuracy,
            "threshold": self.threshold,
            "threshold_tuned_on_same_data": self.threshold_tuned_on_same_data,
        }
        if self.warning:
            out["warning"] = self.warning
        return out


@dataclass(frozen=True)
class ThresholdChoice:
    """A threshold found by :func:`best_f1_threshold`.

    ``threshold`` is None when F1 is undefined or zero at every threshold
    (no items, or no gold positives); scoring with such a choice predicts
    nothing positive. ``result`` holds the scores on the data searched,
    flagged as tuned on that data.
    """

    threshold: float | None
    result: Result
    candidates: int
    data_digest: str


@dataclass(frozen=True)
class Errors:
    """Every miss: items wrongly predicted positive, and wrongly negative."""

    false_positives: tuple[Item, ...]
    false_negatives: tuple[Item, ...]

    @property
    def all(self) -> tuple[Item, ...]:
        return self.false_positives + self.false_negatives


# --------------------------------------------------------------------------
# Reading


def _to_bool(value, where: str, column: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in _TRUE:
        return True
    if isinstance(value, str) and value.strip().lower() in _FALSE:
        return False
    raise ValueError(f"{where}: {column} must be 1/0, true/false or yes/no, got {value!r}")


def _to_score(value, where: str) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        score = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: score must be a number, got {value!r}") from None
    if math.isnan(score):
        raise ValueError(f"{where}: score is NaN")
    return score


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _item(row: dict, where: str) -> Item:
    if _blank(row.get("gold")):
        raise ValueError(f"{where}: missing 'gold'")
    score = None if _blank(row.get("score")) else _to_score(row["score"], where)
    pred = None if _blank(row.get("pred")) else _to_bool(row["pred"], where, "pred")
    if score is None and pred is None:
        raise ValueError(f"{where}: needs 'score' or 'pred'")
    return Item(
        gold=_to_bool(row["gold"], where, "gold"),
        score=score,
        pred=pred,
        id=None if _blank(row.get("id")) else str(row["id"]),
        text=None if _blank(row.get("text")) else str(row["text"]),
    )


def load_items(path: str | os.PathLike) -> list[Item]:
    """Read items from ``.csv`` (with a header row) or ``.jsonl`` / ``.ndjson``.

    Columns / keys: ``gold`` (required), ``score`` and/or ``pred``, and
    optionally ``id`` and ``text``. Others are ignored.
    """
    path = os.fspath(path)
    extension = os.path.splitext(path)[1].lower()
    items = []
    if extension == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if not any(not _blank(v) for v in row.values()):
                    continue
                items.append(_item(row, f"{path}, line {reader.line_num}"))
    elif extension in (".jsonl", ".ndjson"):
        with open(path, encoding="utf-8-sig") as handle:
            for number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                where = f"{path}, line {number}"
                try:
                    row = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f"{where}: not valid JSON ({exc})") from None
                if not isinstance(row, dict):
                    raise ValueError(f"{where}: expected a JSON object")
                items.append(_item(row, where))
    else:
        raise ValueError(f"{path}: unsupported format; use .csv, .jsonl or .ndjson")
    return items


# --------------------------------------------------------------------------
# Scoring


def _predictions(items: Sequence[Item], threshold: float | None, use_pred: bool) -> list[bool]:
    out = []
    for index, item in enumerate(items):
        if use_pred:
            if item.pred is None:
                raise ValueError(f"item {index} ({item.id!r}) has no 'pred'")
            out.append(item.pred)
        else:
            if item.score is None:
                raise ValueError(f"item {index} ({item.id!r}) has no 'score'")
            out.append(threshold is not None and item.score >= threshold)
    return out


def _count(items: Sequence[Item], predictions: Sequence[bool]) -> Confusion:
    tp = fp = fn = tn = 0
    for item, predicted in zip(items, predictions):
        if predicted and item.gold:
            tp += 1
        elif predicted:
            fp += 1
        elif item.gold:
            fn += 1
        else:
            tn += 1
    return Confusion(tp=tp, fp=fp, fn=fn, tn=tn)


def confusion(items: Iterable[Item], threshold: float | None = None) -> Confusion:
    """Confusion counts at a threshold, or from ``pred`` when it is None."""
    items = list(items)
    return _count(items, _predictions(items, threshold, use_pred=threshold is None))


def _digest(items: Sequence[Item]) -> str:
    lines = sorted(f"{int(i.gold)}\t{i.score!r}\n" for i in items)
    return hashlib.sha256("".join(lines).encode("ascii")).hexdigest()


def score_at(items: Iterable[Item], threshold: "float | ThresholdChoice") -> Result:
    """Score items at a threshold (positive when ``score >= threshold``).

    Pass the :class:`ThresholdChoice` from :func:`best_f1_threshold` rather
    than its number, and the result records whether the threshold was chosen
    on these same items.
    """
    items = list(items)
    if isinstance(threshold, ThresholdChoice):
        value = threshold.threshold
        tuned = _digest(items) == threshold.data_digest
        return Result(_count(items, _predictions(items, value, use_pred=False)), value, tuned)
    value = float(threshold)
    if math.isnan(value):
        raise ValueError("threshold is NaN")
    return Result(_count(items, _predictions(items, value, use_pred=False)), value, None)


def score_predictions(items: Iterable[Item]) -> Result:
    """Score items by their ``pred`` field."""
    items = list(items)
    return Result(_count(items, _predictions(items, None, use_pred=True)))


def best_f1_threshold(items: Iterable[Item]) -> ThresholdChoice:
    """Find the threshold with the highest F1 on these items.

    Candidates are the distinct scores present. Items with equal scores
    always fall on the same side. When several thresholds give the same F1,
    the highest threshold is returned.

    This is for giving a baseline its best case. The numbers in ``result``
    are then tuned on the data they describe and are flagged as such.
    """
    items = list(items)
    _predictions(items, 0.0, use_pred=False)  # every item must have a score
    digest = _digest(items)
    positives = sum(1 for i in items if i.gold)
    ordered = sorted(items, key=lambda i: i.score, reverse=True)
    best: tuple[int, int, float] | None = None  # (2*tp, tp+fp+positives, threshold)
    tp = fp = 0
    candidates = 0
    index = 0
    while index < len(ordered):
        score = ordered[index].score
        while index < len(ordered) and ordered[index].score == score:
            if ordered[index].gold:
                tp += 1
            else:
                fp += 1
            index += 1
        candidates += 1
        numerator, denominator = 2 * tp, tp + fp + positives
        # Exact comparison of fractions; strict, so the highest threshold
        # wins a tie.
        if numerator > 0 and (best is None or numerator * best[1] > best[0] * denominator):
            best = (numerator, denominator, score)
    threshold = best[2] if best else None
    result = Result(
        _count(items, _predictions(items, threshold, use_pred=False)), threshold, True
    )
    return ThresholdChoice(threshold, result, candidates, digest)


def errors(items: Iterable[Item], threshold: "float | ThresholdChoice | None" = None) -> Errors:
    """List every false positive and false negative, in input order.

    With ``threshold`` None the ``pred`` field decides.
    """
    items = list(items)
    if isinstance(threshold, ThresholdChoice):
        predictions = _predictions(items, threshold.threshold, use_pred=False)
    else:
        predictions = _predictions(items, threshold, use_pred=threshold is None)
    return Errors(
        false_positives=tuple(i for i, p in zip(items, predictions) if p and not i.gold),
        false_negatives=tuple(i for i, p in zip(items, predictions) if not p and i.gold),
    )


def wilson_interval(
    successes: int, n: int, confidence: float = 0.95
) -> tuple[float, float] | None:
    """Wilson score interval for a proportion, without continuity correction.

    Returns ``(low, high)``, or None when ``n`` is 0.
    """
    if n < 0 or successes < 0 or successes > n:
        raise ValueError(f"need 0 <= successes <= n, got {successes} of {n}")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    if n == 0:
        return None
    z = NormalDist().inv_cdf(0.5 + confidence / 2)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    low = 0.0 if successes == 0 else max(0.0, centre - half)
    high = 1.0 if successes == n else min(1.0, centre + half)
    return low, high
