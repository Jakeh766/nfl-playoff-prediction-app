"""Run both sports within the existing scheduled Lambda and IAM permissions."""
import logging
import os
from functools import lru_cache


def handler(event, context):
    import nba_results_updater
    import results_updater

    event = event if isinstance(event, dict) else {}
    if event.get("sport") == "nba":
        return nba_results_updater.handler(event, context)
    if event.get("source") != "aws.events":
        return results_updater.handler(event, context)

    # Reuse the large NFL feed across scoring and forecasts within this run only.
    @lru_cache(maxsize=1)
    def schedule():
        return results_updater.nfl_schedule()

    def nba_schedule():
        return results_updater.season_schedule(nba_results_updater.BASE_URL, nba_results_updater.SEASON - 1,
                                               10, 6, nba_results_updater.fetch_json)

    results = {}
    failed = []
    for sport, updater in (("nfl", results_updater), ("nba", nba_results_updater)):
        try:
            kwargs = {"schedule": schedule} if sport == "nfl" else {}
            results[sport] = updater.handler(event, context, **kwargs)
        except Exception:
            logging.exception("%s results ingestion failed", sport)
            failed.append(sport)
    if os.environ.get("RESULTS_TABLE"):
        for sport, feed in (("nfl", schedule), ("nba", nba_schedule)):
            try:
                import forecast_model
                forecast_model.refresh(sport, feed, results_updater.results_table())
            except Exception:
                logging.exception("%s forecast unavailable, retaining previous snapshot", sport)
    if failed:
        raise RuntimeError("Results ingestion failed for " + ", ".join(failed))
    return results
