"""DynamoDB tables, paginated reads and standings cache invalidation."""

from __future__ import annotations

import os
import time
import uuid

import boto3

import league
from league import NBA


def cache_table():
    return boto3.resource("dynamodb").Table(os.environ["CACHE_TABLE"])


def predictions_table():
    return boto3.resource("dynamodb").Table(os.environ["PREDICTIONS_TABLE"])


def profiles_table():
    return boto3.resource("dynamodb").Table(os.environ["PROFILES_TABLE"])


def groups_table():
    return boto3.resource("dynamodb").Table(os.environ["GROUPS_TABLE"])


def results_table():
    return boto3.resource("dynamodb").Table(os.environ["RESULTS_TABLE"])


def is_conditional_failure(error: Exception) -> bool:
    return (
        getattr(error, "response", {}).get("Error", {}).get("Code")
        == "ConditionalCheckFailedException"
    )


def scan_all(table, **scan_arguments) -> list[dict]:
    items = []
    while True:
        result = table.scan(**scan_arguments)
        items.extend(result.get("Items", []))
        last_key = result.get("LastEvaluatedKey")
        if not last_key:
            return items
        scan_arguments["ExclusiveStartKey"] = last_key


def query_all(table, **arguments) -> list[dict]:
    items = []
    while True:
        result = table.query(**arguments)
        items.extend(result.get("Items", []))
        if not result.get("LastEvaluatedKey"):
            return items
        arguments["ExclusiveStartKey"] = result["LastEvaluatedKey"]


def batch_get(table, key_name: str, keys) -> list[dict]:
    """Bound batches and retry throttled keys without returning partial rosters."""
    keys = list(dict.fromkeys(keys))
    items = []
    for offset in range(0, len(keys), 100):
        pending = {table.name: {"Keys": [{key_name: key} for key in keys[offset:offset + 100]],
                                "ConsistentRead": True}}
        for attempt in range(6):
            result = table.meta.client.batch_get_item(RequestItems=pending)
            items.extend(result.get("Responses", {}).get(table.name, []))
            pending = result.get("UnprocessedKeys", {})
            if not pending:
                break
            time.sleep(min(0.05 * 2 ** attempt, 1))
        else:
            raise RuntimeError("Group data is temporarily unavailable. Try again")
    return items


def leaderboard_cache_key(sport: str) -> str:
    season = NBA["season"] if sport == "nba" else league.PREDICTION_LOCK_AT[:4]
    return f"public-standings:v1:{sport}:{season}"


def invalidate_leaderboards(*sports: str) -> None:
    if not os.environ.get("CACHE_TABLE"):
        return
    for sport in sports:
        try:
            # Replacing the revision also blocks older in-flight builds from
            # putting a previous name or deleted prediction back into the cache.
            cache_table().put_item(Item={"cacheKey": leaderboard_cache_key(sport),
                                         "revision": uuid.uuid4().hex})
        except Exception:
            print('{"type":"leaderboard_cache_invalidation_failed"}')
