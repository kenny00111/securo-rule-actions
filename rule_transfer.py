"""Rule-driven Securo transfers and group expenses (v0.6.0).

Uses native Securo rules' Append notes markers to route a transaction to
either a linked transfer or a group expense, via existing Securo API routes.
Dry-run by default; no third-party dependencies.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib import error, parse, request

# Account-name markers allow spaces/Unicode; configured legacy tags still take priority.
MARKER_RE = re.compile(r"\[\[securo-transfer:([^\[\]\r\n]{1,120})\]\]")
GROUP_MARKER_RE = re.compile(r"\[\[securo-group:([^\[\]\r\n]{1,120})\]\]")
TAG_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
PAGE_SIZE = 500
MAX_FILE_BYTES = 64 * 1024
TEXT_FIELDS = frozenset({
    "description", "original_description", "payee", "payee_raw",
    "provider_category", "notes", "category_id", "payee_id", "currency",
})
IDENTIFYING_FIELDS = frozenset({
    "description", "original_description", "payee", "payee_raw",
    "provider_category", "notes", "category_id", "payee_id",
})
OPS = frozenset({"contains", "not_contains", "equals", "not_equals", "starts_with", "ends_with"})


class ConfigError(ValueError):
    pass


class ApiError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"Securo API {status}: {detail[:180]}")
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Condition:
    field: str
    operator: str
    value: str


@dataclass(frozen=True)
class Route:
    tag: str
    destination_account_id: str
    source_account_ids: tuple[str, ...]
    direction: str
    mode: str
    match_all: tuple[Condition, ...]
    match_any: tuple[Condition, ...]
    min_amount: Decimal | None
    max_amount: Decimal | None
    from_date: str
    to_date: str
    max_per_run: int | None
    enabled: bool
    action: str = "transfer"
    group_id: str | None = None
    share_type: str = "equal"
    member_splits: tuple[dict[str, str], ...] = ()


def _uuid(value: Any, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ConfigError(f"{label} must be a UUID") from exc


def _boolean(value: Any, *, name: str, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if str(value).strip().lower() in ("true", "yes", "1"):
        return True
    if str(value).strip().lower() in ("false", "no", "0"):
        return False
    raise ConfigError(f"{name} must be true or false")


def _integer(value: Any, *, name: str, default: int | None, low: int, high: int) -> int | None:
    if value is None or str(value).strip() == "":
        return default
    try:
        s = str(value).strip()
        if not re.fullmatch(r"\d+", s):
            raise ValueError()
        out = int(s)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not low <= out <= high:
        raise ConfigError(f"{name} must be {low}–{high}")
    return out


def _date(value: Any, label: str) -> str:
    s = str(value or "").strip()
    if s:
        try:
            if dt.date.fromisoformat(s).isoformat() != s:
                raise ValueError()
        except ValueError as exc:
            raise ConfigError(f"{label} must be YYYY-MM-DD") from exc
    return s


def _money(value: Any, label: str) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        val = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{label} must be a positive number") from exc
    if not val.is_finite() or val <= 0 or val.as_tuple().exponent < -2:
        raise ConfigError(f"{label} must be positive with at most two decimal places")
    return val


def _conditions(value: Any, label: str) -> tuple[Condition, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 20:
        raise ConfigError(f"{label} must be an array of at most 20 conditions")
    parsed = []
    for i, cond in enumerate(value):
        if not isinstance(cond, dict) or set(cond) != {"field", "operator", "value"}:
            raise ConfigError(f"{label}[{i}] needs field, operator and value")
        field, op, val = cond["field"], cond["operator"], cond["value"]
        if field not in TEXT_FIELDS or op not in OPS or not isinstance(val, str) or not val.strip() or len(val) > 256:
            raise ConfigError(f"{label}[{i}]: unsupported field/operator or invalid text")
        if field in {"category_id", "payee_id"} and op not in {"equals", "not_equals"}:
            raise ConfigError(f"{label}[{i}]: ID fields support equals/not_equals only")
        if field in {"category_id", "payee_id"}:
            val = _uuid(val, f"{label}[{i}].value")
        parsed.append(Condition(field, op, val))
    return tuple(parsed)


def _source_ids(item: dict, tag: str) -> tuple[str, ...]:
    old = item.get("source_account_id")
    many = item.get("source_account_ids")
    if old and many:
        raise ConfigError(f"route '{tag}': use source_account_id or source_account_ids, not both")
    if old:
        many = [old]
    if many is None:
        return ()
    if not isinstance(many, list) or len(many) > 50 or not many:
        raise ConfigError(f"route '{tag}': source_account_ids needs 1–50 UUIDs")
    ids = tuple(_uuid(v, f"route '{tag}' source_account_ids") for v in many)
    if len(set(ids)) != len(ids):
        raise ConfigError(f"route '{tag}': duplicate source account")
    return ids


def _parse_member_splits(value: Any, tag: str, share_type: str) -> tuple[dict[str, str], ...]:
    """Membership IDs must be obtained from the Group UI/API by the user.

    The scoped plugin token cannot query /api/groups to discover members.
    Omitted/empty members mean all members, only for equal splits.
    """
    if value is None:
        value = []
    if not isinstance(value, list) or len(value) > 50:
        raise ConfigError(f"route '{tag}': member_splits must be an array of at most 50 members")
    if share_type == "percent" and not value:
        raise ConfigError(f"route '{tag}': percent splits need member_splits")
    used: set[str] = set()
    result: list[dict[str, str]] = []
    total = Decimal("0")
    for i, member in enumerate(value):
        if not isinstance(member, dict):
            raise ConfigError(f"route '{tag}' member_splits[{i}] must be an object")
        expected = {"group_member_id", "share_pct"} if share_type == "percent" else {"group_member_id"}
        if set(member) != expected:
            raise ConfigError(f"route '{tag}' member_splits[{i}] needs fields {sorted(expected)}")
        mid = _uuid(member.get("group_member_id"), f"route '{tag}' group_member_id")
        if mid in used:
            raise ConfigError(f"route '{tag}': duplicate group member")
        used.add(mid)
        entry = {"group_member_id": mid}
        if share_type == "percent":
            pct = _money(member.get("share_pct"), f"route '{tag}' share_pct")
            if pct is None or pct > 100:
                raise ConfigError(f"route '{tag}': percentage must be > 0 and <= 100")
            entry["share_pct"] = str(pct)
            total += pct
        result.append(entry)
    if share_type == "percent" and total != Decimal("100"):
        raise ConfigError(f"route '{tag}': member percentages must sum to 100")
    return tuple(result)


def _load_routes(config: dict[str, Any]) -> Any:
    file = config.get("routes_file")
    text = config.get("routes_json")
    if file and str(text or "").strip():
        raise ConfigError("Use either routes_file or routes_json, not both")
    if file:
        if not isinstance(file, dict) or not isinstance(file.get("content"), str):
            raise ConfigError("routes_file must be a JSON file uploaded through Securo")
        if not str(file.get("name") or "").lower().endswith(".json"):
            raise ConfigError("routes_file must have a .json filename")
        try:
            body = base64.b64decode(file["content"], validate=True)
            if not 0 < len(body) <= MAX_FILE_BYTES:
                raise ConfigError("routes_file must be 1–65536 bytes")
            text = body.decode("utf-8-sig")
        except (ValueError, UnicodeError) as exc:
            raise ConfigError("routes_file must contain UTF-8 JSON") from exc
    if not text:
        raise ConfigError("Provide routes_file or routes_json")
    if len(str(text).encode("utf-8")) > MAX_FILE_BYTES:
        raise ConfigError("routes_json is too large")
    try:
        raw = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ConfigError("routes must contain a valid JSON array") from exc
    if isinstance(raw, dict) and set(raw) == {"routes"}:
        raw = raw["routes"]
    return raw


def parse_config(config: dict[str, Any]) -> dict[str, Any]:
    # Explicit opt-in avoids turning previously ignored markers into live transfers
    # when an existing installation updates from v0.3.
    names_enabled = _boolean(config.get("account_name_markers"),
                             name="account_name_markers", default=False)
    group_names_enabled = _boolean(config.get("group_name_markers"),
                                   name="group_name_markers", default=False)
    # Retain v0.5's fixed name/ID pair as a legacy override. New users
    # leave BOTH fields empty and the plugin resolves names via /api/groups.
    group_name = str(config.get("group_name") or "").strip()
    raw_group_id = str(config.get("group_id") or "").strip()
    named_group_id = None
    if group_names_enabled and (group_name or raw_group_id):
        if not group_name or not raw_group_id:
            raise ConfigError("legacy group_name and group_id must be provided together")
        if (len(group_name) > 120 or "[[" in group_name or "]]" in group_name
                or "\r" in group_name or "\n" in group_name):
            raise ConfigError("legacy group_name must be at most 120 characters")
        named_group_id = _uuid(raw_group_id, "group_id")
    has_routes = bool(config.get("routes_file")) or bool(str(config.get("routes_json") or "").strip())
    if not has_routes and not names_enabled and not group_names_enabled:
        raise ConfigError("Provide routes_file or routes_json, or enable account_name_markers or group_name_markers")
    raw = _load_routes(config) if has_routes else []
    if not isinstance(raw, list) or len(raw) > 40 or (not raw and not names_enabled and not group_names_enabled):
        raise ConfigError("routes must be a non-empty array of at most 40 routes unless account_name_markers or group_name_markers is true")
    routes: dict[str, Route] = {}
    route_keys = {
        "tag", "destination_account_id", "source_account_id", "source_account_ids",
        "direction", "mode", "match_all", "match_any", "min_amount",
        "max_amount", "from_date", "to_date", "max_per_run", "enabled",
        "action", "group_id", "share_type", "member_splits",
    }
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(f"route {i + 1} must be an object")
        extra = set(item) - route_keys
        if extra:
            raise ConfigError(f"route {i + 1}: unknown settings {sorted(extra)}")
        tag = item.get("tag")
        if not isinstance(tag, str) or not TAG_RE.fullmatch(tag) or tag in routes:
            raise ConfigError(f"route {i + 1}: tag is invalid or duplicated")
        action = item.get("action", "transfer")
        if action not in ("transfer", "group"):
            raise ConfigError(f"route '{tag}': action must be transfer or group")
        sources = _source_ids(item, tag)
        if action == "transfer":
            if any(k in item for k in ("group_id", "share_type", "member_splits")):
                raise ConfigError(f"route '{tag}': group fields are not valid for a transfer")
            dest = _uuid(item.get("destination_account_id"), f"route '{tag}' destination_account_id")
            route_group_id = None
            share_type = "equal"
            member_splits = ()
            if dest in sources:
                raise ConfigError(f"route '{tag}': source and destination must differ")
        else:
            if "destination_account_id" in item:
                raise ConfigError(f"route '{tag}': group actions do not use destination_account_id")
            dest = None
            route_group_id = _uuid(item.get("group_id"), f"route '{tag}' group_id")
            share_type = item.get("share_type", "equal")
            if share_type not in ("equal", "percent"):
                raise ConfigError(f"route '{tag}': share_type must be equal or percent")
            member_splits = _parse_member_splits(item.get("member_splits"), tag, share_type)
        direction = item.get("direction", "debit" if action == "group" else "both")
        if direction not in ("both", "debit", "credit"):
            raise ConfigError(f"route '{tag}': direction must be debit, credit or both")
        if action == "group" and direction != "debit":
            raise ConfigError(f"route '{tag}': group expense actions only support debit")
        mode = item.get("mode", "marker")
        if mode not in ("marker", "conditions", "both"):
            raise ConfigError(f"route '{tag}': mode must be marker, conditions or both")
        all_ = _conditions(item.get("match_all"), f"route '{tag}' match_all")
        any_ = _conditions(item.get("match_any"), f"route '{tag}' match_any")
        if mode == "conditions":
            # Unmarked rules must never match an entire account only by amount,
            # account or date; require explicit source account + identifying text.
            positive = lambda c: c.field in IDENTIFYING_FIELDS and c.operator in {"contains", "equals", "starts_with", "ends_with"}
            if not sources or not (any(map(positive, all_)) or (any_ and all(map(positive, any_)))):
                raise ConfigError(f"route '{tag}': conditions mode requires source_account_ids and a positive identifying condition")
        min_ = _money(item.get("min_amount"), f"route '{tag}' min_amount")
        max_ = _money(item.get("max_amount"), f"route '{tag}' max_amount")
        if min_ is not None and max_ is not None and min_ > max_:
            raise ConfigError(f"route '{tag}': min_amount exceeds max_amount")
        fdate = _date(item.get("from_date"), f"route '{tag}' from_date")
        tdate = _date(item.get("to_date"), f"route '{tag}' to_date")
        if fdate and tdate and fdate > tdate:
            raise ConfigError(f"route '{tag}': from_date exceeds to_date")
        routes[tag] = Route(
            tag, dest, sources, direction, mode, all_, any_, min_, max_, fdate,
            tdate, _integer(item.get("max_per_run"), name=f"route '{tag}' max_per_run",
                             default=None, low=1, high=250),
            _boolean(item.get("enabled"), name=f"route '{tag}' enabled", default=True),
            action, route_group_id, share_type, member_splits,
        )

    existing = str(config.get("existing_counterpart") or "skip")
    if existing not in ("ignore", "skip", "link"):
        raise ConfigError("existing_counterpart must be ignore, skip or link")
    on_error = str(config.get("on_error") or "stop")
    if on_error not in ("stop", "continue"):
        raise ConfigError("on_error must be stop or continue")
    return {
        "routes": routes,
        "account_name_markers": names_enabled,
        "group_name_markers": group_names_enabled,
        "group_name": group_name,
        "group_id": named_group_id,
        "dry_run": _boolean(config.get("dry_run"), name="dry_run", default=True),
        "max_per_run": _integer(config.get("max_per_run"), name="max_per_run", default=25, low=1, high=250),
        "max_scan_rows": _integer(config.get("max_scan_rows"), name="max_scan_rows", default=5000, low=500, high=50000),
        "from_date": _date(config.get("from_date"), "from_date"),
        "to_date": _date(config.get("to_date"), "to_date"),
        "allow_cross_currency": _boolean(config.get("allow_cross_currency"), name="allow_cross_currency", default=False),
        "existing_counterpart": existing,
        "counterpart_window_days": _integer(config.get("counterpart_window_days"), name="counterpart_window_days", default=2, low=0, high=30),
        "on_error": on_error,
    }


class _RejectRedirects(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SecuroApi:
    """API access is restricted to Securo's trusted internal URL and token."""

    def __init__(self, securo: dict[str, Any]):
        self.base = str(securo.get("api_url") or "").rstrip("/")
        self.workspace = _uuid(securo.get("workspace_id"), "Securo workspace_id")
        self.token = str(securo.get("token") or "")
        if not self.token or not self.base.endswith("/api") or not self.base.startswith(("http://", "https://")):
            raise ConfigError("Securo plugin API context is missing or invalid")
        self.opener = request.build_opener(_RejectRedirects())

    def _json(self, method: str, endpoint: str, *, params: dict | None = None,
              body: dict | None = None) -> Any:
        url = self.base + endpoint
        if params:
            url += "?" + parse.urlencode(params)
        content = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": "Bearer " + self.token,
            "X-Workspace-Id": self.workspace,
            "Accept": "application/json",
        }
        if content is not None:
            headers["Content-Type"] = "application/json"
        req = request.Request(url, data=content, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=15) as response:
                return json.load(response)
        except error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
                detail = payload.get("detail", "request refused")
            except (ValueError, UnicodeError, OSError):
                detail = "request refused"
            raise ApiError(exc.code, str(detail)) from None
        except error.URLError as exc:
            raise RuntimeError(f"Securo API connection failed: {type(exc.reason).__name__}") from None

    def accounts(self) -> list[dict]:
        data = self._json("GET", "/accounts")
        if not isinstance(data, list):
            raise RuntimeError("Invalid accounts response")
        return data

    def groups(self) -> list[dict]:
        """Get same-workspace Group names through Securo's group-directory:read API.

        The caller MUST check workspace_id on every candidate before writing:
        the list includes linked Groups belonging to other workspaces.
        """
        data = self._json("GET", "/groups/lookup")
        if not isinstance(data, list) or not all(isinstance(g, dict) for g in data):
            raise RuntimeError("Invalid groups response")
        if any("workspace_id" not in g for g in data):
            raise RuntimeError("Securo Group lookup is missing workspace_id; apply the group-directory:read upstream patch")
        return data

    def transactions(self, *, page: int, from_date: str, to_date: str = "") -> dict:
        params = {
            "page": page, "limit": PAGE_SIZE, "workspace_only": "true",
            "sort_by": "date", "sort_dir": "desc",
        }
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        data = self._json("GET", "/transactions", params=params)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise RuntimeError("Invalid paginated transactions response")
        return data

    def candidates(self, transaction_id: str) -> list[dict]:
        value = self._json("GET", f"/transactions/{parse.quote(transaction_id, safe='')}/transfer-candidates", params={"limit": 50})
        if not isinstance(value, list):
            raise RuntimeError("Invalid transfer-candidates response")
        return value

    def create_counterpart(self, source_id: str, to_account_id: str) -> dict:
        return self._json("POST", f"/transactions/{parse.quote(source_id, safe='')}/create-counterpart",
                          body={"to_account_id": to_account_id})

    def link_transfer(self, source_id: str, counterpart_id: str) -> dict:
        return self._json("POST", "/transactions/link-transfer",
                          body={"transaction_ids": [source_id, counterpart_id]})

    def add_to_group(self, source_id: str, group_id: str, share_type: str,
                     member_splits: tuple[dict[str, str], ...]) -> dict:
        return self._json("PATCH", "/transactions/bulk-add-to-group", body={
            "transaction_ids": [source_id],
            "group_id": group_id,
            "share_type": share_type,
            "member_splits": list(member_splits),
        })


def _normalize(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def _check_condition(row: dict, cond: Condition) -> bool:
    if cond.field == "payee":
        text = row.get("payee_name") or row.get("payee") or row.get("payee_raw") or ""
    else:
        text = row.get(cond.field)
    actual = _normalize(text)
    expected = _normalize(cond.value)
    op = cond.operator
    return {
        "contains": lambda: expected in actual,
        "not_contains": lambda: expected not in actual,
        "equals": lambda: actual == expected,
        "not_equals": lambda: actual != expected,
        "starts_with": lambda: actual.startswith(expected),
        "ends_with": lambda: actual.endswith(expected),
    }[op]()


def _conditions_match(row: dict, route: Route) -> bool:
    return (all(_check_condition(row, c) for c in route.match_all) and
            (not route.match_any or any(_check_condition(row, c) for c in route.match_any)))


def _route_matches(row: dict, route: Route, markers: set[str]) -> bool:
    if not route.enabled:
        return False
    if route.mode in ("marker", "both") and route.tag not in markers:
        return False
    if route.source_account_ids and str(row.get("account_id")) not in route.source_account_ids:
        return False
    if route.direction != "both" and row.get("type") != route.direction:
        return False
    if route.from_date and str(row.get("date", "")) < route.from_date:
        return False
    if route.to_date and str(row.get("date", "")) > route.to_date:
        return False
    try:
        amount = Decimal(str(row.get("amount", ""))).copy_abs()
    except InvalidOperation:
        return False
    if not amount.is_finite():
        return False
    if route.min_amount is not None and amount < route.min_amount:
        return False
    if route.max_amount is not None and amount > route.max_amount:
        return False
    if route.mode in ("conditions", "both") or route.match_all or route.match_any:
        if not _conditions_match(row, route):
            return False
    return True


def _targets(row: dict, routes: dict[str, Route], *,
             accounts: dict[str, dict] | None = None,
             groups: list[dict] | None = None,
             workspace_id: str = "",
             account_name_markers: bool = False,
             group_name_markers: bool = False,
             group_name: str = "",
             group_id: str | None = None) -> tuple[Route | None, str | None]:
    notes = str(row.get("notes") or "")
    tokens = {("transfer", name.strip()) for name in MARKER_RE.findall(notes)}
    tokens |= {("group", name.strip()) for name in GROUP_MARKER_RE.findall(notes)}
    if len(tokens) > 1:
        return None, "ambiguous_markers"
    if any(tag not in routes or routes[tag].action != action for action, tag in tokens):
        # A named marker is an opt-in alternative to routes JSON. Prefer any
        # explicitly configured route with the same tag, for compatibility.
        if len(tokens) != 1:
            return None, "unconfigured_marker"
        action, name = next(iter(tokens))
        if action == "group":
            if not group_name_markers:
                return None, "unconfigured_marker"
            if row.get("type") != "debit":
                return None, "named_group_non_debit"
            if not name:
                return None, "named_group_not_found"
            resolved_group_id = group_id
            if group_name:
                # v0.5 compatibility: an explicitly configured, single target
                # is still matched exactly and takes precedence over lookup.
                if _normalize(name) != _normalize(group_name):
                    return None, "named_group_not_configured"
            else:
                # Only allow destinations in the token's current workspace.
                # Linked, cross-workspace Groups are visible but not eligible
                # for Securo's bulk-add-to-group API.
                same_name = [
                    g for g in (groups or [])
                    if g.get("workspace_id") == workspace_id
                    and _normalize(g.get("name")) == _normalize(name)
                ]
                if not same_name:
                    return None, "named_group_not_found"
                if len(same_name) != 1:
                    return None, "named_group_ambiguous"
                if same_name[0].get("is_archived") is not False:
                    return None, "named_group_archived"
                resolved_group_id = _uuid(same_name[0].get("id"), "resolved group_id")
            if any(_route_matches(row, r, set()) for r in routes.values() if r.mode == "conditions"):
                return None, "multiple_routes"
            return Route(
                tag=f"group:{name}", destination_account_id=None,
                source_account_ids=(), direction="debit", mode="marker",
                match_all=(), match_any=(), min_amount=None, max_amount=None,
                from_date="", to_date="", max_per_run=None, enabled=True,
                action="group", group_id=resolved_group_id,
            ), None
        if action != "transfer" or not name or not account_name_markers:
            return None, "unconfigured_marker"
        # Debit only: a marker on an incoming deposit must not create a debit
        # without an explicitly configured, directional route.
        if row.get("type") != "debit":
            return None, "named_transfer_non_debit"
        target = _normalize(name)
        matches = [
            account for account in (accounts or {}).values()
            if target in {_normalize(account.get("name")), _normalize(account.get("display_name"))}
        ]
        if not matches:
            return None, "named_destination_not_found"
        if len(matches) > 1:
            return None, "named_destination_ambiguous"
        destination = matches[0]
        if str(row.get("account_id")) == str(destination.get("id")):
            return None, "same_account"
        if destination.get("is_closed"):
            return None, "named_destination_closed"
        if destination.get("connection_id") is not None:
            return None, "named_destination_not_manual"
        # Never silently override an independently matching configured rule.
        if any(_route_matches(row, r, set()) for r in routes.values() if r.mode == "conditions"):
            return None, "multiple_routes"
        resolved = Route(
            tag=f"account:{name}", destination_account_id=str(destination["id"]),
            source_account_ids=(), direction="debit", mode="marker",
            match_all=(), match_any=(), min_amount=None, max_amount=None,
            from_date="", to_date="", max_per_run=None, enabled=True,
        )
        return resolved, None
    # A transfer and group route with the same tag are invalid by config;
    # only markers of the route's action can satisfy it.
    matched = [route for route in routes.values()
               if _route_matches(row, route, {tag for action, tag in tokens if action == route.action})]
    if not matched:
        return None, "no_match"
    if len(matched) > 1:
        return None, "multiple_routes"
    return matched[0], None


def _eligible(row: dict) -> str | None:
    if row.get("transfer_pair_id") is not None or row.get("source") == "transfer":
        return "already_transferred"
    if row.get("source") == "opening_balance":
        return "opening_balance"
    if row.get("status") != "posted":
        return "not_posted"
    if row.get("type") not in ("debit", "credit"):
        return "invalid_direction"
    if row.get("is_ignored"):
        return "ignored"
    if row.get("is_shared") or row.get("splits"):
        return "shared_expense"
    if row.get("has_category_lines") or row.get("category_lines"):
        return "category_split"
    return None


def _source_list(api: SecuroApi, from_date: str, to_date: str, max_scan_rows: int):
    """Snapshot before writes: offset pagination cannot drift as counterparts arrive."""
    scanned = 0
    page = 1
    while scanned < max_scan_rows:
        payload = api.transactions(page=page, from_date=from_date, to_date=to_date)
        items = payload["items"]
        take = min(len(items), max_scan_rows - scanned)
        yield from items[:take]
        scanned += take
        if scanned >= max_scan_rows or page * PAGE_SIZE >= int(payload.get("total", 0)) or not items:
            break
        page += 1


def _existing_counterpart(api: SecuroApi, row: dict, route: Route, settings: dict) -> tuple[str | None, str]:
    """Conservative check: only exact matching amount/date/currency in destination.

    This is not a guarantee: Securo returns at most 50 ranked candidates; a
    manually entered deposit outside that list or date window may be missed.
    """
    possible = []
    for candidate in api.candidates(str(row["id"])):
        if str(candidate.get("account_id")) != route.destination_account_id:
            continue
        if candidate.get("transfer_pair_id") is not None:
            continue
        if candidate.get("status") != "posted":
            continue
        if candidate.get("currency") != row.get("currency"):
            continue
        try:
            diff = abs(Decimal(str(candidate.get("amount"))) - Decimal(str(row.get("amount"))))
            days = abs((dt.date.fromisoformat(str(candidate.get("date"))) -
                        dt.date.fromisoformat(str(row.get("date")))).days)
        except (InvalidOperation, ValueError, TypeError):
            continue
        if diff <= Decimal("0.01") and days <= settings["counterpart_window_days"]:
            possible.append(candidate)
    if len(possible) == 1:
        return str(possible[0]["id"]), "one_existing_counterpart"
    if len(possible) > 1:
        return None, "multiple_existing_counterparts"
    return None, ""


def _process(api: SecuroApi, settings: dict) -> dict:
    accounts = {str(a["id"]): a for a in api.accounts()}
    for route in settings["routes"].values():
        if not route.enabled:
            continue
        dest = accounts.get(route.destination_account_id)
        if route.action == "transfer":
            if dest is None or dest.get("is_closed"):
                raise ConfigError(f"route '{route.tag}': destination account is missing or closed")
            if dest.get("connection_id") is not None:
                raise ConfigError(f"route '{route.tag}': destination is bank-synced; use a manual account")
        for source_id in route.source_account_ids:
            source = accounts.get(source_id)
            if source is None or source.get("is_closed"):
                raise ConfigError(f"route '{route.tag}': source account is missing or closed")

    stats = {
        "dry_run": settings["dry_run"], "scanned": 0, "matched": 0,
        "created": 0, "linked_existing": 0, "would_create": 0, "would_link": 0,
        "shared": 0, "would_share": 0,
        "stopped_at_limit": False, "scan_truncated": False, "skipped": {}, "preview": [],
    }
    rows = list(_source_list(api, settings["from_date"], settings["to_date"], settings["max_scan_rows"]))
    stats["scanned"] = len(rows)
    stats["scan_truncated"] = len(rows) == settings["max_scan_rows"]
    # Only request Group metadata when a dynamic (non-JSON) Group marker
    # needs resolving. Explicit routes and v0.5's fixed name/ID need none.
    need_group_lookup = (
        settings["group_name_markers"] and not settings["group_name"]
        and any(
            any(
                tag.strip() not in settings["routes"]
                or settings["routes"][tag.strip()].action != "group"
                for tag in GROUP_MARKER_RE.findall(str(row.get("notes") or ""))
            )
            for row in rows
        )
    )
    groups = api.groups() if need_group_lookup else []
    eligible = []
    for row in rows:
        route, err = _targets(
            row, settings["routes"], accounts=accounts,
            groups=groups, workspace_id=api.workspace if need_group_lookup else "",
            account_name_markers=settings["account_name_markers"],
            group_name_markers=settings["group_name_markers"],
            group_name=settings["group_name"], group_id=settings["group_id"],
        )
        if err == "no_match":
            continue
        err = err or _eligible(row)
        if not err and route:
            source = accounts.get(str(row.get("account_id")))
            dest = accounts.get(route.destination_account_id)
            if source is None or source.get("is_closed"):
                err = "unknown_source_account"
            elif route.action == "transfer":
                if str(row.get("account_id")) == route.destination_account_id:
                    err = "same_account"
                elif not settings["allow_cross_currency"] and source.get("currency") != dest.get("currency"):
                    err = "currency_mismatch"
        if err:
            stats["skipped"][err] = stats["skipped"].get(err, 0) + 1
            continue
        eligible.append((row, route))
    stats["matched"] = len(eligible)
    count_per_route: dict[str, int] = {}
    actionable = 0
    for row, route in eligible:
        if actionable >= settings["max_per_run"]:
            stats["stopped_at_limit"] = True
            break
        if route.max_per_run is not None and count_per_route.get(route.tag, 0) >= route.max_per_run:
            stats["skipped"]["route_limit"] = stats["skipped"].get("route_limit", 0) + 1
            continue
        record = {
            "transaction_id": str(row["id"]), "route": route.tag,
            "amount": str(row.get("amount", "")), "type": row.get("type"),
            "date": str(row.get("date", "")),
        }
        if route.action == "group":
            record.update({"action": "share", "group_id": route.group_id, "share_type": route.share_type})
            if len(stats["preview"]) < 30:
                stats["preview"].append(record)
            try:
                if settings["dry_run"]:
                    stats["would_share"] += 1
                else:
                    result = api.add_to_group(str(row["id"]), route.group_id,
                                              route.share_type, route.member_splits)
                    if not isinstance(result, dict) or result.get("updated") != 1:
                        stats["skipped"]["group_not_added"] = stats["skipped"].get("group_not_added", 0) + 1
                        continue
                    stats["shared"] += 1
                count_per_route[route.tag] = count_per_route.get(route.tag, 0) + 1
                actionable += 1
            except ApiError:
                if settings["on_error"] == "stop":
                    raise
                stats["skipped"]["api_error"] = stats["skipped"].get("api_error", 0) + 1
            continue
        record["destination_account_id"] = route.destination_account_id
        try:
            counterpart_id, reason = (None, "")
            if settings["existing_counterpart"] != "ignore":
                counterpart_id, reason = _existing_counterpart(api, row, route, settings)
                if reason == "multiple_existing_counterparts" or (
                    counterpart_id is not None and settings["existing_counterpart"] == "skip"
                ):
                    stats["skipped"]["existing_counterpart"] = stats["skipped"].get("existing_counterpart", 0) + 1
                    record["action"] = "skip_existing"
                    if len(stats["preview"]) < 30:
                        stats["preview"].append(record)
                    continue
            action = "link" if counterpart_id is not None and settings["existing_counterpart"] == "link" else "create"
            record["action"] = action
            if len(stats["preview"]) < 30:
                stats["preview"].append(record)
            if settings["dry_run"]:
                stats["would_link" if action == "link" else "would_create"] += 1
            elif action == "link":
                api.link_transfer(str(row["id"]), counterpart_id)
                stats["linked_existing"] += 1
            else:
                api.create_counterpart(str(row["id"]), route.destination_account_id)
                stats["created"] += 1
            count_per_route[route.tag] = count_per_route.get(route.tag, 0) + 1
            actionable += 1
        except ApiError as exc:
            if exc.status == 400 and ("already part of a transfer" in exc.detail.lower() or
                                      "already linked" in exc.detail.lower()):
                stats["skipped"]["concurrent_pair"] = stats["skipped"].get("concurrent_pair", 0) + 1
                continue
            if settings["on_error"] == "stop":
                raise
            stats["skipped"]["api_error"] = stats["skipped"].get("api_error", 0) + 1
    return stats


class Plugin:
    def routine(self, params: dict, context: Any) -> dict:
        if params.get("routine") != "apply":
            raise ConfigError("Unknown routine")
        settings = parse_config(context.config)
        api = SecuroApi(context.securo)
        stats = _process(api, settings)
        stats["last_run_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        return {"state": stats}


plugin = Plugin()
