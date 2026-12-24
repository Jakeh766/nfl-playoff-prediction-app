"""Pregame features shared by the scheduled worker and the rolling backtest."""
import json
import math
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path


@cache
def coefficients(sport, horizon="weights"):
    return json.loads(Path(__file__).with_name("forecast_coefficients.json").read_text("utf-8"))[sport][horizon]


def logistic(value):
    return 1 / (1 + math.exp(-value))


def regular_probability(near, distant, a, b, neutral, days):
    """Smoothly transition to the eight-week forecast as the game gets farther away."""
    far = min(1., max(0., days / 56))
    return (1 - far) * near(a, b, not neutral) + far * distant(a, b, not neutral)


class Ratings:
    def __init__(self, sport, totals, games=None):
        self.length = games or (17 if sport == "nfl" else 82)
        self.half_life = 3 if sport == "nfl" else 8
        self.decay = .5 ** (1 / self.half_life)
        self.prior = {t: math.log(w / (self.length - w)) for t, w in totals.items()}
        self.opponents = defaultdict(list)
        self.record = Counter()
        self.margin = Counter()
        self.recent = Counter()
        self.weight = Counter()

    def record_game(self, home, away, difference):
        # Limit the leverage of one blowout. A tie contributes zero net wins.
        margin = max(-28, min(28, difference)) / 10
        result = (difference > 0) - (difference < 0)
        for team, opponent, sign in ((home, away, 1), (away, home, -1)):
            self.opponents[team].append(opponent)
            self.record[team] += sign * result
            self.margin[team] += sign * margin
            self.recent[team] = self.recent[team] * self.decay + sign * margin
            self.weight[team] = self.weight[team] * self.decay + 1

    def opponent_strength(self, team):
        # Only scores already observed at the forecast cutoff enter this estimate.
        k = self.half_life
        return (self.margin[team] + k * self.prior[team]) / (len(self.opponents[team]) + k)

    def features(self, team):
        opponents = self.opponents[team]
        n = len(opponents)
        progress = min(1, n / self.length)
        denominator = n + self.half_life
        return {
            "preseason_start": self.prior[team] * (1 - progress),
            "preseason_end": self.prior[team] * progress,
            "record": self.record[team] / denominator,
            "margin": self.margin[team] / denominator,
            "schedule": sum(self.opponent_strength(t) for t in opponents) / denominator,
            "recent": self.recent[team] / (self.weight[team] + self.half_life),
        }

    def matchup(self, home, away, neutral):
        a, b = self.features(home), self.features(away)
        return {"home": int(not neutral), **{key: a[key] - b[key] for key in a}}

    def predictor(self, weights):
        """Freeze strengths at this cutoff. Reuse probabilities across all draws."""
        strength = {t: sum(weights[k] * v for k, v in self.features(t).items()) for t in self.prior}

        @cache
        def chance(a, b, home=True):
            return logistic(strength[a] - strength[b] + (weights["home"] if home else 0))

        return chance
