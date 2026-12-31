"""Public profiles and unique name reservations."""

from __future__ import annotations

import re
import time

import storage
from api_utils import parse_body

NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._'’-]*[A-Za-z0-9]")


def normalize_name(
    value,
    field_name: str,
    label: str,
    maximum_length: int,
) -> tuple[str, str]:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")

    display_name = re.sub(r"\s+", " ", value.strip())
    if not 3 <= len(display_name) <= maximum_length:
        raise ValueError(
            f"{label} name must be between 3 and {maximum_length} characters"
        )
    if not NAME_PATTERN.fullmatch(display_name):
        raise ValueError(
            f"{label} name may use letters, numbers, spaces, periods, apostrophes, underscores, and hyphens"
        )
    normalized_name = display_name.casefold().replace("’", "'")
    return display_name, normalized_name


def normalize_leaderboard_name(value) -> tuple[str, str]:
    return normalize_name(value, "leaderboardName", "Leaderboard", 24)


def profile_item_key(user_id: str) -> str:
    return f"user#{user_id}"


def name_item_key(normalized_name: str) -> str:
    return f"name#{normalized_name}"


def get_profile(user_id: str) -> dict | None:
    result = storage.profiles_table().get_item(Key={"profileKey": profile_item_key(user_id)})
    return result.get("Item")


def delete_name_reservation(table, user_id: str, normalized_name: str) -> None:
    try:
        table.delete_item(
            Key={"profileKey": name_item_key(normalized_name)},
            ConditionExpression="ownerId = :owner",
            ExpressionAttributeValues={":owner": user_id},
        )
    except Exception as error:
        if not storage.is_conditional_failure(error):
            raise


def put_profile(user_id: str, event: dict) -> dict:
    display_name, normalized_name = normalize_leaderboard_name(
        parse_body(event).get("leaderboardName")
    )
    table = storage.profiles_table()
    existing = get_profile(user_id)
    previous_name = existing.get("normalizedName") if existing else None

    try:
        table.put_item(
            Item={
                "profileKey": name_item_key(normalized_name),
                "recordType": "leaderboardName",
                "normalizedName": normalized_name,
                "displayName": display_name,
                "ownerId": user_id,
            },
            ConditionExpression="attribute_not_exists(profileKey) OR ownerId = :owner",
            ExpressionAttributeValues={":owner": user_id},
        )
    except Exception as error:
        if storage.is_conditional_failure(error):
            raise ValueError("That leaderboard name is already taken") from error
        raise

    profile = {
        "profileKey": profile_item_key(user_id),
        "recordType": "profile",
        "leaderboardName": display_name,
        "normalizedName": normalized_name,
        "updatedAt": int(time.time() * 1000),
    }
    try:
        table.put_item(Item=profile)
    except Exception:
        if previous_name != normalized_name:
            delete_name_reservation(table, user_id, normalized_name)
        raise

    if previous_name and previous_name != normalized_name:
        delete_name_reservation(table, user_id, previous_name)
    storage.invalidate_leaderboards("nfl", "nba")
    return profile


def delete_profile(user_id: str) -> None:
    table = storage.profiles_table()
    existing = get_profile(user_id)
    table.delete_item(Key={"profileKey": profile_item_key(user_id)})
    storage.invalidate_leaderboards("nfl", "nba")
    if existing and existing.get("normalizedName"):
        delete_name_reservation(table, user_id, existing["normalizedName"])


def public_profile(profile: dict) -> dict:
    return {
        "leaderboardName": profile["leaderboardName"],
        "updatedAt": profile["updatedAt"],
    }
