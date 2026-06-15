import json
from pathlib import Path

import cv2


class PolygonEditor:
    def __init__(self, zones_file: str):
        self.zones_file = Path(zones_file)
        self.zones: list[dict] = []
        self.draft_points: list[tuple[int, int]] = []
        self.load()

    def on_mouse(self, event: int, x: int, y: int, flags: int, param) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            self.draft_points.append((x, y))
        elif event == cv2.EVENT_RBUTTONDOWN:
            self.close_polygon()

    def close_polygon(self) -> bool:
        if len(self.draft_points) < 3:
            self.draft_points = []
            return False
        zone_index = len(self.zones) + 1
        zone_id = f"zone_{zone_index}"
        self.zones.append(
            {
                "zone_id": zone_id,
                "label": f"Zone {zone_index}",
                "polygon": [[x, y] for x, y in self.draft_points],
            }
        )
        self.draft_points = []
        return True

    def delete_last_zone(self) -> None:
        if self.zones:
            self.zones.pop()

    def clear_zones(self) -> None:
        self.zones = []
        self.draft_points = []

    def save(self) -> None:
        payload = {"zones": self.zones}
        self.zones_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.zones_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def load(self) -> None:
        if not self.zones_file.exists():
            self.zones = []
            return
        with open(self.zones_file, encoding="utf-8") as f:
            payload = json.load(f)
        self.zones = payload.get("zones", [])

    def zone_ids(self) -> list[str]:
        return [zone["zone_id"] for zone in self.zones]
