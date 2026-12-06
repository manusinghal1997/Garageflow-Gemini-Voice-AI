import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(__file__).parent / "data"
INVENTORY_PATH = DATA_DIR / "inventory.json"


def _load_initial_inventory() -> List[Dict[str, Any]]:
    with open(INVENTORY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _initial_job_cards() -> List[Dict[str, Any]]:
    return [
        {
            "job_card_id": "JC-2846",
            "vehicle": "Hyundai Creta",
            "reg_no": "MH14 XY 5678",
            "odometer_km": 28500,
            "technician": "Suresh Patil",
            "services": ["AC Service", "Cabin Filter"],
            "warranty_status": "Covered",
            "status": "In Progress",
            "estimate_inr": 0,
            "reserved_parts": ["HY-ACF-97133"],
            "created_at": "10:15 AM",
        },
        {
            "job_card_id": "JC-2845",
            "vehicle": "Tata Nexon EV",
            "reg_no": "MH12 EV 9900",
            "odometer_km": 19200,
            "technician": "Amit Verma",
            "services": ["HV Battery Diagnostic", "Coolant Valve"],
            "warranty_status": "Covered",
            "status": "Done",
            "estimate_inr": 0,
            "reserved_parts": ["TT-COOL-EV3"],
            "created_at": "09:40 AM",
        },
        {
            "job_card_id": "JC-2844",
            "vehicle": "Hyundai i20",
            "reg_no": "MH12 CD 3344",
            "odometer_km": 22400,
            "technician": "Ravi Kumar",
            "services": ["Lower Arm Ball Joint"],
            "warranty_status": "Borderline",
            "status": "HITL Pending",
            "estimate_inr": 5800,
            "reserved_parts": [],
            "created_at": "09:10 AM",
        },
    ]


def _initial_hitl_requests() -> List[Dict[str, Any]]:
    return [
        {
            "hitl_id": "HITL-101",
            "job_card_id": "JC-2844",
            "vehicle": "Hyundai i20 · MH12 CD 3344",
            "repair": "Front Lower Arm & Ball Joint (50% Goodwill)",
            "estimate_inr": 5800,
            "warranty_note": "Borderline under TSB-SUS-18 (Pg 38): premature boot tear <25k km.",
            "technician": "Ravi Kumar",
            "reason": "Borderline Warranty",
            "status": "Pending",
            "advisor": None,
            "created_at": "09:12 AM",
        }
    ]


class GarageStore:
    def __init__(self) -> None:
        self.reset()
        self._subscribers: List[asyncio.Queue] = []

    def reset(self) -> None:
        self.inventory: List[Dict[str, Any]] = _load_initial_inventory()
        self.job_cards: List[Dict[str, Any]] = _initial_job_cards()
        self.hitl_requests: List[Dict[str, Any]] = _initial_hitl_requests()
        self._next_jc_num = 2847
        self._next_hitl_num = 102

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    async def broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        msg = {"type": event_type, "payload": payload, "state": self.get_state()}
        for q in list(self._subscribers):
            await q.put(msg)

    def get_state(self) -> Dict[str, Any]:
        pending_hitl = [h for h in self.hitl_requests if h["status"] == "Pending"]
        warranty_count = sum(
            1 for jc in self.job_cards if jc["warranty_status"] in ("Covered", "Borderline")
        )
        total_revenue = sum(jc.get("estimate_inr", 0) for jc in self.job_cards)
        return {
            "job_cards": self.job_cards,
            "hitl_requests": self.hitl_requests,
            "inventory": self.inventory,
            "kpis": {
                "todays_jobs": len(self.job_cards) + 11,
                "hitl_pending": len(pending_hitl),
                "warranty_claims": warranty_count + 3,
                "revenue_inr": total_revenue + 112000,
            },
        }

    def create_job_card(
        self,
        vehicle: str,
        reg_no: str,
        services: List[str],
        odometer_km: int = 42000,
        technician: str = "Ravi Kumar",
        estimate_inr: int = 0,
    ) -> Dict[str, Any]:
        jc_id = f"JC-{self._next_jc_num}"
        self._next_jc_num += 1
        card = {
            "job_card_id": jc_id,
            "vehicle": vehicle,
            "reg_no": reg_no.upper(),
            "odometer_km": odometer_km,
            "technician": technician,
            "services": services,
            "warranty_status": "Pending Check",
            "status": "Active",
            "estimate_inr": estimate_inr,
            "reserved_parts": [],
            "created_at": datetime.now().strftime("%I:%M %p"),
        }
        self.job_cards.insert(0, card)
        return card

    def update_job_card_warranty(
        self, job_card_id: str, warranty_status: str, estimate_inr: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        for jc in self.job_cards:
            if jc["job_card_id"] == job_card_id:
                jc["warranty_status"] = warranty_status
                if estimate_inr is not None:
                    jc["estimate_inr"] = estimate_inr
                return jc
        return None

    def check_and_reserve_part(self, part_query: str, reserve: bool = True) -> Dict[str, Any]:
        q = part_query.lower()
        matches = []
        for item in self.inventory:
            haystack = f"{item['sku']} {item['name']} {item['category']} {item['oem']}".lower()
            score = sum(1 for tok in q.split() if tok in haystack)
            if score > 0:
                matches.append((score, item))
        matches.sort(key=lambda x: x[0], reverse=True)
        if not matches:
            return {"found": False, "query": part_query, "message": "Part not found in catalog."}

        item = matches[0][1]
        reserved = False
        if reserve and item["qty_in_stock"] > 0:
            item["qty_in_stock"] -= 1
            reserved = True

        status = (
            "In Stock"
            if item["qty_in_stock"] >= 3
            else ("Low Stock" if item["qty_in_stock"] > 0 else "Backorder")
        )
        return {
            "found": True,
            "sku": item["sku"],
            "name": item["name"],
            "qty_remaining": item["qty_in_stock"],
            "unit": item["unit"],
            "price_inr": item["price_inr"],
            "status": status,
            "eta_days": item["eta_days"],
            "reserved": reserved,
        }

    def create_hitl_request(
        self,
        job_card_id: str,
        vehicle: str,
        repair: str,
        estimate_inr: int,
        warranty_note: str,
        reason: str = "High Value (>₹5,000)",
        technician: str = "Ravi Kumar",
    ) -> Dict[str, Any]:
        hitl_id = f"HITL-{self._next_hitl_num}"
        self._next_hitl_num += 1
        req = {
            "hitl_id": hitl_id,
            "job_card_id": job_card_id,
            "vehicle": vehicle,
            "repair": repair,
            "estimate_inr": estimate_inr,
            "warranty_note": warranty_note,
            "technician": technician,
            "reason": reason,
            "status": "Pending",
            "advisor": None,
            "created_at": datetime.now().strftime("%I:%M %p"),
        }
        self.hitl_requests.insert(0, req)
        for jc in self.job_cards:
            if jc["job_card_id"] == job_card_id:
                jc["status"] = "HITL Pending"
                jc["estimate_inr"] = max(jc.get("estimate_inr", 0), estimate_inr)
        return req

    def resolve_hitl(
        self, hitl_id: str, decision: str, advisor: str = "Priya Sharma", modified_inr: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        for req in self.hitl_requests:
            if req["hitl_id"] == hitl_id:
                req["status"] = decision
                req["advisor"] = advisor
                if modified_inr is not None:
                    req["estimate_inr"] = modified_inr
                for jc in self.job_cards:
                    if jc["job_card_id"] == req["job_card_id"]:
                        jc["status"] = "Approved" if decision == "Approved" else ("Modified" if decision == "Modified" else "Rejected")
                        if modified_inr is not None:
                            jc["estimate_inr"] = modified_inr
                return req
        return None


store = GarageStore()
