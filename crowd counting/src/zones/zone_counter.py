import cv2
import numpy as np


class ZoneCounter:
    def count_zones(self, density_map: np.ndarray, zones: list[dict]) -> dict[str, float]:
        counts: dict[str, float] = {}
        for zone in zones:
            polygon = np.array(zone["polygon"], dtype=np.int32)
            mask = np.zeros(density_map.shape[:2], dtype=np.float32)
            cv2.fillPoly(mask, [polygon], 1.0)
            counts[zone["zone_id"]] = float((density_map * mask).sum())
        return counts
