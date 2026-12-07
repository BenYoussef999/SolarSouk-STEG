"""Darja reply composer: turns the agent's *verified* outcome into a short Tunisian Darja message.

Deliberately template-based (no LLM): every number, hash and governorate comes from the settled state,
so the farmer can never be told something the ledger does not say, and it works offline. It answers in
the script the user wrote in: Arabic script if the message contained Arabic letters, otherwise Arabizi
(the Latin/number spelling most Tunisians use in SMS and WhatsApp).
"""
import re

_ARABIC = re.compile(r"[\u0600-\u06FF]")


_REASONS = {  # policy-gate codes -> Darja (Arabizi, Arabic script); unknown codes are shown as-is
    "CLAIM_EXCEEDS_GENERATION": ("el talab akthar men el courant elli tawallad",
                                 "الطلب أكثر من الكهرباء اللي تولّدت"),
    "VOLTAGE_OUT_OF_BAND_DATA_UNRELIABLE": ("el voltage kharej el 7oudoud (el ma3loumet ma t3awlch 3lihom)",
                                            "الڤولطاج خارج الحدود (المعلومات ما تعتمدش)"),
}


def _reasons(state: dict, arabic: bool) -> str:
    return ", ".join(_REASONS.get(v, (v, v))[1 if arabic else 0] for v in state.get("policy_violations") or [])


def _arabic(state: dict) -> bool:
    return bool(_ARABIC.search(state.get("darja_input") or ""))


def reply_settled(state: dict, claimed: float, carbon_kg: float, tx_hash: str) -> str:
    gov, node = state["governorate"], state["node_code"]
    windows = ", ".join(state.get("pump_schedule", {}).get("recommended_pump_windows") or [])
    retries = state.get("retries", 0)
    if _arabic(state):
        text = (f"بركة عليك يا خوي! في {gov} (العقدة {node}) تسجّلوا {claimed:g} كيلواط/ساعة كهرباء خضراء "
                f"وتثبّتت على البلوكشين. وفّرت {carbon_kg:g} كغ CO2. الوصل: {tx_hash[:12]}...")
        if windows:
            text += f" وقت الپمپ المناسب: {windows}."
        if retries:
            text += " نقّصنا الطلب باش يوافق الإنتاج الحقيقي."
        return text
    text = (f"Barka 3lik ya khouya! Fi {gov} (node {node}) tsajjlou {claimed:g} kWh courant khadhra "
            f"w tthabbtou 3al blockchain. Wafferna {carbon_kg:g} kg CO2. Recu: {tx_hash[:12]}...")
    if windows:
        text += f" Wa9t el pompe el monasseb: {windows}."
    if retries:
        text += " Na99asna el talab bech yewefa9 el production el 7a9i9iya."
    return text


def reply_auditor_alert(state: dict) -> str:
    gov, node = state["governorate"], state["node_code"]
    reasons = _reasons(state, _arabic(state))
    if _arabic(state):
        return (f"تنبيه! فما مشكل في {node} ({gov}): {reasons}. ما تسجّل شي على البلوكشين "
                "والمراجع باش يتصل بيك.")
    return (f"Tanbih! Fama mochkla fi {node} ({gov}): {reasons}. Ma tsajjel chay 3al blockchain, "
            "el mourajia3 bech yet3awen m3ak.")


def reply_nothing_to_settle(state: dict) -> str:
    gov, node = state["governorate"], state["node_code"]
    if _arabic(state):
        return f"في {node} ({gov}) ما تولّد حتى كهرباء خضراء في الفترة هاذي، ما فما شي باش نسجّلوه."
    return f"Fi {node} ({gov}) ma tawallad 7atta courant khadhra fi el fatra hedhi, ma famma chay bech nsajlouh."
