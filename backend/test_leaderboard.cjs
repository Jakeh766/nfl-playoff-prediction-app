const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = vm.createContext({});
vm.runInContext(require("./frontend-source.cjs")("leaderboard.js"), context);

test('NBA uses a fixed eight-team bracket and invalidates downstream winners', () => {
  const nba = vm.createContext({ IS_NBA: true });
  vm.runInContext(require("./frontend-source.cjs")("leaderboard.js"), nba);
  nba.seeds = { East: ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight'] };
  nba.picks = { East: { 'r1-1-8': 'eight', 'r1-4-5': 'four', 'r1-2-7': 'two', 'r1-3-6': 'three', 'div-1': 'eight', 'div-2': 'two', conf: 'eight' } };
  const games = () => JSON.parse(vm.runInContext('JSON.stringify(buildConferenceGames(seeds, picks, "East"))', nba));
  assert.equal(games().wildCard.length, 4);
  assert.deepEqual(games().divisional[0].teams.map(t => t.name), ['eight', 'four']);
  assert.deepEqual(games().divisional[1].teams.map(t => t.name), ['two', 'three']);
  nba.picks.East['r1-1-8'] = 'one';
  assert.equal(games().championship[0].teams[0], null);
  assert.equal(games().championship[0].teams[1].name, 'two');
});

test('public NFL bracket connects the bye and reseeded opponent to the first divisional game', () => {
  const nfl = vm.createContext({ IS_NBA: false });
  vm.runInContext(require("./frontend-source.cjs")("leaderboard.js"), nfl);
  const seeds = { AFC: ['one', 'two', 'three', 'four', 'five', 'six', 'seven'] };
  for (const [second, third, opponent] of [
    ['two', 'three', 'five'], ['two', 'six', 'six'], ['seven', 'six', 'seven'],
  ]) {
    const AFC = { 'wc-2-7': second, 'wc-3-6': third, 'wc-4-5': 'five' };
    const games = nfl.publicConferenceGames("AFC", { seeds, picks: { AFC } });
    assert.equal(games.wildCard.length, 4);
    assert.equal(games.wildCard[0].teams[0].name, 'one');
    assert.equal(AFC[games.wildCard[1].id], opponent);
    assert.equal(games.divisional[0].teams[1].name, opponent);
  }
  const partial = nfl.publicConferenceGames("AFC", { seeds });
  assert.equal(partial.divisional[0].teams[1], null);
});

test('local preview has enough entries to exercise leaderboard scrolling', () => {
  assert.equal(vm.runInContext('LOCAL_PREVIEW_LEADERBOARD_NAMES.length', context), 16);
});

test('public leaderboard ranks and sorts by the selected scoring mode', () => {
  const entry = (name, classic, vegas) => ({
    leaderboardName: name,
    scores: { classic, vegas },
  });
  const entries = [
    entry('Zoe', { regularSeason: 55, playoffs: 35, total: 90 }, { regularSeason: 40, playoffs: 30, total: 70 }),
    entry('Adam', { regularSeason: 60, playoffs: 20, total: 80 }, { regularSeason: 65, playoffs: 35, total: 100 }),
    entry('Maya', { regularSeason: 45, playoffs: 25, total: 70 }, { regularSeason: 50, playoffs: 30, total: 80 }),
  ];
  context.entries = entries;

  const rankedNames = (mode) => Array.from(vm.runInContext(
    `rankLeaderboardEntries(entries, '${mode}').map((entry) => entry.leaderboardName)`,
    context,
  ));
  const namesFor = (key, mode, direction = 'descending') => Array.from(vm.runInContext(
    `sortLeaderboardEntries(rankLeaderboardEntries(entries, '${mode}'), { key: '${key}', direction: '${direction}' }, '${mode}').map((entry) => entry.leaderboardName)`,
    context,
  ));

  assert.deepEqual(rankedNames('classic'), ['Zoe', 'Adam', 'Maya']);
  assert.deepEqual(rankedNames('vegas'), ['Adam', 'Maya', 'Zoe']);
  assert.deepEqual(namesFor('rank', 'vegas', 'ascending'), ['Adam', 'Maya', 'Zoe']);
  assert.deepEqual(namesFor('player', 'classic', 'ascending'), ['Adam', 'Maya', 'Zoe']);
  assert.deepEqual(namesFor('field', 'classic'), ['Adam', 'Zoe', 'Maya']);
  assert.deepEqual(namesFor('playoffs', 'classic'), ['Zoe', 'Maya', 'Adam']);
  assert.deepEqual(namesFor('total', 'vegas'), ['Adam', 'Maya', 'Zoe']);
  assert.equal(entries[0].scores.classic.total, 90);
  assert.equal(entries[0].scores.vegas.total, 70);
  assert.equal('upsetBonus' in entries[0].scores.vegas, false);
});

test('zero-score players remain alphabetized and unranked', () => {
  context.tiedEntries = [
    { leaderboardName: 'Charlie', total: 0, regularSeason: 0, playoffs: 0 },
    { leaderboardName: 'Alpha', total: 0, regularSeason: 0, playoffs: 0 },
    { leaderboardName: 'Bravo', total: 0, regularSeason: 0, playoffs: 0 },
  ];

  assert.deepEqual(
    Array.from(vm.runInContext(
      'rankLeaderboardEntries(tiedEntries).map((entry) => [entry.leaderboardName, entry.rank])',
      context,
    ), (entry) => Array.from(entry)),
    [['Alpha', null], ['Bravo', null], ['Charlie', null]],
  );
});

test('all ranked places use plain numbers', () => {
  assert.equal(vm.runInContext('formatLeaderboardRank(1)', context), '1');
  assert.equal(vm.runInContext('formatLeaderboardRank(2)', context), '2');
  assert.equal(vm.runInContext('formatLeaderboardRank(3)', context), '3');
  assert.equal(vm.runInContext('formatLeaderboardRank(4)', context), '4');
  assert.equal(vm.runInContext('formatLeaderboardRank(null)', context), '—');
});

test('Upset Edge zero scores do not show unnecessary decimals', () => {
  assert.equal(vm.runInContext('formatLeaderboardScore(0, 2)', context), '0');
  assert.equal(vm.runInContext('formatLeaderboardScore(7.25, 2)', context), '7.25');
});

test('private leaderboard reads only its fixed scoring mode', () => {
  context.privateEntry = {
    leaderboardName: 'Group Player',
    scoringOption: 'vegas',
    regularSeason: 42.25,
    playoffs: 18.5,
    total: 60.75,
    scores: { vegas: { regularSeason: 42.25, playoffs: 18.5, total: 60.75 } },
  };

  assert.equal(vm.runInContext(`leaderboardSortValue(privateEntry, 'total', 'vegas')`, context), 60.75);
  assert.equal(vm.runInContext(`leaderboardSortValue(privateEntry, 'total', 'classic')`, context), null);
});

test('preseason status stops at each sport’s kickoff, including when dev picks stay open', () => {
  const status = 'Preseason — scoring has not started';
  const season = vm.createContext({ state: {}, IS_NBA: false, NBA_SEASON: { lockAt: '2026-10-20T19:00:00Z' } });
  vm.runInContext(require("./frontend-source.cjs")("leaderboard.js"), season);
  const display = time => season.seasonStatusText(status, Date.parse(time));
  assert.equal(display('2026-09-10T00:19:59Z'), status);
  assert.equal(display('2026-09-10T00:20:00Z'), '');
  assert.equal(display('2026-10-07T12:00:00Z'), '');
  season.IS_NBA = true;
  assert.equal(display('2026-10-07T12:00:00Z'), status);
  assert.equal(display('2026-10-20T19:00:00Z'), '');
  season.IS_NBA = false;
  season.state.predictionWindow = { lockAt: '2027-09-09T00:20:00Z', devNflUnlocked: true, locked: false };
  assert.equal(display('2027-09-09T00:19:59Z'), status);
  assert.equal(display('2027-09-09T00:20:00Z'), '');
  season.state.predictionClockOffset = 1000;
  assert.equal(display('2027-09-09T00:19:59Z'), '');
  for (const message of ['Loading leaderboard…', 'Results unavailable', 'Playoffs in progress']) {
    assert.equal(season.seasonStatusText(message), message);
  }
});

test('bundled NFL preseason cutoff matches both deployment configurations', () => {
  const source = require("./frontend-source.cjs")("leaderboard.js");
  for (const environment of ['dev', 'prod']) {
    const config = fs.readFileSync(`${__dirname}/../terraform/envs/${environment}/terraform.tfvars`, 'utf8');
    const cutoff = config.match(/prediction_lock_at\s*=\s*"([^"]+)"/)[1];
    assert.ok(source.includes(`"${cutoff}"`), `${environment} kickoff must match the UI fallback`);
  }
});

test('identical scoring results share competition ranks in both scoring modes', () => {
  context.tied = [
    { leaderboardName: 'Zoe', scores: { classic: { total: 20, regularSeason: 15, playoffs: 5 }, vegas: { total: 12.5, regularSeason: 10, playoffs: 2.5 } } },
    { leaderboardName: 'Adam', scores: { classic: { total: 20, regularSeason: 15, playoffs: 5 }, vegas: { total: 12.5, regularSeason: 10, playoffs: 2.5 } } },
    { leaderboardName: 'Third', scores: { classic: { total: 20, regularSeason: 10, playoffs: 10 }, vegas: { total: 12.5, regularSeason: 9, playoffs: 3.5 } } },
    { leaderboardName: 'No picks', hasPrediction: false, total: null, regularSeason: null, playoffs: null },
  ];
  for (const mode of ['classic', 'vegas']) {
    assert.deepEqual(Array.from(vm.runInContext(`rankLeaderboardEntries(tied, '${mode}').map(entry => entry.rank)`, context)), [1, 1, 3, null]);
    assert.deepEqual(Array.from(vm.runInContext(`rankLeaderboardEntries(tied, '${mode}').map(entry => entry.tied)`, context)), [true, true, false, false]);
  }
});

test('tie markers survive sorting and preview cutoffs but skip zero scores', () => {
  const ranked = context.rankLeaderboardEntries([15, 15, 15, 10, 0, 0].map((total, index) => ({
    total, leaderboardName: String(index), projected: [40, 10, 20, 30, 60, 50][index],
  })));
  assert.equal(ranked.slice(0, 1)[0].tied, true);
  const sorted = context.sortLeaderboardEntries(ranked, { key: 'projected', direction: 'descending' });
  assert.deepEqual(Array.from(sorted, e => [e.rank, e.tied]), [
    [null, false], [null, false], [1, true], [4, false], [1, true], [1, true],
  ]);
});

test('projected points and group win chances sort independently of official rank', () => {
  context.forecasts = [
    {leaderboardName: 'First', total: 30, projected: 90, winProbability: 30},
    {leaderboardName: 'Second', total: 20, projected: 120, winProbability: 70},
    {leaderboardName: 'Missing', total: 10},
  ];
  for (const key of ['projected', 'winProbability']) {
    const ranks = vm.runInContext(`sortLeaderboardEntries(rankLeaderboardEntries(forecasts),
      {key: '${key}', direction: 'descending'}).map(entry => entry.rank)`, context);
    assert.deepEqual(Array.from(ranks), [2, 1, 3]);
  }
});
