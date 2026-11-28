import sys
import uuid

from agent.runner import run_agent

SCENARIOS = {
    "ok": "Ya khouya fi Kasserine el sonda habtet 28% wel skhana 37 darja, lazmenna maa urgent!",
    "depasse": "Kasserine urgent 6000 litres",
    "alerte": "Kasserine urgent 20000 litres",
}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "ok"
    thread_id = f"scenario-{name}-{uuid.uuid4().hex[:6]}"
    state = {"thread_id": thread_id, "node_code": "KAS-SBEITLA-PLOT-04",
             "darja_input": SCENARIOS[name], "moisture_pct": 28.4,
             "temp_c": 37.2, "flow_l_min": 182.0}
    final, execution = run_agent(state)
    print("corrections    :", final["retries"])
    print("alerte auditeur:", final.get("auditor_alert", False))
    print("recommandation :", final["final_explanation"])
    print("Django         : AgentLoopExecution id =", execution.id)