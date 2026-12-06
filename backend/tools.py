from typing import Any, Dict, List
from google.genai import types
from backend.rag import rag_engine
from backend.store import store


TOOL_DECLARATIONS = [
    types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="create_job_card",
                description=(
                    "Create a new vehicle repair job card in the Dealer Management System (DMS). "
                    "Call this when the mechanic mentions a vehicle, registration number, or repair tasks."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "vehicle": types.Schema(type=types.Type.STRING, description="Vehicle make and model, e.g. Swift Dzire 2022"),
                        "reg_no": types.Schema(type=types.Type.STRING, description="Vehicle registration number, e.g. MH12 AB 1234"),
                        "services": types.Schema(
                            type=types.Type.ARRAY,
                            items=types.Schema(type=types.Type.STRING),
                            description="List of requested repair or service items",
                        ),
                        "odometer_km": types.Schema(type=types.Type.INTEGER, description="Odometer reading in km, default 42000"),
                        "technician": types.Schema(type=types.Type.STRING, description="Technician name, default Ravi Kumar"),
                    },
                    required=["vehicle", "reg_no", "services"],
                ),
            ),
            types.FunctionDeclaration(
                name="query_warranty",
                description=(
                    "Search official OEM Technical Service Bulletins (TSBs) and warranty manuals via RAG. "
                    "Always call this before answering any warranty coverage question."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(type=types.Type.STRING, description="Component, vehicle model, or warranty question"),
                        "job_card_id": types.Schema(type=types.Type.STRING, description="Optional job card ID to attach warranty status to"),
                    },
                    required=["query"],
                ),
            ),
            types.FunctionDeclaration(
                name="check_inventory",
                description=(
                    "Check live spare parts stock availability in the workshop inventory and optionally reserve 1 unit."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "part_query": types.Schema(type=types.Type.STRING, description="Part name or SKU, e.g. front brake pads, engine oil, clutch kit, oil filter"),
                        "reserve": types.Schema(type=types.Type.BOOLEAN, description="Whether to reserve 1 unit if in stock"),
                    },
                    required=["part_query"],
                ),
            ),
            types.FunctionDeclaration(
                name="request_hitl_approval",
                description=(
                    "Escalate a high-value repair (>5000 INR) or borderline warranty claim to the Service Advisor "
                    "for one-tap Human-in-the-Loop (HITL) approval."
                ),
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "job_card_id": types.Schema(type=types.Type.STRING, description="Job card ID, e.g. JC-2847"),
                        "vehicle": types.Schema(type=types.Type.STRING, description="Vehicle and reg no"),
                        "repair": types.Schema(type=types.Type.STRING, description="Repair item needing approval"),
                        "estimate_inr": types.Schema(type=types.Type.INTEGER, description="Estimated repair cost in INR"),
                        "warranty_note": types.Schema(type=types.Type.STRING, description="OEM TSB or warranty reason"),
                        "reason": types.Schema(type=types.Type.STRING, description="Escalation reason, e.g. High Value (>Rs.5,000) or Borderline Warranty"),
                    },
                    required=["job_card_id", "vehicle", "repair", "estimate_inr", "warranty_note"],
                ),
            ),
        ]
    )
]


async def execute_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "create_job_card":
        card = store.create_job_card(
            vehicle=args.get("vehicle", "Swift Dzire"),
            reg_no=args.get("reg_no", "MH12 AB 1234"),
            services=args.get("services", ["General Inspection"]),
            odometer_km=int(args.get("odometer_km", 42000)),
            technician=args.get("technician", "Ravi Kumar"),
        )
        await store.broadcast("job_card_created", card)
        return {"status": "success", "job_card": card}

    if name == "query_warranty":
        hits = rag_engine.search(args.get("query", ""), top_k=2)
        top = hits[0] if hits else {}
        jc_id = args.get("job_card_id")
        if jc_id and top:
            w_status = "Covered" if top.get("covered") else ("Borderline" if top.get("borderline") else "Not Covered")
            store.update_job_card_warranty(jc_id, w_status)
        await store.broadcast("warranty_queried", {"query": args.get("query"), "result": top})
        return {"status": "success", "top_match": top, "other_matches": hits[1:]}

    if name == "check_inventory":
        res = store.check_and_reserve_part(
            part_query=args.get("part_query", ""),
            reserve=bool(args.get("reserve", True)),
        )
        await store.broadcast("inventory_checked", res)
        return res

    if name == "request_hitl_approval":
        req = store.create_hitl_request(
            job_card_id=args.get("job_card_id", "JC-2847"),
            vehicle=args.get("vehicle", "Swift Dzire"),
            repair=args.get("repair", "Clutch Replacement"),
            estimate_inr=int(args.get("estimate_inr", 8200)),
            warranty_note=args.get("warranty_note", "Requires Advisor review"),
            reason=args.get("reason", "High Value (>₹5,000)"),
        )
        await store.broadcast("hitl_requested", req)
        return {"status": "pending_advisor_approval", "hitl_request": req}

    return {"error": f"Unknown tool: {name}"}
