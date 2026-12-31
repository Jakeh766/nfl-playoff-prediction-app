"""Lambda entry point, API routing and request authentication."""

from __future__ import annotations

import json
import os
import re
from urllib.parse import unquote

import groups
import leaderboards
import league
import predictions
import profiles
import scoring
import win_totals
from api_utils import parse_body, response
from league import SPORT

ANALYTICS_EVENTS = {
    "account_created",
    "account_deleted",
    "bracket_created",
    "bracket_completed",
    "group_created",
    "group_invite_joined",
    "group_joined",
    "prediction_saved",
    "sign_in",
    "share_card_opened",
    "share_image_generated",
    "share_native_used",
    "share_image_downloaded",
    "share_link_copied",
}
ANALYTICS_PAGES = {"/", "/nba", "/leaderboard", "/picks", "/scoring", "/privacy", "/groups"}


def record_analytics_event(event: dict) -> None:
    if len(event.get("body") or "") > 2048:
        raise ValueError("Analytics payload is too large")

    payload = parse_body(event)
    event_name = payload.get("event")
    if event_name == "active_time":
        from engagement import record
        record(event, payload)
        return
    page = payload.get("page")
    bracket_type = payload.get("bracketType")
    if not isinstance(event_name, str) or event_name not in ANALYTICS_EVENTS:
        raise ValueError("Unknown analytics event")
    if not isinstance(page, str) or page not in ANALYTICS_PAGES:
        raise ValueError("Unknown analytics page")
    bracket_event = event_name in {"bracket_created", "bracket_completed", "prediction_saved"}
    if bracket_event and (not isinstance(bracket_type, str) or bracket_type not in {"nfl", "nba"}):
        raise ValueError("Unknown bracket type")
    headers = {key.lower(): value for key, value in (event.get("headers") or {}).items()}
    if headers.get("sec-gpc") == "1" or headers.get("dnt") == "1":
        return
    # Only fixed coarse fields reach logs. Never retain browser/account identifiers.
    print(json.dumps({"type": "site_analytics", "environment": os.environ.get("ENVIRONMENT"),
                      "event": event_name, "page": page,
                      **({"bracketType": bracket_type} if bracket_event else {})}, separators=(",", ":")))


def authenticated_user_id(event: dict) -> str | None:
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("jwt", {})
        .get("claims", {})
    )
    user_id = claims.get("sub")
    return user_id if isinstance(user_id, str) and user_id else None


def handler(event, context):
    if (event.get("rawPath") or "").startswith("/api/admin/analytics"):
        from admin_analytics import handler as admin_handler
        return admin_handler(event, context)
    if event.get("source") == "aws.events" and event.get("detail-type") == "Scheduled Event":
        archive = groups.archive_completed_group_seasons()
        if os.environ.get("CACHE_TABLE") and os.environ.get("RESULTS_TABLE"):
            import forecast_tracking
            forecast_tracking.settle_finished_seasons(context)
        return archive
    sport = (event.get("queryStringParameters") or {}).get("sport", "nfl")
    if sport not in ("nfl", "nba"):
        return response(400, {"message": "Unknown sport"})
    token = SPORT.set(sport)
    try:
        return handle_request(event, context)
    finally:
        SPORT.reset(token)


GROUP_ROUTE = re.compile(
    r"/api/groups(?:/(?P<action>join|join-invite)"
    rf"|/(?P<group_id>{groups.GROUP_ID_PATTERN.pattern})"
    r"(?:/(?P<resource>leaderboard|invite|membership|commissioner|members(?:/(?P<member_id>[^/]{1,128}))?))?)?"
)


def handle_group_request(method, route, user_id, event):
    group_id = route["group_id"]
    resource = route["resource"] or route["action"]
    try:
        if not group_id:
            if resource is None and method == "GET":
                return response(200, groups.list_groups(user_id))
            if method == "POST":
                if resource == "join":
                    return response(200, groups.join_group(user_id, event))
                if resource == "join-invite":
                    return response(200, groups.join_group_by_invite(user_id, event))
                return response(201, groups.create_group(user_id, event))
        elif route["member_id"] and method == "DELETE":
            return response(200, groups.remove_group_member(group_id, user_id, unquote(route["member_id"])))
        elif resource is None and method == "PATCH":
            return response(200, groups.update_group_settings(group_id, user_id, event))
        elif resource is None and method == "DELETE":
            groups.delete_group(group_id, user_id)
            return response(200, {"deleted": True})
        elif resource == "members" and method == "GET":
            return response(200, groups.list_group_members(group_id, user_id))
        elif resource == "commissioner" and method == "POST":
            return response(200, groups.transfer_group_commissioner(group_id, user_id, event))
        elif resource == "membership" and method == "DELETE":
            return response(200, groups.leave_group(group_id, user_id, event))
        elif resource == "invite" and method in ("GET", "POST"):
            invite = groups.get_group_invite if method == "GET" else groups.change_group_invite
            return response(200, invite(group_id, user_id))
        elif resource == "leaderboard" and method == "GET":
            summary = (event.get("queryStringParameters") or {}).get("view") == "summary"
            return response(200, groups.get_group_leaderboard(group_id, user_id, summary=summary))
    except PermissionError as error:
        return response(403, {"message": str(error)})
    except ValueError as error:
        if method == "GET" and resource != "invite":
            raise
        missing = resource == "invite" or (group_id and not resource and (
            method == "DELETE" or str(error) == "Group not found"))
        return response(404 if missing else 400, {"message": str(error)})
    return response(404, {"message": "Not found"})


def handle_request(event, context):
    del context
    method = event.get("requestContext", {}).get("http", {}).get("method")
    path = event.get("rawPath")

    if method == "POST" and path == "/api/analytics":
        if os.environ.get("ENVIRONMENT") not in {"dev", "prod"}:
            return response(404, {"message": "Not found"})
        try:
            record_analytics_event(event)
            return response(202, {"accepted": True})
        except ValueError as error:
            return response(400, {"message": str(error)})
        except Exception:
            return response(503, {"message": "Analytics is temporarily unavailable"})

    if method == "GET" and path == "/api/win-totals":
        return response(200, win_totals.get_win_totals())

    if method == "GET" and path == "/api/prediction-window":
        return response(200, league.prediction_window())

    if method == "GET" and path == "/api/leaderboard":
        return response(200, leaderboards.get_leaderboard())

    public_bracket_match = re.fullmatch(
        r"/api/leaderboard/(.+)/bracket", path or ""
    )
    if public_bracket_match:
        if method != "GET":
            return response(404, {"message": "Not found"})
        bracket = leaderboards.get_public_bracket(unquote(public_bracket_match.group(1)))
        if not bracket:
            return response(404, {"message": "Bracket not found"})
        return response(200, bracket)

    group_match = GROUP_ROUTE.fullmatch(path or "")
    if not group_match and path not in ("/api/prediction", "/api/profile"):
        return response(404, {"message": "Not found"})

    user_id = authenticated_user_id(event)
    if not user_id:
        return response(401, {"message": "Authentication required"})

    if group_match:
        return handle_group_request(method, group_match, user_id, event)

    if path == "/api/profile":
        if method == "GET":
            profile = profiles.get_profile(user_id)
            if not profile:
                return response(404, {"message": "Leaderboard name not found"})
            return response(200, profiles.public_profile(profile))

        if method == "PUT":
            try:
                return response(200, profiles.public_profile(profiles.put_profile(user_id, event)))
            except ValueError as error:
                return response(400, {"message": str(error)})

        if method == "DELETE":
            try:
                groups.delete_group_memberships(user_id)
                predictions.delete_user_predictions(user_id)
                profiles.delete_profile(user_id)
                return response(200, {"deleted": True})
            except ValueError as error:
                return response(409, {"message": str(error)})

        return response(404, {"message": "Not found"})

    if method == "GET":
        prediction = predictions.get_prediction(user_id)
        if not prediction:
            return response(404, {"message": "Prediction not found"})
        return response(200, {**prediction, "score": scoring.score_prediction(prediction)})

    if method == "PUT":
        try:
            window = league.prediction_window()
            if window["locked"]:
                return response(
                    423,
                    {
                        **window,
                        "message": (
                            "Brackets locked at the start of the regular season "
                            "and can no longer be created or changed."
                        ),
                    },
                )
            if not profiles.get_profile(user_id):
                raise ValueError("Choose a leaderboard name before saving a prediction")
            prediction = predictions.put_prediction(user_id, event)
            return response(200, {**prediction, "score": scoring.score_prediction(prediction)})
        except ValueError as error:
            return response(400, {"message": str(error)})

    if method == "DELETE":
        predictions.delete_prediction(user_id)
        return response(200, {"deleted": True})

    return response(404, {"message": "Not found"})
