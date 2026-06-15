import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from models.density_model import DensityModel
from pipeline.smoother import TemporalSmoother
from zones.zone_counter import ZoneCounter


def make_test_frame(width: int = 640, height: int = 480) -> np.ndarray:
    frame = np.full((height, width, 3), 180, dtype=np.uint8)
    rng = np.random.default_rng(42)
    for _ in range(80):
        x = int(rng.integers(40, width - 40))
        y = int(rng.integers(40, height - 40))
        radius = int(rng.integers(8, 16))
        color = tuple(int(v) for v in rng.integers(20, 120, size=3))
        cv2.circle(frame, (x, y), radius, color, -1)
    return frame


def main() -> int:
    frame = make_test_frame()
    model = DensityModel(model_name="DM-Count", model_weights="SHB")
    density_map, global_count = model.predict(frame)
    assert density_map.shape == frame.shape[:2], density_map.shape
    assert global_count >= 0, global_count

    zones = [
        {
            "zone_id": "zone_1",
            "label": "Left",
            "polygon": [[0, 0], [320, 0], [320, 480], [0, 480]],
        },
        {
            "zone_id": "zone_2",
            "label": "Right",
            "polygon": [[320, 0], [640, 0], [640, 480], [320, 480]],
        },
    ]
    counter = ZoneCounter()
    zone_counts = counter.count_zones(density_map, zones)
    assert set(zone_counts) == {"zone_1", "zone_2"}

    smoother = TemporalSmoother(window_frames=5)
    for _ in range(5):
        smoothed_global, smoothed_zones = smoother.update(global_count, zone_counts)
    assert smoothed_global >= 0
    assert len(smoothed_zones) == 2

    samples_dir = ROOT / "samples"
    samples_dir.mkdir(exist_ok=True)
    video_path = samples_dir / "synthetic_test.mp4"
    writer = cv2.VideoWriter(
        str(video_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        10,
        (frame.shape[1], frame.shape[0]),
    )
    for seed in range(30):
        writer.write(make_test_frame())
    writer.release()

    print("smoke_test_ok")
    print(f"global_count={global_count:.2f}")
    print(f"zone_counts={zone_counts}")
    print(f"smoothed_global={smoothed_global:.2f}")
    print(f"video={video_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
