---
name: Zone Density Counting
overview: Python app for per-zone crowd counts from webcam, IP camera, or video using LWCC density-map models, polygon ROI masking, interval-based inference (default 5s), and a local OpenCV UI with decoupled display and counting loops.
todos:
  - id: scaffold
    content: Create requirements.txt, config.yaml, README, and src/ folder layout
    status: completed
  - id: density-model
    content: Implement LWCC-based density_model.py with CUDA/CPU auto-detect
    status: completed
  - id: video-viz
    content: Build video_source.py + visualizer.py for live loop and heatmap overlay
    status: completed
  - id: zone-logic
    content: Implement polygon_editor.py + zone_counter.py with mask-based per-zone sums
    status: completed
  - id: smoothing-main
    content: Add temporal smoother and wire main.py CLI with keyboard controls
    status: completed
  - id: manual-test
    content: Validate on webcam + sample俯拍 video; tune default model weights in config
    status: completed
  - id: interval-inference
    content: Decouple display from inference; add inference_interval_seconds (default 5s) and live camera support
    status: completed
isProject: false
---

# Zone-Based Crowd Density Counting (Density Map)

## Context

Greenfield Python project in [`crowd counting`](c:\Users\fwlam\Documents\cursor-project\crowd counting).

- **Detection approach:** density-map estimation (CSRNet family), not per-head bounding boxes
- **Scope v1:** local OpenCV UI only (no backend, MQTT, or alerts)
- **Inputs:** USB webcam, RTSP/HTTP IP camera, or video file

Zone counting works by integrating the density heatmap inside each polygon ROI mask.

## Performance requirements

Running inference on every frame blocks the UI loop. On CPU, one DM-Count pass can take 1–3+ seconds, making video appear frozen.

| Requirement | Implementation |
|-------------|----------------|
| Smooth video playback | Main thread reads and renders frames continuously, including while inference runs |
| Non-blocking inference | `InferenceWorker` runs `predict()` in a background thread; UI shows **previous** results until the new ones are ready |
| Periodic counting | `inference_interval_seconds` (default **5**) — snapshot current frame at most once per interval |
| Live camera support | `VideoSource` accepts webcam index (`0`, `1`, …), `rtsp://`, `http://` URLs; minimal buffer for live streams |
| File playback timing | Sleep to match source FPS so `.mp4` plays at normal speed |
| Manual recount | `r` key queues a recount when the worker is idle |
| HUD feedback | Countdown to next update, or `calculating...` while a background job is running |

```mermaid
flowchart LR
  subgraph display [DisplayLoop_EveryFrame]
    ReadFrame[ReadFrame]
    ShowUI[DrawVideo_and_LastCounts]
  end
  subgraph infer [BackgroundThread_Every5s]
    Snapshot[SnapshotCurrentFrame]
    Preprocess[Resize_Normalize]
    Model[DensityModel]
    DensityMap[DensityMap]
    ZoneSum[SumPerZone]
  end
  ReadFrame --> ShowUI
  Snapshot --> Preprocess --> Model --> DensityMap --> ZoneSum
  ZoneSum -.->|swap when done| ShowUI
```

## Architecture

### Recommended stack

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Model wrapper | [LWCC](https://github.com/tersekmatija/lwcc) | Pretrained CSRNet / DM-Count / SFANet; inference-only |
| Default weights | `DM-Count` + `SHB` | Moderate crowds; use `SHA` for very dense scenes |
| Video I/O | OpenCV `VideoCapture` | Webcam, RTSP, HTTP, or file path |
| ROI | `cv2.fillPoly` + numpy mask | Integrate density inside polygon |
| Update cadence | Wall-clock interval (5 s default) | Keeps UI responsive on CPU |
| Config | `config.yaml` | Source, model, interval, overlay, zones file |

**GPU:** CUDA speeds up each inference pass; CPU is acceptable because inference is infrequent.

### Important limitation

Density models are trained on overhead / surveillance-style imagery. Accuracy is best with angled or top-down footage. Eye-level webcam video may under/over-count.

---

## Project layout

```
crowd counting/
  requirements.txt
  README.md
  config.yaml
  zone_density_counting.plan.md
  src/
    main.py                 # CLI entrypoint; decoupled display + inference loops
    config.py
    sources/
      video_source.py       # webcam / RTSP / file; is_live_source helper
    models/
      density_model.py      # LWCC load + in-memory predict
    zones/
      polygon_editor.py
      zone_counter.py
    pipeline/
      inference_worker.py   # background-thread inference; non-blocking
      visualizer.py         # heatmap overlay + HUD with next-update countdown
  samples/
  zones.json
```

Run as `python src/main.py`.

---

## Core algorithms

### 1. Frame → density map (on interval only)

- Load model once at startup via LWCC.
- Every `inference_interval_seconds`, take the **current** displayed frame.
- BGR → RGB tensor → `model(tensor)` → 2D density array.
- Resize density map to frame resolution; preserve total density mass after resize.

### 2. Zone count from density

```python
mask = np.zeros((H, W), dtype=np.float32)
cv2.fillPoly(mask, [np.array(P, dtype=np.int32)], 1.0)
zone_count = float((density_map * mask).sum())
```

- Multiple zones supported; overlapping zones double-count shared pixels.

### 3. Interactive polygon UI (OpenCV)

| Key / action | Behavior |
|--------------|----------|
| Left-click | Add polygon vertex |
| Right-click or `Enter` | Close current polygon (min 3 vertices) |
| `d` | Delete last zone |
| `c` | Clear all zones |
| `s` | Save zones to `zones.json` |
| `l` | Load saved zones |
| `p` | Pause / resume video (auto-recounts frozen frame on pause) |
| `r` | Recount while paused |
| `q` | Quit |

### 4. Display vs inference loops

- **Main thread (every frame):** read frame → render with **last completed** density map and counts → `waitKey(1)` → pace file playback to FPS.
- **Background thread (every N seconds):** `InferenceWorker.try_start()` snapshots the current frame and runs the model without blocking the main thread. When finished, results are swapped in under a lock.
- **While calculating:** HUD shows `calculating...`; heatmap and counts remain from the previous run.

---

## Configuration

[`config.yaml`](config.yaml):

```yaml
source: 0                              # webcam index, RTSP URL, or .mp4 path
model_name: DM-Count
model_weights: SHB
inference_interval_seconds: 5
show_density_overlay: true
zones_file: zones.json
```

CLI overrides: `--source`, `--model`, `--weights`, `--interval`.

### Live camera examples

| Source type | Example |
|-------------|---------|
| Webcam | `source: 0` or `--source 0` |
| Second camera | `source: 1` |
| RTSP IP camera | `source: "rtsp://user:pass@192.168.1.100:554/stream1"` |

---

## Implementation status

| Phase | Status |
|-------|--------|
| Scaffold + density model | Done |
| Video loop + visualization | Done |
| Zone editor + per-zone counting | Done |
| CLI + config | Done |
| Interval-based inference + live camera | Done |

---

## Testing plan

1. **Smoke test:** `python src/main.py --source 0` opens window without crash.
2. **File test:** run on `.mp4`; video plays at normal speed; counts update every 5 s.
3. **Zone test:** polygon over half the frame → zone count lower than global count.
4. **Interval test:** HUD countdown reaches 0 and counts refresh; `r` forces immediate update.
5. **Live camera test:** webcam or RTSP stream displays in real time with periodic counts.
6. **Model swap:** compare `CSRNet` vs `DM-Count` on same clip.

---

## Future extensions (out of scope)

- Threshold alerts (Telegram / Line)
- REST or MQTT metadata export
- ONNX export + edge deployment (Jetson, Raspberry Pi)
- Fine-tuning on custom dataset
- Head-detection YOLO for per-person boxes or eye-level cameras
- Optional inference queue (multiple pending snapshots)

---

## Success criteria

- [x] Run locally on webcam or video file (GPU optional; CPU viable with interval inference)
- [x] Draw 1+ polygon zones interactively and see per-zone counts
- [x] Density heatmap overlay visible
- [x] Counts update on a configurable interval (default 5 s), not every frame
- [x] Video plays at normal speed while counts update periodically
- [x] Live camera (webcam / RTSP) supported
- [x] Zones persist to disk and reload on next run
