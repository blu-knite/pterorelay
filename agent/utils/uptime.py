"""Recorded server uptime."""

from datetime import datetime, timezone


# ─── Uptime helpers ───────────────────────────────────────────────────────────
def format_uptime(seconds: float) -> str:
    if seconds <= 0:
        return "0m"
    seconds = int(seconds)
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m, _ = divmod(r, 60)
    parts = []
    if d: parts.append(f"{d}d")
    if h: parts.append(f"{h}h")
    if m: parts.append(f"{m}m")
    return " ".join(parts) or "< 1m"


def update_uptime(config, server_id: str, new_state: str):
    now = datetime.now(timezone.utc).timestamp()
    data = config["uptime_data"].setdefault(server_id, {
        "last_start": None, "total_seconds": 0, "state": "offline"
    })
    old_state = data.get("state", "offline")
    if new_state == "running" and old_state != "running":
        data["last_start"] = now
    if new_state == "offline" and old_state == "running":
        if data.get("last_start"):
            data["total_seconds"] += now - data["last_start"]
            data["last_start"] = None
    data["state"] = new_state


def get_current_uptime(config, server_id: str) -> float:
    now = datetime.now(timezone.utc).timestamp()
    data = config["uptime_data"].get(server_id, {})
    total = data.get("total_seconds", 0)
    if data.get("state") == "running" and data.get("last_start"):
        total += now - data["last_start"]
    return total
