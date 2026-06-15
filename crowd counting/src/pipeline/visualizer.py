import cv2
import numpy as np


class Visualizer:
    def __init__(self, show_density_overlay: bool = True, overlay_alpha: float = 0.45):
        self.show_density_overlay = show_density_overlay
        self.overlay_alpha = overlay_alpha

    def render(
        self,
        frame: np.ndarray,
        density_map: np.ndarray,
        zones: list[dict],
        smoothed_global: float,
        smoothed_zone_counts: dict[str, float],
        fps: float,
        paused: bool,
        draft_points: list[tuple[int, int]] | None = None,
        seconds_until_update: float = 0.0,
        inference_interval: float = 5.0,
        is_computing: bool = False,
    ) -> np.ndarray:
        output = frame.copy()

        if self.show_density_overlay and density_map is not None:
            normalized = density_map - density_map.min()
            max_value = normalized.max()
            if max_value > 0:
                normalized = normalized / max_value
            heatmap = cv2.applyColorMap((normalized * 255).astype(np.uint8), cv2.COLORMAP_JET)
            output = cv2.addWeighted(output, 1.0 - self.overlay_alpha, heatmap, self.overlay_alpha, 0)

        for index, zone in enumerate(zones, start=1):
            polygon = np.array(zone["polygon"], dtype=np.int32)
            zone_id = zone["zone_id"]
            label = zone.get("label", zone_id)
            count = smoothed_zone_counts.get(zone_id, 0.0)
            color = (0, 220, 0)
            cv2.polylines(output, [polygon], isClosed=True, color=color, thickness=2)
            anchor = tuple(polygon[0])
            text = f"{label}: {int(round(count))}"
            cv2.putText(
                output,
                text,
                (anchor[0], max(20, anchor[1] - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                2,
                cv2.LINE_AA,
            )

        if draft_points:
            for point in draft_points:
                cv2.circle(output, point, 4, (0, 255, 255), -1)
            if len(draft_points) >= 2:
                cv2.polylines(
                    output,
                    [np.array(draft_points, dtype=np.int32)],
                    isClosed=False,
                    color=(0, 255, 255),
                    thickness=2,
                )

        status = "PAUSED (recounting frame)" if paused and is_computing else ("PAUSED" if paused else "RUNNING")
        if is_computing:
            next_update = (
                "calculating paused frame..."
                if paused
                else "calculating... (showing previous result)"
            )
        elif paused:
            next_update = "paused — press r to recount"
        elif seconds_until_update <= 0.05:
            next_update = "now"
        else:
            next_update = f"{seconds_until_update:.1f}s"
        hud_lines = [
            f"Global: {int(round(smoothed_global))}",
            f"Next update: {next_update} (every {inference_interval:.0f}s)",
            f"Display FPS: {fps:.1f} | Status: {status}",
            "LMB: add point | RMB/Enter: close zone | d: delete | c: clear",
            "s: save | l: load | p: pause | r: recount now | q: quit",
        ]
        for line_index, line in enumerate(hud_lines):
            cv2.putText(
                output,
                line,
                (10, 24 + line_index * 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
        return output
