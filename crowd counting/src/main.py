import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import load_config
from models.density_model import DensityModel
from pipeline.inference_worker import InferenceWorker
from pipeline.visualizer import Visualizer
from sources.video_source import VideoSource
from zones.polygon_editor import PolygonEditor
from zones.zone_counter import ZoneCounter

WINDOW_NAME = "Zone Crowd Density"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Zone-based crowd density counting")
    parser.add_argument("--config", type=str, default=None, help="Path to config.yaml")
    parser.add_argument("--source", type=str, default=None, help="Webcam index, RTSP URL, or video file path")
    parser.add_argument("--model", type=str, default=None, help="LWCC model name")
    parser.add_argument("--weights", type=str, default=None, help="LWCC model weights (SHA, SHB, QNRF)")
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Seconds between crowd-count updates (default: from config, usually 5)",
    )
    return parser.parse_args()


def resolve_source(source_value) -> int | str:
    if isinstance(source_value, int):
        return source_value
    if isinstance(source_value, str) and source_value.isdigit():
        return int(source_value)
    return str(source_value)


def main() -> int:
    args = parse_args()
    config_path = Path(args.config) if args.config else None
    config = load_config(config_path)

    source = resolve_source(args.source if args.source is not None else config["source"])
    model_name = args.model or config["model_name"]
    model_weights = args.weights or config["model_weights"]
    inference_interval = float(
        args.interval if args.interval is not None else config.get("inference_interval_seconds", 5)
    )
    show_density_overlay = bool(config.get("show_density_overlay", True))
    zones_file = config["zones_file"]

    print(f"Loading model {model_name} ({model_weights})...")
    density_model = DensityModel(model_name=model_name, model_weights=model_weights)
    video_source = VideoSource(source)
    zone_counter = ZoneCounter()
    polygon_editor = PolygonEditor(zones_file)
    visualizer = Visualizer(show_density_overlay=show_density_overlay)
    inference_worker = InferenceWorker(density_model, zone_counter, inference_interval)

    source_label = "live camera" if video_source.is_live else "video file"
    print(f"Source: {source} ({source_label})")
    print(f"Count updates every {inference_interval:.1f}s (video keeps playing during calculation)")

    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
    cv2.setMouseCallback(WINDOW_NAME, polygon_editor.on_mouse)

    paused = False
    last_frame_time = time.perf_counter()
    display_fps = 0.0
    inference_pending = True
    frame_duration = 1.0 / video_source.fps
    running = True

    while running:
        loop_start = time.perf_counter()

        if not paused:
            frame = video_source.read()
            if frame is None:
                if video_source.is_file():
                    video_source.release()
                    video_source = VideoSource(source)
                    continue
                break
            last_frame = frame
        else:
            frame = last_frame if "last_frame" in locals() else np.zeros((480, 640, 3), dtype=np.uint8)

        density_map, display_global, display_zone_counts, is_computing, last_inference_time = (
            inference_worker.get_display_state()
        )

        now = time.perf_counter()
        if not is_computing:
            due_by_interval = not paused and (
                last_inference_time == 0.0 or (now - last_inference_time) >= inference_interval
            )
            if inference_pending or due_by_interval:
                started = inference_worker.try_start(
                    last_frame,
                    polygon_editor.zones,
                    force=inference_pending or last_inference_time == 0.0,
                )
                if started:
                    inference_pending = False
                    is_computing = True

        if is_computing:
            seconds_until_update = -1.0
        elif last_inference_time > 0:
            seconds_until_update = max(0.0, inference_interval - (now - last_inference_time))
        else:
            seconds_until_update = 0.0

        if density_map is None:
            density_map = np.zeros(frame.shape[:2], dtype=np.float32)

        rendered = visualizer.render(
            frame=frame,
            density_map=density_map,
            zones=polygon_editor.zones,
            smoothed_global=display_global,
            smoothed_zone_counts=display_zone_counts,
            fps=display_fps,
            paused=paused,
            draft_points=polygon_editor.draft_points,
            seconds_until_update=seconds_until_update,
            inference_interval=inference_interval,
            is_computing=is_computing,
        )
        cv2.imshow(WINDOW_NAME, rendered)

        frame_elapsed = time.perf_counter() - last_frame_time
        if frame_elapsed > 0:
            display_fps = 0.9 * display_fps + 0.1 * (1.0 / frame_elapsed)
        last_frame_time = time.perf_counter()

        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            running = False
        elif key == ord("p"):
            paused = not paused
            if paused and "last_frame" in locals():
                inference_pending = True
                print("Paused — recounting on current frame...")
        elif key == ord("r"):
            inference_pending = True
        elif key == ord("d"):
            polygon_editor.delete_last_zone()
            inference_pending = True
        elif key == ord("c"):
            polygon_editor.clear_zones()
            inference_pending = True
        elif key in (ord("s"),):
            polygon_editor.save()
            print(f"Saved zones to {zones_file}")
        elif key == ord("l"):
            polygon_editor.load()
            inference_pending = True
            print(f"Loaded zones from {zones_file}")
        elif key in (13, 10):
            if polygon_editor.close_polygon():
                inference_pending = True

        if not paused and video_source.is_file():
            loop_elapsed = time.perf_counter() - loop_start
            sleep_time = frame_duration - loop_elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    video_source.release()
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
