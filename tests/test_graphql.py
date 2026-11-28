"""GraphQL: reads the database (no fake data), enforces auth/scope, and avoids N+1 queries."""
import json
from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from backend.tunisovereign_core.models import (
    AgentLoopExecution, AnomalyAndForecastEvent, CooperativeUnit, OnChainZKReceipt,
    ResourceNodePlot, StakeholderUser,
)
from tests.conftest import PASSWORD, make_solar_rows

QUERY = """
{ cooperatives%s { name governorate dailyQuotaLimit
    nodes { nodeCode
      recentAnomalies { anomalyType severity }
      recentAgentExecutions { threadId zkReceipt { txHash isVerifiedOnChain } }
      latestSolarReading { generationKwh } } } }
"""


def gql(user_or_none, query=None, args=""):
    client = Client()
    headers = {}
    if user_or_none is not None:
        r = client.post("/api/auth/login/", json.dumps({"username": user_or_none, "password": PASSWORD}),
                        content_type="application/json")
        headers["HTTP_AUTHORIZATION"] = f"Bearer {r.json()['access']}"
    r = client.post("/graphql/", json.dumps({"query": query or QUERY % args}),
                    content_type="application/json", **headers)
    return r.json()


def add_execution(node, with_receipt=True, i=0):
    ex = AgentLoopExecution.objects.create(node=node, thread_id=f"t-{node.pk}-{i}", trigger_source="test",
                                           final_recommendation="ok", confidence_score=0.9)
    if with_receipt:
        OnChainZKReceipt.objects.create(agent_execution=ex, zk_commitment_hash=f"0x{node.pk:032x}{i:032x}",
                                        tx_hash=f"0x{node.pk:032x}{i:032x}"[::-1], block_number=10 + i)
    return ex


def test_requires_authentication(world):
    out = gql(None)
    assert out.get("data") is None or out["data"]["cooperatives"] is None
    assert "Authentication required" in json.dumps(out)


def test_returns_database_rows_not_sample_data(world):
    out = gql("admin")
    names = sorted(c["name"] for c in out["data"]["cooperatives"])
    assert names == ["Kebili Solar Co-op", "Tozeur Solar Co-op"]


def test_unknown_governorate_returns_nothing(world):
    assert gql("admin", args='(governorate: "Nowhere")')["data"]["cooperatives"] == []


def test_member_is_scoped_to_own_governorate(world):
    out = gql("farmer_toz")["data"]["cooperatives"]
    assert [c["governorate"] for c in out] == ["Tozeur"]
    assert gql("farmer_toz", args='(governorate: "Kebili")')["data"]["cooperatives"] == []


def test_nested_graph_anomalies_executions_receipts_readings(world):
    AnomalyAndForecastEvent.objects.create(node=world.node_toz, anomaly_type="VOLTAGE", severity="CRITICAL",
                                           isolation_forest_score=0.7)
    add_execution(world.node_toz)
    make_solar_rows(world.node_toz, n=3)
    out = gql("admin", args='(governorate: "Tozeur")')["data"]["cooperatives"][0]["nodes"][0]
    assert out["nodeCode"] == "TOZ-SOLAR-01"
    assert out["recentAnomalies"][0]["anomalyType"] == "VOLTAGE"
    assert out["recentAgentExecutions"][0]["zkReceipt"]["isVerifiedOnChain"] is True
    assert out["latestSolarReading"]["generationKwh"] == 8.0


def test_only_latest_10_anomalies_per_node(world):
    for i in range(15):
        AnomalyAndForecastEvent.objects.create(node=world.node_toz, anomaly_type=f"A{i}", severity="LOW",
                                               isolation_forest_score=0.1)
    out = gql("admin", args='(governorate: "Tozeur")')["data"]["cooperatives"][0]["nodes"][0]
    assert len(out["recentAnomalies"]) == 10


def _populate(tag, n_coops, nodes_per_coop=3, anomalies=12):
    owner = StakeholderUser.objects.first()
    for c in range(n_coops):
        coop = CooperativeUnit.objects.create(name=f"Bulk {tag}{c}", governorate="Gafsa", daily_quota_limit=1)
        for k in range(nodes_per_coop):
            node = ResourceNodePlot.objects.create(coop=coop, owner=owner, node_code=f"BULK-{tag}-{c}-{k}",
                                                   crop_or_sector_type="x")
            for a in range(anomalies):
                AnomalyAndForecastEvent.objects.create(node=node, anomaly_type="A", severity="LOW",
                                                       isolation_forest_score=0.1)
            add_execution(node, i=hash(node.node_code) % 100000)


def _count_queries(args):
    with CaptureQueriesContext(connection) as ctx:
        out = gql("admin", args=args)
    assert "errors" not in out, out
    return len(ctx), out


def test_no_n_plus_one_query_count_is_constant(world):
    _populate("a", 1, nodes_per_coop=1)
    small, _ = _count_queries('(governorate: "Gafsa")')
    _populate("b", 8, nodes_per_coop=4)          # 33 more nodes, ~400 anomalies, 32 executions/receipts
    big, out = _count_queries('(governorate: "Gafsa")')
    assert len(out["data"]["cooperatives"]) == 9
    assert big == small, f"query count grew {small} -> {big}: N+1 present"
    assert big <= 8
