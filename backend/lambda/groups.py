"""Private groups, commissioner actions, membership and season archives."""

from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from datetime import datetime
from decimal import Decimal

import leaderboards
import league
import profiles
import scoring
import storage
from api_utils import parse_body
from league import SPORT

GROUP_PASSWORD_ITERATIONS = 310_000
GROUP_INVITE_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{32}")
GROUP_ID_PATTERN = re.compile(r"[0-9a-f-]{36}")
GROUP_SPORTS = ("nfl", "nba")


def group_sports(group: dict) -> list[str]:
    """Groups created before sport selection remain NFL groups."""
    return group.get("sports", ["nfl"])


def validate_group_sports(value) -> list[str]:
    if not isinstance(value, list) or not value or any(
        sport not in GROUP_SPORTS for sport in value
    ) or len(set(value)) != len(value):
        raise ValueError("Choose NFL, NBA, or both for the group")
    return [sport for sport in GROUP_SPORTS if sport in value]


def normalize_group_name(value) -> tuple[str, str]:
    return profiles.normalize_name(value, "groupName", "Group", 40)


def validate_group_password(value) -> str:
    if not isinstance(value, str):
        raise ValueError("password must be a string")
    if not 6 <= len(value) <= 128:
        raise ValueError("Group password must be between 6 and 128 characters")
    return value


def hash_group_password(
    password: str,
    salt: str | None = None,
    iterations: int | None = None,
) -> tuple[str, str]:
    iteration_count = iterations or GROUP_PASSWORD_ITERATIONS
    password_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(password_salt),
        iteration_count,
    ).hex()
    return password_salt, digest


def group_item_key(group_id: str) -> str:
    return f"group#{group_id}"


def group_name_item_key(normalized_name: str) -> str:
    return f"name#{normalized_name}"


def membership_item_key(group_id: str, user_id: str) -> str:
    return f"membership#{group_id}#user#{user_id}"


def new_group_invite_code() -> str:
    return secrets.token_urlsafe(24)


def legacy_group_creator(group: dict, memberships: list[dict]) -> str | None:
    """Recover the creator for groups created before createdBy was stored."""
    created_at = group.get("createdAt")
    if created_at is None:
        return None
    creator_ids = {
        item.get("userId")
        for item in memberships
        if item.get("recordType") == "membership"
        and item.get("groupId") == group.get("groupId")
        and item.get("joinedAt") == created_at
        and isinstance(item.get("userId"), str)
    }
    return next(iter(creator_ids)) if len(creator_ids) == 1 else None


def group_commissioner_id(
    group: dict,
    memberships: list[dict] | None = None,
) -> str | None:
    """Return the current commissioner, including legacy creator fallbacks."""
    commissioner_id = group.get("commissionerId") or group.get("createdBy")
    if commissioner_id:
        return commissioner_id
    return legacy_group_creator(group, memberships or [])


def public_group(
    group: dict,
    user_id: str | None = None,
    creator_id: str | None = None,
) -> dict:
    commissioner_id = creator_id or group_commissioner_id(group)
    return {
        "groupId": group["groupId"],
        "groupName": group["groupName"],
        "createdAt": group["createdAt"],
        "scoringOption": group_scoring_option(group),
        "scoringOptions": {sport: group_scoring_option(group, sport) for sport in group_sports(group)},
        "sports": group_sports(group),
        "isCommissioner": bool(user_id and commissioner_id == user_id),
        # Kept for older deployed clients while commissioner terminology rolls out.
        "isCreator": bool(user_id and commissioner_id == user_id),
    }


def group_scoring_option(group: dict, sport: str | None = None) -> str:
    """Legacy groups retain their shared mode until a sport is explicitly changed."""
    return group.get("scoringOptions", {}).get(sport or SPORT.get(), group.get("scoringOption", "classic"))


def group_scoring_lock() -> dict:
    """Competition rules lock at the real deadline, even when dev picks are reopened."""
    window = league.prediction_window()
    deadline = calendar.timegm(time.strptime(window["lockAt"], "%Y-%m-%dT%H:%M:%SZ")) * 1000
    return {"lockAt": window["lockAt"], "locked": window["serverTime"] >= deadline}


def get_group(group_id: str) -> dict | None:
    result = storage.groups_table().get_item(Key={"groupKey": group_item_key(group_id)}, ConsistentRead=True)
    item = result.get("Item")
    return item if item and item.get("recordType") == "group" else None


def is_group_member(group_id: str, user_id: str) -> bool:
    result = storage.groups_table().get_item(
        Key={"groupKey": membership_item_key(group_id, user_id)}, ConsistentRead=True
    )
    return result.get("Item", {}).get("recordType") == "membership"


def group_records(group_id: str, prefix: str = "") -> list[dict]:
    values = {":group": group_id}
    condition = "groupId = :group"
    if prefix:
        condition += " AND begins_with(groupKey, :prefix)"
        values[":prefix"] = prefix
    return storage.query_all(storage.groups_table(), IndexName="group-records",
                     KeyConditionExpression=condition, ExpressionAttributeValues=values)


def group_memberships(group_id: str) -> list[dict]:
    candidates = group_records(group_id, "membership#")
    # GSIs are eventual. Recheck base records so kicked members cannot linger.
    return [item for item in storage.batch_get(storage.groups_table(), "groupKey",
                                      [item["groupKey"] for item in candidates])
            if item.get("recordType") == "membership"]


def user_memberships(user_id: str) -> list[dict]:
    candidates = storage.query_all(storage.groups_table(), IndexName="user-groups",
                           KeyConditionExpression="userId = :user",
                           ExpressionAttributeValues={":user": user_id})
    return [item for item in storage.batch_get(storage.groups_table(), "groupKey",
                                      [item["groupKey"] for item in candidates])
            if item.get("recordType") == "membership"]


def sport_eligibility(group: dict) -> dict:
    # Legacy records have no activation history. Preserve their recorded sports.
    return group.get("sportEligibility", {
        sport: [{"enabledAt": group["createdAt"]}] for sport in group_sports(group)
    })


def sport_eligible_at(group: dict, sport: str, cutoff: int) -> bool:
    return any(period["enabledAt"] <= cutoff < period.get("disabledAt", cutoff + 1)
               for period in sport_eligibility(group).get(sport, []))


def list_groups(user_id: str) -> dict:
    table = storage.groups_table()
    memberships = user_memberships(user_id)
    groups = []
    for group in storage.batch_get(table, "groupKey", [group_item_key(item["groupId"]) for item in memberships]):
        if group and group.get("recordType") == "group" and SPORT.get() in group_sports(group):
            groups.append(
                public_group(
                    group,
                    user_id,
                    group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group["groupId"])),
                )
            )
    groups.sort(key=lambda group: group["groupName"].casefold())
    return {"groups": groups}


def create_group(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    group_name, normalized_name = normalize_group_name(body.get("groupName"))
    password = validate_group_password(body.get("password"))
    scoring_option = body.get("scoringOption", "classic")
    sports = validate_group_sports(body.get("sports", [SPORT.get()]))
    if scoring_option not in ("classic", "vegas"):
        raise ValueError("Choose Classic or Upset Edge scoring")
    group_id = str(uuid.uuid4())
    created_at = int(time.time() * 1000)
    salt, digest = hash_group_password(password)
    table = storage.groups_table()
    name_key = group_name_item_key(normalized_name)
    group_key = group_item_key(group_id)

    try:
        table.put_item(
            Item={
                "groupKey": name_key,
                "recordType": "groupName",
                "normalizedName": normalized_name,
                "groupId": group_id,
            },
            ConditionExpression="attribute_not_exists(groupKey)",
        )
    except Exception as error:
        if storage.is_conditional_failure(error):
            raise ValueError("That group name is already taken") from error
        raise

    group = {
        "groupKey": group_key,
        "recordType": "group",
        "groupId": group_id,
        "groupName": group_name,
        "normalizedName": normalized_name,
        "createdBy": user_id,
        "commissionerId": user_id,
        "scoringOption": scoring_option,
        "sports": sports,
        "sportEligibility": {sport: [{"enabledAt": created_at}] for sport in sports},
        "passwordSalt": salt,
        "passwordHash": digest,
        "passwordIterations": GROUP_PASSWORD_ITERATIONS,
        # Shared group credential, readable only through the member-only invite API.
        # Keep the hash for join validation; DynamoDB encrypts the record at rest.
        "shareablePassword": password,
        "inviteCode": new_group_invite_code(),
        "createdAt": created_at,
    }
    try:
        table.put_item(Item=group, ConditionExpression="attribute_not_exists(groupKey)")
        table.put_item(
            Item={
                "groupKey": membership_item_key(group_id, user_id),
                "recordType": "membership",
                "groupId": group_id,
                "userId": user_id,
                "joinedAt": created_at,
            },
            ConditionExpression="attribute_not_exists(groupKey)",
        )
    except Exception:
        table.delete_item(Key={"groupKey": group_key})
        table.delete_item(Key={"groupKey": name_key})
        raise
    return public_group(group, user_id)


def commissioner_condition(group: dict, user_id: str) -> dict:
    """Guard a write against a concurrent role change, including legacy groups."""
    if group.get("commissionerId"):
        condition = "commissionerId = :commissioner"
    elif group.get("createdBy"):
        condition = "attribute_not_exists(commissionerId) AND createdBy = :commissioner"
    else:
        # No placeholder is needed when the commissioner was inferred from members.
        return {"ConditionExpression": "attribute_exists(groupKey) AND "
                "attribute_not_exists(commissionerId) AND attribute_not_exists(createdBy)"}
    return {"ConditionExpression": condition,
            "ExpressionAttributeValues": {":commissioner": user_id}}


def update_group_settings(group_id: str, user_id: str, event: dict) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = storage.groups_table()
    commissioner_id = group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group_id))
    if commissioner_id != user_id:
        raise PermissionError("Only the group commissioner can change competition settings")
    body = parse_body(event)
    if not isinstance(body, dict) or set(body) - {"groupName", "sports", "scoringOption", "password"}:
        raise ValueError("Choose groupName, sports, scoringOption, or password to change")
    if not body:
        raise ValueError("Choose a group setting to change")
    sports = validate_group_sports(body["sports"]) if "sports" in body else group_sports(group)
    updates, values = [], {}
    renamed = False
    if "groupName" in body:
        name, normalized = normalize_group_name(body["groupName"])
        renamed = normalized != group["normalizedName"]
        updates.extend(["groupName = :name", "normalizedName = :normalized"])
        values.update({":name": name, ":normalized": normalized,
                       ":previousName": group["normalizedName"], ":previousLabel": group["groupName"]})
    if "sports" in body:
        eligibility = json.loads(json.dumps(sport_eligibility(group), default=int))
        now = int(time.time() * 1000)
        for sport in GROUP_SPORTS:
            if sport in sports and sport not in group_sports(group):
                eligibility.setdefault(sport, []).append({"enabledAt": now})
            elif sport not in sports and sport in group_sports(group):
                eligibility[sport][-1]["disabledAt"] = now
        updates.extend(["sports = :sports", "sportEligibility = :eligibility"])
        values.update({":sports": sports, ":eligibility": eligibility})
    guard = commissioner_condition(group, user_id)
    if "groupName" in body:
        guard["ConditionExpression"] += " AND normalizedName = :previousName AND groupName = :previousLabel"
    if "scoringOption" in body:
        mode = body["scoringOption"]
        if mode not in ("classic", "vegas"):
            raise ValueError("Choose Classic or Upset Edge scoring")
        if SPORT.get() not in sports:
            raise ValueError("Enable this sport before changing its scoring system")
        if group_scoring_lock()["locked"]:
            raise PermissionError("Scoring is locked for this sport at the prediction deadline")
        modes = dict(group.get("scoringOptions", {}))
        modes[SPORT.get()] = mode
        updates.append("scoringOptions = :scoringOptions")
        values[":scoringOptions"] = modes
        if "scoringOptions" in group:
            guard["ConditionExpression"] += " AND scoringOptions = :previousScoring"
            values[":previousScoring"] = group["scoringOptions"]
        else:
            guard["ConditionExpression"] += " AND attribute_not_exists(scoringOptions)"
    if "password" in body:
        salt, digest = hash_group_password(validate_group_password(body["password"]))
        updates.extend(["passwordSalt = :salt", "passwordHash = :hash", "passwordIterations = :iterations", "shareablePassword = :password"])
        values.update({":salt": salt, ":hash": digest, ":iterations": GROUP_PASSWORD_ITERATIONS,
                       ":password": body["password"]})
    # Preserve concurrent sports/eligibility changes and the current role.
    if "sports" in group:
        guard["ConditionExpression"] += " AND sports = :previousSports"
        guard.setdefault("ExpressionAttributeValues", {})[":previousSports"] = group["sports"]
    else:
        guard["ConditionExpression"] += " AND attribute_not_exists(sports)"
    if "scoringOption" in body and group_scoring_lock()["locked"]:
        raise PermissionError("Scoring is locked for this sport at the prediction deadline")
    try:
        if renamed:
            # Reserve the new name, release the old name, and update the group
            # together. A duplicate name or concurrent edit leaves all three intact.
            table.meta.client.transact_write_items(TransactItems=[
                {"Update": {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                            "UpdateExpression": "SET " + ", ".join(updates),
                            "ConditionExpression": guard["ConditionExpression"],
                            "ExpressionAttributeValues": {**guard.get("ExpressionAttributeValues", {}), **values}}},
                {"Put": {"TableName": table.name,
                         "Item": {"groupKey": group_name_item_key(normalized), "recordType": "groupName",
                                  "normalizedName": normalized, "groupId": group_id},
                         "ConditionExpression": "attribute_not_exists(groupKey)"}},
                {"Delete": {"TableName": table.name,
                            "Key": {"groupKey": group_name_item_key(group["normalizedName"])},
                            "ConditionExpression": "groupId = :groupId",
                            "ExpressionAttributeValues": {":groupId": group_id}}},
            ])
            return public_group(get_group(group_id), user_id, commissioner_id)
        updated = table.update_item(
            Key={"groupKey": group_item_key(group_id)},
            UpdateExpression="SET " + ", ".join(updates),
            ConditionExpression=guard["ConditionExpression"],
            ExpressionAttributeValues={**guard.get("ExpressionAttributeValues", {}), **values},
            ReturnValues="ALL_NEW",
        )["Attributes"]
    except Exception as error:
        if renamed and group_transaction_conflict(error):
            raise ValueError("That group name is already taken or group settings changed. Refresh and try again") from error
        if storage.is_conditional_failure(error):
            raise PermissionError("Group settings or commissioner changed. Refresh and try again") from error
        raise
    return public_group(updated, user_id, commissioner_id)


def join_group(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    _group_name, normalized_name = normalize_group_name(body.get("groupName"))
    password = validate_group_password(body.get("password"))
    table = storage.groups_table()
    reservation = table.get_item(
        Key={"groupKey": group_name_item_key(normalized_name)}
    ).get("Item")
    group = get_group(reservation.get("groupId")) if reservation else None
    if not group:
        raise ValueError("Group name or password is incorrect")

    _salt, digest = hash_group_password(
        password,
        group["passwordSalt"],
        int(group.get("passwordIterations", GROUP_PASSWORD_ITERATIONS)),
    )
    if not hmac.compare_digest(digest, group["passwordHash"]):
        raise ValueError("Group name or password is incorrect")

    add_group_membership(group["groupId"], user_id, {"passwordHash": group["passwordHash"]})
    return public_group(group, user_id)


def add_group_membership(group_id: str, user_id: str, credentials: dict | None = None) -> None:
    if is_group_member(group_id, user_id):
        return

    try:
        table = storage.groups_table()
        item = {
                "groupKey": membership_item_key(group_id, user_id),
                "recordType": "membership",
                "groupId": group_id,
                "userId": user_id,
                "joinedAt": int(time.time() * 1000),
            }
        values = {f":{key}": value for key, value in (credentials or {}).items()}
        condition = "attribute_exists(groupKey)" + "".join(f" AND {key} = :{key}" for key in (credentials or {}))
        check = {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                 "ConditionExpression": condition}
        if values:
            check["ExpressionAttributeValues"] = values
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": check},
            {"Put": {"TableName": table.name, "Item": item,
                     "ConditionExpression": "attribute_not_exists(groupKey)"}},
        ])
    except Exception as error:
        # A second join can win the race after the membership read. Keep its
        # original joinedAt and treat this request as an already successful join.
        if not group_transaction_conflict(error):
            raise
        current = storage.groups_table().get_item(Key={"groupKey": membership_item_key(group_id, user_id)},
                                          ConsistentRead=True).get("Item", {})
        if current.get("recordType") != "membership":
            raise PermissionError("You cannot join this group. Ask the commissioner for help") from error


def group_transaction_conflict(error) -> bool:
    if storage.is_conditional_failure(error):
        return True
    response = getattr(error, "response", {})
    return (response.get("Error", {}).get("Code") == "TransactionCanceledException"
            and any(reason.get("Code") == "ConditionalCheckFailed"
                    for reason in response.get("CancellationReasons", [])))


def require_commissioner(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    commissioner = group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group_id))
    if commissioner != user_id or not is_group_member(group_id, user_id):
        raise PermissionError("Only the group commissioner can manage this group")
    return group


def remove_group_member(group_id: str, user_id: str, member_id: str) -> dict:
    group = require_commissioner(group_id, user_id)
    if member_id == user_id:
        raise ValueError("Transfer commissioner before leaving this group")
    if not is_group_member(group_id, member_id):
        raise ValueError("That user is not a current group member")
    table = storage.groups_table()
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": group_item_key(group_id)},
                                **commissioner_condition(group, user_id)}},
            {"Put": {"TableName": table.name,
                     "Item": {"groupKey": membership_item_key(group_id, member_id),
                              "recordType": "removedMembership", "groupId": group_id,
                              "userId": member_id, "removedAt": int(time.time() * 1000)},
                     "ConditionExpression": "recordType = :membership",
                     "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("Group membership or commissioner changed. Refresh and try again") from error
        raise
    return {"removed": True}


def change_group_invite(group_id: str, user_id: str) -> dict:
    group = require_commissioner(group_id, user_id)
    code = new_group_invite_code()
    guard = commissioner_condition(group, user_id)
    try:
        storage.groups_table().update_item(
            Key={"groupKey": group_item_key(group_id)},
            UpdateExpression="SET inviteCode = :inviteCode, inviteRevoked = :revoked",
            ConditionExpression=guard["ConditionExpression"],
            ExpressionAttributeValues={**guard.get("ExpressionAttributeValues", {}),
                                       ":inviteCode": code, ":revoked": False},
        )
    except Exception as error:
        if storage.is_conditional_failure(error):
            raise PermissionError("The group commissioner changed. Refresh and try again") from error
        raise
    return {"groupId": group_id, "groupName": group["groupName"],
            "inviteCode": code}


def get_group_invite(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group or not is_group_member(group_id, user_id):
        raise PermissionError("Group membership required")

    invite_code = group.get("inviteCode")
    if group.get("inviteRevoked"):
        return {"groupId": group_id, "groupName": group["groupName"], "inviteCode": None,
                "revoked": True, "groupPassword": group.get("shareablePassword")}
    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        invite_code = new_group_invite_code()
        try:
            updated = storage.groups_table().update_item(
                Key={"groupKey": group_item_key(group_id)},
                UpdateExpression="SET inviteCode = :inviteCode",
                ConditionExpression="attribute_exists(groupKey) AND attribute_not_exists(inviteCode) AND attribute_not_exists(inviteRevoked)",
                ExpressionAttributeValues={":inviteCode": invite_code},
                ReturnValues="ALL_NEW",
            )
            group = updated.get("Attributes", {**group, "inviteCode": invite_code})
        except Exception as error:
            if not storage.is_conditional_failure(error):
                raise
            group = get_group(group_id)
            invite_code = group.get("inviteCode") if group else None

    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        raise RuntimeError("Group invite link could not be created")
    return {
        "groupId": group_id,
        "groupName": group["groupName"],
        "inviteCode": invite_code,
        "groupPassword": group.get("shareablePassword"),
    }


def join_group_by_invite(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    group_id = body.get("groupId")
    invite_code = body.get("inviteCode")
    if not isinstance(group_id, str) or not GROUP_ID_PATTERN.fullmatch(group_id):
        raise ValueError("That group invite link is invalid")
    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        raise ValueError("That group invite link is invalid")

    group = get_group(group_id)
    stored_code = group.get("inviteCode") if group else None
    if not isinstance(stored_code, str) or not hmac.compare_digest(
        invite_code, stored_code
    ):
        raise ValueError("That group invite link is invalid")

    add_group_membership(group_id, user_id, {"inviteCode": invite_code})
    return public_group(group, user_id)


def require_group_member(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group or not is_group_member(group_id, user_id):
        raise PermissionError("Group membership required")
    return group


def current_memberships(group_id: str) -> list[dict]:
    return [item for item in group_memberships(group_id)
            if item.get("groupId") == group_id and isinstance(item.get("userId"), str)]


def get_group_leaderboard(group_id: str, user_id: str, *, summary=False) -> dict:
    group = require_group_member(group_id, user_id)
    if SPORT.get() not in group_sports(group):
        raise PermissionError("Group membership required")
    memberships = current_memberships(group_id)
    member_ids = {item["userId"] for item in memberships}
    roster = leaderboards.load_profiles(member_ids)
    board = leaderboards.build_leaderboard(member_ids, group_scoring_option(group),
                                            include_forecast=not summary, profiles_by_key=roster)
    if summary:
        rank = next((entry["rank"] for entry in board["entries"] if entry["memberId"] == user_id), None)
        return {"memberCount": len(member_ids), "rank": rank}

    members = describe_members(group, user_id, memberships, roster)
    board = {**board, "entries": [dict(entry) for entry in board["entries"]]}
    scored = {entry["memberId"]: entry for entry in board["entries"]}
    for member in members:
        entry = scored.get(member["userId"])
        member["hasPrediction"] = entry is not None
        if entry is None:
            entry = {"leaderboardName": member["displayName"], "hasPrediction": False,
                     "rank": None, "superBowl": "", "regularSeason": None,
                     "playoffs": None, "total": None}
            board["entries"].append(entry)
        entry["isCommissioner"] = member["isCommissioner"]
        entry.pop("memberId", None)
    return {
        **board,
        "groupId": group_id,
        "groupName": group["groupName"],
        "members": members,
        "scoringLock": group_scoring_lock(),
        "history": get_group_history(group_id),
    }


def get_group_history(group_id: str) -> dict:
    """Only called after the caller's group membership has been verified."""
    seasons = sorted((item for item in group_records(group_id, f"history#{group_id}#{SPORT.get()}#")
                      if item.get("recordType") == "groupSeason"
                      and item.get("groupId") == group_id
                      and item.get("sport") == SPORT.get()),
                     key=lambda item: item["season"], reverse=True)
    totals = {}
    public_seasons = []
    for season in seasons:
        champions = []
        for entry in season["entries"]:
            # Stable identity keeps name changes from splitting career records.
            member = totals.setdefault(entry["memberId"], {
                "leaderboardName": entry["leaderboardName"],
                "seasons": 0, "titles": 0, "total": 0,
            })
            member["seasons"] += 1
            member["total"] += entry["total"]
            if entry["champion"]:
                member["titles"] += 1
                champions.append(entry["leaderboardName"])
        public_seasons.append({"season": season["season"], "champions": champions,
                               "scoringOption": season["scoringOption"]})
    standings = sorted(totals.values(), key=lambda row: (
        -row["titles"], -row["total"], row["leaderboardName"].casefold()))
    previous = None
    for index, row in enumerate(standings, 1):
        score = (row["titles"], row["total"])
        row["rank"] = index if score != previous else standings[index - 2]["rank"]
        previous = score
    return {"seasons": public_seasons, "standings": standings}


def archive_completed_group_seasons() -> dict:
    """Scheduled, idempotent snapshots; never infer history from live standings."""
    table = storage.groups_table()
    groups = storage.query_all(table, IndexName="record-types",
                       KeyConditionExpression="recordType = :type",
                       ExpressionAttributeValues={":type": "group"})
    saved = 0
    for sport in ("nfl", "nba"):
        token = SPORT.set(sport)
        try:
            results = scoring.load_season_results()
            if not results.get("roundWinners", {}).get("superBowlChampion"):
                continue
            # Exclude groups/members created after the final result was recorded.
            if not results.get("updatedAt"):
                continue
            cutoff = int(datetime.fromisoformat(results["updatedAt"].replace("Z", "+00:00")).timestamp() * 1000)
            # NBA ingestion continues updating updatedAt after the Finals. Pin
            # the first final cutoff so later groups cannot inherit that season.
            cutoff_key = f"historyFinal#{sport}#{results['season']}"
            try:
                table.put_item(Item={"groupKey": cutoff_key, "recordType": "historyFinal",
                                     "cutoff": cutoff}, ConditionExpression="attribute_not_exists(groupKey)")
            except Exception as error:
                if not storage.is_conditional_failure(error):
                    raise
            cutoff = table.get_item(Key={"groupKey": cutoff_key}, ConsistentRead=True)["Item"]["cutoff"]
            for candidate in groups:
                group = get_group(candidate["groupId"])
                if not group or not sport_eligible_at(group, sport, cutoff):
                    continue
                key = f"history#{group['groupId']}#{sport}#{results['season']}"
                if table.get_item(Key={"groupKey": key}, ConsistentRead=True).get("Item") or group.get("createdAt", cutoff + 1) > cutoff:
                    continue
                members = {item["userId"] for item in group_memberships(group["groupId"])
                           if item.get("joinedAt", cutoff + 1) <= cutoff}
                mode = group_scoring_option(group, sport)
                entries = [entry for entry in leaderboards.build_leaderboard(members, mode, include_forecast=False, results=results)["entries"]
                           if entry["memberId"] in members]
                if not entries:
                    continue
                best = max(leaderboards.scoring_result(entry) for entry in entries)
                snapshot = {
                    "groupKey": key, "recordType": "groupSeason", "groupId": group["groupId"],
                    "sport": sport, "season": results["season"], "scoringOption": mode,
                    "entries": [{"memberId": entry["memberId"], "leaderboardName": entry["leaderboardName"],
                                 "total": entry["total"], "champion": best[0] > 0 and
                                 leaderboards.scoring_result(entry) == best}
                                for entry in entries],
                }
                try:
                    table.put_item(Item=json.loads(json.dumps(snapshot), parse_float=Decimal),
                                   ConditionExpression="attribute_not_exists(groupKey)")
                    saved += 1
                except Exception as error:
                    if not storage.is_conditional_failure(error):
                        raise
        finally:
            SPORT.reset(token)
    return {"archived": saved}


def list_group_members(group_id: str, user_id: str) -> dict:
    group = require_group_member(group_id, user_id)
    memberships = current_memberships(group_id)
    roster = leaderboards.load_profiles({item["userId"] for item in memberships})
    return {"groupId": group_id, "members": describe_members(group, user_id, memberships, roster)}


def describe_members(group: dict, user_id: str, memberships: list[dict], roster: dict) -> list[dict]:
    commissioner_id = group_commissioner_id(group, memberships)
    members = []
    unnamed_number = 0
    for membership in sorted(memberships, key=lambda item: (item.get("joinedAt", 0), item["userId"])):
        member_id = membership["userId"]
        profile = roster.get(member_id)
        if profile and profile.get("leaderboardName"):
            display_name = profile["leaderboardName"]
        else:
            unnamed_number += 1
            display_name = f"Member {unnamed_number}"
        members.append(
            {
                "userId": member_id,
                "displayName": display_name,
                "isCurrentUser": member_id == user_id,
                "isCommissioner": member_id == commissioner_id,
            }
        )
    return members


def transfer_group_commissioner(group_id: str, user_id: str, event: dict) -> dict:
    group = require_commissioner(group_id, user_id)
    body = parse_body(event)
    if not isinstance(body, dict) or set(body) != {"newCommissionerId"}:
        raise ValueError("Choose a new commissioner")
    replacement = body["newCommissionerId"]
    if not isinstance(replacement, str) or not replacement or replacement == user_id:
        raise ValueError("The new commissioner must be another current group member")
    if not is_group_member(group_id, replacement):
        raise ValueError("The new commissioner must be another current group member")
    table = storage.groups_table()
    guard = commissioner_condition(group, user_id)
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                        "UpdateExpression": "SET commissionerId = :newCommissioner",
                        "ConditionExpression": guard["ConditionExpression"],
                        "ExpressionAttributeValues": {**guard.get("ExpressionAttributeValues", {}),
                                                      ":newCommissioner": replacement}}},
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": membership_item_key(group_id, replacement)},
                                "ConditionExpression": "recordType = :membership",
                                "ExpressionAttributeValues": {":membership": "membership"}}},
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": membership_item_key(group_id, user_id)},
                                "ConditionExpression": "recordType = :membership",
                                "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("The commissioner or membership changed. Refresh and try again") from error
        raise
    return {"commissionerTransferred": True}


def leave_group(group_id: str, user_id: str, event: dict) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = storage.groups_table()
    items = group_memberships(group_id)
    memberships = [
        item
        for item in items
        if item.get("recordType") == "membership"
        and item.get("groupId") == group_id
    ]
    if not any(item.get("userId") == user_id for item in memberships):
        raise PermissionError("Group membership required")

    commissioner_id = group_commissioner_id(group, memberships)
    if commissioner_id == user_id:
        raise PermissionError("Transfer commissioner to another member before leaving this group")
    if parse_body(event):
        raise ValueError("Transfer commissioner separately before leaving")
    # A concurrent transfer must not allow the new commissioner to leave.
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": group_item_key(group_id)},
                                **commissioner_condition(group, commissioner_id)}},
            {"Delete": {"TableName": table.name,
                        "Key": {"groupKey": membership_item_key(group_id, user_id)},
                        "ConditionExpression": "recordType = :membership",
                        "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("The commissioner or membership changed. Refresh and try again") from error
        raise
    return {"left": True, "commissionerTransferred": False}


def delete_group(group_id: str, user_id: str) -> None:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = storage.groups_table()
    items = group_records(group_id)
    commissioner_id = group_commissioner_id(group, items)
    if commissioner_id != user_id:
        raise PermissionError("Only the group commissioner can delete this group")

    # Check ownership before deleting any related data. A commissioner transfer
    # between the read and this write must leave the group's records intact.
    try:
        guard = commissioner_condition(group, user_id)
        guard["ConditionExpression"] += " AND normalizedName = :previousName"
        guard.setdefault("ExpressionAttributeValues", {})[":previousName"] = group["normalizedName"]
        table.delete_item(Key={"groupKey": group_item_key(group_id)},
                          **guard)
    except Exception as error:
        if storage.is_conditional_failure(error):
            raise PermissionError("The group name or commissioner changed. Refresh and try again") from error
        raise

    for item in items:
        if item.get("recordType") in ("membership", "removedMembership", "groupSeason") and item.get("groupId") == group_id:
            table.delete_item(Key={"groupKey": item["groupKey"]})

    try:
        table.delete_item(
            Key={"groupKey": group_name_item_key(group["normalizedName"])},
            ConditionExpression="groupId = :groupId",
            ExpressionAttributeValues={":groupId": group_id},
        )
    except Exception as error:
        if not storage.is_conditional_failure(error):
            raise


def delete_group_memberships(user_id: str) -> None:
    table = storage.groups_table()
    items = user_memberships(user_id)
    groups = storage.batch_get(table, "groupKey", [group_item_key(item["groupId"]) for item in items])
    owned_groups = [
        item.get("groupName", "a group")
        for item in groups
        if item.get("recordType") == "group"
        and (group_commissioner_id(item) or group_commissioner_id(item, group_memberships(item["groupId"]))) == user_id
    ]
    if owned_groups:
        raise ValueError(
            "Before deleting your account, leave each group you manage and appoint a new commissioner: "
            + ", ".join(sorted(owned_groups, key=str.casefold))
        )
    for item in items:
        if item.get("recordType") == "membership" and item.get("userId") == user_id:
            table.delete_item(Key={"groupKey": item["groupKey"]})
