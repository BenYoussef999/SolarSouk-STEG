import os

import django


def _setup_django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()


def record_execution(final_state: dict, trigger_source: str = "cli"):
    """Creates ONE AgentLoopExecution from the final graph state, plus the
    OnChainZKReceipt when the agent anchored a settlement."""
    _setup_django()
    from backend.tunisovereign_core.models import AgentLoopExecution, OnChainZKReceipt, ResourceNodePlot

    trace = final_state.get("skills_trace", [])
    node = ResourceNodePlot.objects.filter(node_code=final_state.get("node_code")).first()
    execution = AgentLoopExecution.objects.create(
        node=node,
        thread_id=final_state["thread_id"],
        trigger_source=trigger_source,
        darja_transcript=final_state.get("darja_input", ""),
        parsed_intent_json=final_state.get("parsed_intent", {}),
        graph_path=[t[len("node::"):] for t in trace if t.startswith("node::")],
        mcp_tools_invoked=[t for t in trace if t.startswith("FastMCP::")],
        skills_executed=[t for t in trace if not t.startswith(("FastMCP::", "node::"))],
        final_recommendation=final_state.get("final_explanation", ""),
        confidence_score=final_state.get("confidence", 0.0),
    )
    receipt = final_state.get("zk_receipt")
    if receipt:
        OnChainZKReceipt.objects.create(
            agent_execution=execution,
            zk_commitment_hash=receipt["commitment_hash"],
            public_inputs_json=receipt.get("public_inputs", {}),
            tx_hash=receipt["tx_hash"],
            block_number=receipt["block_number"],
            network_name=receipt.get("network", "anvil")[:32],
            is_verified_on_chain=not receipt.get("simulated", False),
        )
    return execution
