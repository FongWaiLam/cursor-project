import threading
import time

import numpy as np

from models.density_model import DensityModel
from zones.zone_counter import ZoneCounter


class InferenceWorker:
    def __init__(self, density_model: DensityModel, zone_counter: ZoneCounter, interval: float):
        self._model = density_model
        self._zone_counter = zone_counter
        self._interval = interval
        self._lock = threading.Lock()
        self._computing = False
        self._last_inference_time = 0.0
        self._density_map: np.ndarray | None = None
        self._global_count = 0.0
        self._zone_counts: dict[str, float] = {}
    def try_start(self, frame: np.ndarray, zones: list[dict], *, force: bool = False) -> bool:
        now = time.perf_counter()
        with self._lock:
            if self._computing:
                return False
            if (
                not force
                and self._last_inference_time > 0
                and (now - self._last_inference_time) < self._interval
            ):
                return False
            self._computing = True

        frame_copy = frame.copy()
        zones_copy = [dict(zone, polygon=[point[:] for point in zone["polygon"]]) for zone in zones]
        threading.Thread(
            target=self._run,
            args=(frame_copy, zones_copy),
            daemon=True,
        ).start()
        return True

    def _run(self, frame: np.ndarray, zones: list[dict]) -> None:
        try:
            density_map, global_count = self._model.predict(frame)
            zone_counts = self._zone_counter.count_zones(density_map, zones)
            with self._lock:
                self._density_map = density_map
                self._global_count = global_count
                self._zone_counts = zone_counts
                self._last_inference_time = time.perf_counter()
            print(f"Count updated: global={int(round(global_count))}, zones={zone_counts}")
        finally:
            with self._lock:
                self._computing = False

    def get_display_state(
        self,
    ) -> tuple[np.ndarray | None, float, dict[str, float], bool, float]:
        with self._lock:
            density_map = self._density_map.copy() if self._density_map is not None else None
            return (
                density_map,
                self._global_count,
                dict(self._zone_counts),
                self._computing,
                self._last_inference_time,
            )
