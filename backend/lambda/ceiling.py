"""Maximize one entry over legal playoff brackets consistent with official results."""
from functools import lru_cache
from itertools import combinations, permutations, product

from results_updater import TEAM_INFO


@lru_cache(maxsize=256)
def paths(size, first_locked, second_locked, champion):
    """All conference finishes by zero-based seed, shared by every entry and mode."""
    pairs = ((0, 7), (3, 4), (1, 6), (2, 5)) if size == 8 else ((1, 6), (2, 5), (3, 4))
    finishes = []
    for first in product(*pairs):
        if not first_locked.issubset(first):
            continue
        if size == 8:
            second_pairs = first[:2], first[2:]
        else:
            high, middle, low = sorted(first)
            second_pairs = (0, low), (high, middle)
        for second in product(*second_pairs):
            if second_locked.issubset(second):
                for winner in second:
                    if champion is None or champion == winner:
                        finishes.append((first, second, winner))
    return tuple(finishes)


def play_in_fields(locked, contenders, games):
    """The 7/8 loser gets a second chance against the 9/10 winner."""
    a, b, c, d = contenders
    for seven, challenger in product((a, b), (c, d)):
        loser = b if seven == a else a
        for eight in (loser, challenger):
            seeds = locked[:6] + (seven, eight)
            if any(t and t != s for t, s in zip(locked, seeds)):
                continue
            outcomes = {frozenset((a, b)): seven, frozenset((c, d)): challenger,
                        frozenset((loser, challenger)): eight}
            if all(outcomes.get(pair) == team for pair, team in games.items()
                   if pair.issubset(contenders)):
                yield seeds


def selections(pool, required, predicted, count):
    """Unpicked, unconfirmed teams in interchangeable slots score identically."""
    if not required <= pool or len(required) > count or len(pool) < count:
        return
    free = pool - required
    scoring = free.intersection(predicted)
    vacancies = count - len(required)
    # Replacing an optional zero-point team by an unused pick can only help.
    fillers = sorted(free - scoring)[:max(0, vacancies - len(scoring))]
    for chosen in combinations(sorted(scoring), min(vacancies, len(scoring))):
        yield required.union(chosen, fillers)


def fields(conf, teams, predicted, locked, required, results):
    """Yield sets of division winners and wild cards, or a single NBA pool."""
    markers = results.get("qualification", {})
    eligible = {t for t in teams if markers.get(t) != "e"}
    if len(locked) == 8:
        for selected in selections(eligible, required, predicted, 8):
            yield (selected,)
        return

    leaders = results.get("divisionWinners", {}).get(conf, {})
    wild = {t for t in teams if markers.get(t) == "y"} | set(filter(bool, locked[4:]))
    required = required | wild
    fixed = set(filter(bool, locked[:4])) | set(filter(bool, leaders.values()))
    options = []
    for division in ("East", "North", "South", "West"):
        pool = {t for t in eligible - wild if TEAM_INFO[t][1] == division}
        candidates = pool & fixed or pool
        # Only one representative of unpicked, uncommitted teams per division.
        relevant = candidates & required.union(predicted, fixed)
        choices = sorted(relevant, key=lambda t: (t not in predicted[:4], t not in required, t))
        options.append(choices + sorted(candidates - relevant)[:1])
    for winners in product(*options):
        top = set(winners)
        if not fixed <= top:
            continue
        for rest in selections(eligible - top, required - top, predicted, 3):
            yield top, rest


def seed_orders(pool, locked, predicted):
    """Try the order preserving all available exact-seed bonuses first."""
    free = pool.difference(locked)
    preferred = free.intersection(t for i, t in enumerate(predicted) if not locked[i])
    fillers = iter(sorted(free - preferred))
    order = [t if t in preferred else next(fillers)
             for i, t in enumerate(predicted) if not locked[i]]
    for perm in permutations(order):
        remaining = iter(perm)
        yield tuple(t or next(remaining) for t in locked)


def conference_maximum(conf, teams, predicted, results, points, games):
    size = len(predicted)
    locked = tuple(results.get("seeds", {}).get(conf, ()))
    locked += ("",) * (size - len(locked))
    rounds = results.get("roundWinners", {})
    first = teams.intersection(rounds.get("wildCard", ()))
    second = teams.intersection(rounds.get("divisional", ()))
    champion = rounds.get("conferenceChampions", {}).get(conf)
    required = set(results.get("playoffTeams", {}).get(conf, ())) | first | second
    required.update(filter(bool, (*locked, champion)))
    contenders = results.get("playIn", {}).get(conf)

    def value(slot, team):
        return points.get((slot, team), 0)

    def evaluate(seeds):
        positions = {t: i for i, t in enumerate(seeds)}
        if not required.issubset(positions):
            return -1
        finishes = paths(size, frozenset(positions[t] for t in first),
                         frozenset(positions[t] for t in second), positions.get(champion))
        if not finishes:
            return -1
        base = sum(value("field", t) + value(i, t) for i, t in enumerate(seeds))
        if size == 7:
            base += sum(value("division", t) for t in seeds[:4])
        opening = [value("first", t) for t in seeds]
        semifinal = [value("second", t) for t in seeds]
        # Only one conference can earn the entry's title pick. Until the final
        # is settled its predicted champion can beat any opposing finalist.
        final = [value("conference", t) + value("title", t) for t in seeds]
        return base + max(sum(map(opening.__getitem__, r1)) + semifinal[a] + semifinal[b] + final[w]
                          for r1, (a, b), w in finishes)

    if all(locked):
        return evaluate(locked)
    if contenders:
        return max((evaluate(s) for s in play_in_fields(locked, contenders, games)), default=-1)

    # Before seeding, search only fields that can still improve the best score.
    # These independent award sums are pruning bounds, never returned as scores.
    potential = {t: sum(value(k, t) for k in ("field", "first", "second", "conference", "title"))
                 for t in teams}
    perfect = sum(potential[t] + value(i, t) + value("division", t)
                  for i, t in enumerate(predicted))
    best = -1
    for pools in fields(conf, teams, predicted, locked, required, results):
        base = sum(potential[t] for pool in pools for t in pool)
        if size == 7:
            base += sum(value("division", t) for t in pools[0])
        split = len(pools[0])
        upper = base + sum(value(i, t) for i, t in enumerate(predicted)
                           if t in pools[0 if i < split else 1] and locked[i] in ("", None, t))
        if upper <= best:
            continue
        top = seed_orders(pools[0], locked[:split], predicted[:split])
        rest = list(seed_orders(pools[1], locked[split:], predicted[split:])) if size == 7 else [()]
        for head in top:
            for tail in rest:
                seeds = head + tail
                bound = base + sum(value(i, t) for i, t in enumerate(seeds))
                if bound > best:
                    best = max(best, evaluate(seeds))
                if best == perfect:
                    return best
            if best >= upper:
                break
    return best


def maximum(sport, prediction, results, points, games, nba_teams):
    total = 0
    for conf, predicted in prediction["seeds"].items():
        teams = (set(nba_teams[conf]) if sport == "nba" else
                 {t for t, (c, _) in TEAM_INFO.items() if c == conf})
        score = conference_maximum(conf, teams, predicted, results, points, games)
        if score < 0:
            return None  # Inconsistent official facts cannot certify a ceiling.
        total += score
    return total / 100
