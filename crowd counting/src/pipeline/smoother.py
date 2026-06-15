from collections import deque


class TemporalSmoother:
    def __init__(self, window_frames: int):
        self.window_frames = max(1, window_frames)
        self._global_history: deque[float] = deque(maxlen=self.window_frames)
        self._zone_histories: dict[str, deque[float]] = {}

    def update(self, global_count: float, zone_counts: dict[str, float]) -> tuple[float, dict[str, float]]:
        self._global_history.append(global_count)

        for zone_id, count in zone_counts.items():
            if zone_id not in self._zone_histories:
                self._zone_histories[zone_id] = deque(maxlen=self.window_frames)
            self._zone_histories[zone_id].append(count)

        smoothed_global = self._median(self._global_history)
        smoothed_zones = {
            zone_id: self._median(history)
            for zone_id, history in self._zone_histories.items()
        }
        return smoothed_global, smoothed_zones

    def reset_zones(self, zone_ids: list[str]) -> None:
        self._zone_histories = {zone_id: deque(maxlen=self.window_frames) for zone_id in zone_ids}

    @staticmethod
    def _median(values: deque[float]) -> float:
        if not values:
            return 0.0
        sorted_values = sorted(values)
        mid = len(sorted_values) // 2
        if len(sorted_values) % 2 == 0:
            return (sorted_values[mid - 1] + sorted_values[mid]) / 2.0
        return sorted_values[mid]
