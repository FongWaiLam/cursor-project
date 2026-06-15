import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from config import load_config
from models.density_model import DensityModel
from sources.video_source import VideoSource
from zones.polygon_editor import PolygonEditor
from zones.zone_counter import ZoneCounter


def main() -> int:
    config = load_config()
    video_path = ROOT / "samples" / "synthetic_test.mp4"
    if not video_path.exists():
        raise FileNotFoundError(video_path)

    model = DensityModel(
        model_name=config["model_name"],
        model_weights=config["model_weights"],
    )
    source = VideoSource(str(video_path))
    counter = ZoneCounter()
    editor = PolygonEditor(config["zones_file"])
    editor.zones = [
        {
            "zone_id": "zone_1",
            "label": "Left",
            "polygon": [[0, 0], [source.width // 2, 0], [source.width // 2, source.height], [0, source.height]],
        },
        {
            "zone_id": "zone_2",
            "label": "Right",
            "polygon": [
                [source.width // 2, 0],
                [source.width, 0],
                [source.width, source.height],
                [source.width // 2, source.height],
            ],
        },
    ]
    processed = 0
    global_count = 0.0
    zone_counts: dict[str, float] = {}
    for frame in source.frames():
        density_map, global_count = model.predict(frame)
        zone_counts = counter.count_zones(density_map, editor.zones)
        processed += 1
        if processed >= 2:
            break

    source.release()
    print("headless_video_test_ok")
    print(f"frames={processed}")
    print(f"last_global={global_count:.2f}")
    print(f"last_zones={zone_counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
