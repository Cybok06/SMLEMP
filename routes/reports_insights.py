from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any, Dict, List, Optional, Tuple

from bson import ObjectId
from flask import Blueprint, jsonify, render_template, request

from db import db
from login import get_current_identity, role_required

reports_insights_bp = Blueprint("reports_insights", __name__, url_prefix="/reports")

users_col = db["users"]
inventory_outflow_col = db["inventory_products_outflow"]
customers_col = db["customers"]
payments_col = db["payments"]
inventory_col = db["inventory"]


def _oid(val: Any) -> Optional[ObjectId]:
    try:
        return ObjectId(str(val))
    except Exception:
        return None


def _id_variants(val: Any) -> List[Any]:
    if not val:
        return []
    variants: List[Any] = []
    val_str = str(val)
    variants.append(val_str)
    oid = _oid(val)
    if oid:
        variants.append(oid)
    return variants


def _parse_date_range(args) -> Tuple[datetime, datetime, str]:
    preset = (args.get("range") or "30").strip()
    start_str = (args.get("start") or "").strip()
    end_str = (args.get("end") or "").strip()

    now = datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    start = now - timedelta(days=29)
    end = now
    label = "Last 30 days"

    if preset in {"7", "30", "90"}:
        days = int(preset)
        start = now - timedelta(days=days - 1)
        end = now
        label = f"Last {days} days"
    elif preset == 'custom' and start_str and end_str:
        label = "Custom range"
        try:
            if start_str:
                start = datetime.strptime(start_str, "%Y-%m-%d")
            if end_str:
                end = datetime.strptime(end_str, "%Y-%m-%d")
        except ValueError:
            raise ValueError('Enter valid start and end dates.')
    else:
        raise ValueError('Choose a valid date range.')
    if start > end:
        raise ValueError('Start date must be on or before end date.')

    return start, end, label


def _list_managers() -> List[Dict[str, Any]]:
    managers = list(users_col.find({"role": "manager"}, {"name": 1, "branch": 1}))
    return [
        {"id": str(m.get("_id")), "name": m.get("name") or "Manager", "branch": m.get("branch") or "-"}
        for m in managers
    ]


def _list_branches() -> List[str]:
    branches = users_col.distinct("branch", {"role": "manager"})
    return sorted([b for b in branches if b])


def _agent_query(manager_variants: List[Any], branch: str | None, manager_map: Dict[str, str]) -> Dict[str, Any]:
    query: Dict[str, Any] = {"role": "agent"}
    manager_ids = list(manager_variants or [])
    if branch:
        branch_manager_ids = _manager_ids_for_branch(branch)
        if manager_ids:
            manager_set = {str(v) for v in manager_ids}
            branch_manager_ids = [mid for mid in branch_manager_ids if str(mid) in manager_set]
        manager_ids = branch_manager_ids
    if manager_ids or manager_variants or branch:
        query["manager_id"] = {"$in": manager_ids}
    return query


def _list_agents(manager_variants: List[Any], branch: str | None, manager_map: Dict[str, str]) -> List[Dict[str, Any]]:
    agents = list(users_col.find(_agent_query(manager_variants, branch, manager_map), {"name": 1, "manager_id": 1}))
    return [
        {
            "id": str(a.get("_id")),
            "name": a.get("name") or a.get("username") or "Agent",
            "branch": _branch_from_agent_doc(a, manager_map) or "-",
        }
        for a in agents
    ]


def _agent_map(agent_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    if not agent_ids:
        return {}
    oids = [oid for oid in (_oid(v) for v in agent_ids) if oid]
    query: Dict[str, Any] = {"role": "agent", "_id": {"$in": list(set(oids + agent_ids))}}
    docs = list(users_col.find(query, {"name": 1, "manager_id": 1}))
    return {str(d["_id"]): d for d in docs}


def _manager_ids_for_branch(branch: str) -> List[Any]:
    if not branch:
        return []
    managers = list(users_col.find({"role": "manager", "branch": branch}, {"_id": 1}))
    ids = []
    for m in managers:
        mid = m.get("_id")
        if not mid:
            continue
        ids.append(mid)
        ids.append(str(mid))
    return ids


def _as_float(val: Any) -> float:
    try:
        value = float(val.to_decimal() if hasattr(val, 'to_decimal') else val)
        return value if isfinite(value) else 0.0
    except Exception:
        return 0.0


def _status_allows_liability(status_raw: Any) -> bool:
    status = (status_raw or "payment_ongoing").strip().lower()
    return status not in {"completed", "approved", "packaging", "delivering", "delivered", "closed"}


def _product_status_allows_liability(status_raw: Any) -> bool:
    status = (status_raw or "active").strip().lower()
    return status not in {"completed", "closed", "packaged", "delivered"}


def _build_manager_map() -> Dict[str, str]:
    managers = list(users_col.find({"role": "manager"}, {"branch": 1}))
    return {str(m.get("_id")): (m.get("branch") or "Unknown") for m in managers if m.get("_id")}


def _branch_from_agent_doc(agent_doc: Dict[str, Any], manager_map: Dict[str, str]) -> str:
    mid = agent_doc.get("manager_id")
    if mid is None:
        return "Unknown"
    return manager_map.get(str(mid), "Unknown")


@reports_insights_bp.route("/insights", methods=["GET"])
@role_required("executive", "admin", "manager")
def insights_page():
    ident = get_current_identity()
    role = ident.get("role")
    if role == 'manager' and not ident.get('user_id'):
        return 'Forbidden', 403

    manager_id = ident.get("user_id") if role == "manager" else (request.args.get("manager_id") or "")
    manager_variants = _id_variants(manager_id)
    manager_map = _build_manager_map()

    now = datetime.now(timezone.utc)
    default_start = (now - timedelta(days=29)).strftime("%Y-%m-%d")
    default_end = now.strftime("%Y-%m-%d")

    context = {
        "identity": ident,
        "managers": _list_managers(),
        "branches": _list_branches(),
        "agents": _list_agents(manager_variants, None, manager_map),
        "default_start": default_start,
        "default_end": default_end,
        "default_range": "30",
        "manager_id": str(manager_id) if manager_id else "",
        "can_pick_manager": role in {"executive", "admin"},
    }
    return render_template("reports/insights.html", **context)


def _date_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


@reports_insights_bp.route("/insights/data", methods=["GET"])
@role_required("executive", "admin", "manager")
def insights_data():
    ident = get_current_identity()
    role = ident.get("role")
    if role == 'manager' and not ident.get('user_id'):
        return jsonify(ok=False, message='Forbidden'), 403

    manager_id = ident.get("user_id") if role == "manager" else (request.args.get("manager_id") or "")
    manager_variants = _id_variants(manager_id)
    manager_map = _build_manager_map()
    branch = (request.args.get("branch") or "").strip()
    agent_id = (request.args.get("agent") or "").strip()

    try:
        start_dt, end_dt, range_label = _parse_date_range(request.args)
    except ValueError as error:
        return jsonify(ok=False, message=str(error)), 400
    end_exclusive = end_dt + timedelta(days=1)
    start_date_str = start_dt.strftime("%Y-%m-%d")
    end_date_str = end_dt.strftime("%Y-%m-%d")

    branch_manager_ids = _manager_ids_for_branch(branch) if branch else []
    if branch_manager_ids and manager_variants:
        manager_set = {str(v) for v in manager_variants}
        branch_manager_ids = [mid for mid in branch_manager_ids if str(mid) in manager_set]

    branch_agent_ids: List[str] = []
    if branch:
        agent_query: Dict[str, Any] = {"role": "agent", "manager_id": {"$in": branch_manager_ids}}
        branch_agent_ids = [str(a.get("_id")) for a in users_col.find(agent_query, {"_id": 1}) if a.get("_id")]

    # ---- Profit (inventory_products_outflow) ----
    outflow_conditions: List[Dict[str, Any]] = [
        {"created_at": {"$gte": start_dt, "$lt": end_exclusive}}
    ]

    if manager_variants:
        manager_agent_ids = [a["id"] for a in _list_agents(manager_variants, None, manager_map)]
        manager_or: List[Dict[str, Any]] = [{"manager_id": {"$in": manager_variants}}]
        if manager_agent_ids:
            manager_or += [
                {"agent_id": {"$in": manager_agent_ids}},
                {"by_user": {"$in": manager_agent_ids}},
                {"agent.id": {"$in": manager_agent_ids}},
            ]
        outflow_conditions.append({"$or": manager_or})

    if branch:
        if branch_agent_ids:
            outflow_conditions.append({
                "$or": [
                    {"agent_id": {"$in": branch_agent_ids}},
                    {"by_user": {"$in": branch_agent_ids}},
                    {"agent.id": {"$in": branch_agent_ids}},
                ]
            })
        else:
            outflow_conditions.append({"agent_id": {"$in": []}})

    if agent_id:
        outflow_conditions.append({
            "$or": [
                {"agent_id": agent_id},
                {"by_user": agent_id},
                {"agent.id": agent_id},
            ]
        })

    outflow_query = {"$and": outflow_conditions} if outflow_conditions else {}
    outflow_docs = list(
        inventory_outflow_col.find(
            outflow_query,
            {
                "total_profit": 1,
                "created_at": 1,
                "agent_id": 1,
                "agent_name": 1,
                "agent_branch": 1,
                "by_user": 1,
                "agent": 1,
            },
        )
    )

    profit_trend_map: Dict[str, float] = {}
    outflow_agent_ids: List[str] = []
    for d in outflow_docs:
        created = d.get("created_at")
        if isinstance(created, datetime):
            key = _date_key(created)
            profit_trend_map[key] = profit_trend_map.get(key, 0.0) + _as_float(d.get("total_profit"))

        agent_val = d.get("agent_id") or d.get("by_user") or (d.get("agent") or {}).get("id")
        if agent_val:
            outflow_agent_ids.append(str(agent_val))

    agent_map = _agent_map(list(set(outflow_agent_ids)))

    profit_total = 0.0
    profit_by_branch: Dict[str, float] = {}
    profit_by_agent: Dict[str, float] = {}

    for doc in outflow_docs:
        profit = _as_float(doc.get("total_profit"))
        profit_total += profit

        agent_val = doc.get("agent_id") or doc.get("by_user") or (doc.get("agent") or {}).get("id")
        agent_key = str(agent_val) if agent_val else "unknown"
        agent_doc = agent_map.get(agent_key) or {}
        branch_name = _branch_from_agent_doc(agent_doc, manager_map)
        agent_name = doc.get("agent_name") or agent_doc.get("name") or "Unknown"

        profit_by_branch[branch_name] = profit_by_branch.get(branch_name, 0.0) + profit
        profit_by_agent[agent_name] = profit_by_agent.get(agent_name, 0.0) + profit

    profit_by_branch_rows = [
        {"label": k, "value": round(v, 2)}
        for k, v in sorted(profit_by_branch.items(), key=lambda kv: kv[1], reverse=True)
    ]
    profit_by_agent_rows = [
        {"label": k, "value": round(v, 2)}
        for k, v in sorted(profit_by_agent.items(), key=lambda kv: kv[1], reverse=True)
    ]

    # Customer receipts and product receivables are independent measures.
    from services.insights_payments import insights_customer_payments
    liability = insights_customer_payments(
        db, manager_id=manager_id, branch=branch, agent_id=agent_id,
        start=start_date_str, end=end_date_str,
    )
    liability_total = liability["total"]
    liability_count = liability["count"]
    liability_by_branch_rows = liability["by_branch"]
    liability_by_agent_rows = liability["by_agent"]
    liability_trend_map = liability["trend"]
    top_owing_rows = liability["top_owing"]
    dormant_rows = liability["dormant"]
    top_paying_rows = liability["top_paying"]

    # Current physical stock, independent of the activity date range.
    from services.insights_stock import current_stock_cost
    stock = current_stock_cost(db, manager_id=manager_id, branch=branch, agent_id=agent_id)
    stock_total = stock['total']

    trend_labels = sorted(set(list(profit_trend_map.keys()) + list(liability_trend_map.keys())))
    profit_trend = [round(profit_trend_map.get(day, 0.0), 2) for day in trend_labels]
    liability_trend = [round(liability_trend_map.get(day, 0.0), 2) for day in trend_labels]

    selected_agent_doc = None
    if agent_id and any(row['id'] == agent_id for row in _list_agents(manager_variants, branch or None, manager_map)):
        selected_agent_doc = users_col.find_one({"_id": _oid(agent_id)}, {"name": 1, "manager_id": 1})

    return jsonify(
        ok=True,
        range={
            "start": start_date_str,
            "end": end_date_str,
            "label": range_label,
        },
        meta={
            "branch_selected": bool(branch),
            "agent_selected": bool(agent_id),
        },
        filters={
            "agents": _list_agents(manager_variants, branch or None, manager_map),
        },
        agent_focus={
            "id": agent_id or "",
            "name": (selected_agent_doc or {}).get("name") or "",
            "branch": _branch_from_agent_doc((selected_agent_doc or {}), manager_map),
        },
        summary={
            "profit_total": round(profit_total, 2),
            "liability_total": round(liability_total, 2),
            "liability_count": liability_count,
            "stock_cost_total": round(stock_total, 2),
        },
        stock_basis=stock,
        liability_basis={
            "calculation": "ongoing_customer_money_held",
            "as_of": liability["as_of"],
            "receipt_count": liability["receipt_count"],
            "product_balance": liability["product_balance"], "susu_balance": liability["susu_balance"],
            "deposits": liability["deposits"], "withdrawals_and_deductions": liability["withdrawals"],
            "undated_receipts": liability["undated_receipts"],
            "excluded_nonpositive_or_invalid": liability["excluded_nonpositive_or_invalid"],
        },
        tables={
            "profit_by_branch": profit_by_branch_rows,
            "profit_by_agent": profit_by_agent_rows,
            "liability_by_branch": liability_by_branch_rows,
            "liability_by_agent": liability_by_agent_rows,
            "top_owing": top_owing_rows,
            "top_paying": top_paying_rows,
            "dormant_customers": dormant_rows,
            "customer_money_held": liability["customers"],
        },
        charts={
            "profit_by_branch": profit_by_branch_rows,
            "liability_by_branch": liability_by_branch_rows,
            "profit_by_agent": profit_by_agent_rows,
            "liability_by_agent": liability_by_agent_rows,
            "trend_labels": trend_labels,
            "profit_trend": profit_trend,
            "liability_trend": liability_trend,
        }
    )


try:
    inventory_outflow_col.create_index([("created_at", 1)])
    inventory_outflow_col.create_index([("manager_id", 1)])
    inventory_outflow_col.create_index([("agent_branch", 1)])
    inventory_outflow_col.create_index([("agent_id", 1)])
    payments_col.create_index([("customer_id", 1), ("date", 1)])
    payments_col.create_index([("agent_id", 1), ("date", 1)])
    customers_col.create_index([("agent_id", 1), ("manager_id", 1)])
except Exception:
    pass
