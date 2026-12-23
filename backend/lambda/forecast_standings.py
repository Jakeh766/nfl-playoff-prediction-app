"""Resolve simulated standings using completed games and the current draw."""
from collections import defaultdict
from itertools import groupby

# Division membership for the seasons in the replay and live schedule.
NBA_DIVISIONS = (
    ("Boston Celtics", "Brooklyn Nets", "New York Knicks", "Philadelphia 76ers", "Toronto Raptors"),
    ("Chicago Bulls", "Cleveland Cavaliers", "Detroit Pistons", "Indiana Pacers", "Milwaukee Bucks"),
    ("Atlanta Hawks", "Charlotte Hornets", "Miami Heat", "Orlando Magic", "Washington Wizards"),
    ("Denver Nuggets", "Minnesota Timberwolves", "Oklahoma City Thunder", "Portland Trail Blazers", "Utah Jazz"),
    ("Golden State Warriors", "Los Angeles Clippers", "Los Angeles Lakers", "Phoenix Suns", "Sacramento Kings"),
    ("Dallas Mavericks", "Houston Rockets", "Memphis Grizzlies", "New Orleans Pelicans", "San Antonio Spurs"),
)


class Standings:
    def __init__(self, inputs, conferences, nfl_info, basketball):
        self.basketball = basketball
        self.div = ({t: i for i, members in enumerate(NBA_DIVISIONS) for t in members} if basketball
                    else {t: pair for t, pair in nfl_info.items()})
        self.conf = {t: c for c, teams in conferences.items() for t in teams}
        self.groups = defaultdict(lambda: defaultdict(list))
        for t, c in self.conf.items():
            self.groups[c][self.div[t]].append(t)

        self.schedule = defaultdict(lambda: defaultdict(list))
        self.winners = []
        for a, b, diff in inputs.completed:
            self.add(a, b, a if diff > 0 else b if diff < 0 else None)
        self.start = len(self.winners)
        for a, b, *_ in inputs.remaining:
            self.add(a, b, None)
        self.counts = {t: sum(map(len, self.schedule[t].values())) for t in self.conf}
        self.equal = len(set(self.counts.values())) == 1
        self.conference_games = {t: [i for o, games in self.schedule[t].items()
                                     if self.conf[o] == c for i in games] for t, c in self.conf.items()}

    def add(self, a, b, winner):
        self.schedule[a][b].append(len(self.winners))
        self.schedule[b][a].append(len(self.winners))
        self.winners.append(winner)

    def rate(self, t, opponents, minimum=1):
        wins = played = 0
        for other in opponents:
            for i in self.schedule[t].get(other, ()):
                winner = self.winners[i]
                wins += .5 if winner is None else winner == t
                played += 1
        return wins / played if played >= minimum else None

    def head(self, teams, sweep):
        rates = {}
        for t in teams:
            if sweep and any(other != t and other not in self.schedule[t] for other in teams):
                rates[t] = .5
                continue
            rate = self.rate(t, teams)
            rates[t] = .5 if sweep and rate not in (0, 1) else rate
        return rates

    def conference_rate(self, team):
        games = self.conference_games[team]
        if not games:
            return None
        wins = 0
        for i in games:
            winner = self.winners[i]
            wins += .5 if winner is None else winner == team
        return wins / len(games)

    def resolve(self, teams, leaders=None):
        """Input is shuffled for unresolved ties. Restart criteria for smaller ties."""
        if len(teams) < 2:
            return teams
        same = all(self.div[t] == self.div[teams[0]] for t in teams)
        multi = len(teams) > 2
        if self.basketball:
            criteria = ["leader", "head"] if multi else ["head", "leader"]
            if same:
                criteria.append("division")
            criteria.append("conference")
        else:
            criteria = (["head", "division", "common", "conference"] if same
                        else ["head", "conference", "common"])
        for rule in criteria:
            if rule == "head":
                scores = self.head(teams, not self.basketball and multi and not same)
            elif rule == "leader":
                if not leaders:
                    continue
                scores = {t: t in leaders for t in teams}
            elif rule == "common":
                common = set.intersection(*(set(self.schedule[t]) for t in teams))
                scores = {t: self.rate(t, common, 1 if same else 4) for t in teams}
            elif rule == "division":
                scores = {t: self.rate(t, self.groups[self.conf[t]][self.div[t]]) for t in teams}
            else:
                scores = {t: self.conference_rate(t) for t in teams}
            if None in scores.values() or len(set(scores.values())) == 1:
                continue
            ordered = sorted(teams, key=scores.get, reverse=True)
            if not self.basketball:
                # Award one place, then restart for the rest.
                best = [t for t in ordered if scores[t] == scores[ordered[0]]]
                winner = self.resolve(best)[0]
                return [winner] + self.resolve([t for t in teams if t != winner])
            return [t for _, group in groupby(ordered, scores.get) for t in self.resolve(list(group), leaders)]
        return teams

    def ranked(self, conf, teams, wins, rng, results):
        key = wins.__getitem__ if self.equal else lambda t: wins[t] / max(1, self.counts[t])
        order = sorted(teams, key=lambda t: (key(t), rng.random()), reverse=True)
        if not self.basketball:
            # Determine division champions first. A wild card cannot affect a
            # tie between two division winners, even if their records match.
            locked = results.get("seeds", {}).get(conf, [])
            markers = results.get("qualification", {})
            eligible = [t for t in order if markers.get(t) != "e"]
            winners = dict(results.get("divisionWinners", {}).get(conf, {}))
            for t in locked[:4]:
                if t:
                    winners[self.div[t][1]] = t
            for t in eligible:
                division = self.div[t][1]
                if division in winners or markers.get(t) == "y" or t in locked[4:]:
                    continue
                tied = [o for o in eligible if self.div[o] == self.div[t] and key(t) == key(o)
                        and markers.get(o) != "y" and o not in locked[4:]]
                winners[division] = self.resolve(tied)[0]
            leaders = set(winners.values())
            first = [t for t in eligible if t in leaders]
            others = [t for t in eligible if t not in leaders]
            return self.order_ties(first, key, 4) + self.order_ties(others, key, 3)
        return self.order_ties(order, key, 10)

    def order_ties(self, order, key, limit):
        leaders = set()
        ranked = []
        for _, block in groupby(order, key):
            tied = list(block)
            if len(tied) == 1 or len(ranked) >= limit:
                ranked.extend(tied)
                continue
            if not self.basketball and len(tied) == 2:
                ranked.extend(self.resolve(tied))
                continue
            # First establish division precedence. Only the highest-ranked tied
            # club in each NFL division may enter a cross-division comparison.
            divisions = defaultdict(list)
            for t in tied:
                divisions[self.div[t]].append(t)
            queues = {d: self.resolve(group) for d, group in divisions.items()}
            if self.basketball:
                for d, queue in queues.items():
                    if not any(self.div[t] == d for t in ranked):
                        leaders.add(queue[0])
                ranked.extend(self.resolve(tied, leaders))
            else:
                while queues:
                    best = self.resolve([q[0] for q in queues.values()])[0]
                    ranked.append(best)
                    d = self.div[best]
                    queues[d].pop(0)
                    if not queues[d]:
                        del queues[d]
        return ranked
