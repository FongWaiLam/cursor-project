# Zone-Based Crowd Density Counting

Estimate crowd density per polygon zone from a webcam, IP camera, or video file using pretrained density-map models (CSRNet, DM-Count, SFANet via [LWCC](https://github.com/tersekmatija/lwcc)).

## Requirements

### System

- Python 3.10+
- NVIDIA GPU recommended (CUDA); CPU works but each inference pass is slow
- Input: USB/built-in webcam, RTSP/HTTP IP camera, or `.mp4` test video
- Best accuracy with top-down / surveillance-style footage

### Design (performance)

The app **must not** run AI inference on every video frame. That blocks the display loop and makes playback appear frozen (especially on CPU, where one inference can take 1–3+ seconds).

| Concern | Requirement |
|---------|-------------|
| Video playback | Display frames at normal speed (file) or in real time (live camera), **even while inference is running** |
| Count updates | Run the density model on a fixed **interval** (default **5 seconds**), not per frame |
| Non-blocking inference | Calculation runs in a **background thread**; the UI keeps showing the **previous** heatmap and counts until the new result is ready |
| Live cameras | Support webcam index (`0`, `1`, …) and network streams (`rtsp://`, `http://`) |
| HUD | Show time until next update, or `calculating...` while a recount is in progress |
| Manual refresh | Press `r` to recount; **pause (`p`) auto-recounts** the frozen frame for verification |

Configure the interval in [`config.yaml`](config.yaml):

```yaml
inference_interval_seconds: 5
```

Or override from the CLI: `python src/main.py --interval 5`

## Setup

```bash
cd "crowd counting"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

On first run, LWCC downloads pretrained weights automatically.

## Usage

**Default webcam (camera index 0):**

```bash
python src/main.py
```

**Video file:**

```bash
python src/main.py --source samples/gettyimages-478372430-640_adpp.mp4
```

**Live IP camera (RTSP):**

```bash
python src/main.py --source "rtsp://username:password@192.168.1.100:554/stream1"
```

**Second USB webcam:**

```bash
python src/main.py --source 1
``` 

Swap model weights for denser crowds:

```bash
python src/main.py --model DM-Count --weights SHA
```

## Live camera setup

| Source | `config.yaml` or `--source` |
|--------|----------------------------|
| Built-in / USB webcam | `0` (or `1`, `2` for additional cameras) |
| RTSP IP camera | `rtsp://user:pass@IP:554/path` |
| HTTP stream | `http://IP:port/video` |

Edit [`config.yaml`](config.yaml):

```yaml
source: 0
# source: "rtsp://username:password@192.168.1.100:554/stream1"
inference_interval_seconds: 5
```

Or pass `--source` on the command line to override without editing the file.

**Tips for IP cameras:**

- Use the RTSP URL from your camera manual or NVR settings.
- Special characters in passwords may need URL encoding (e.g. `@` → `%40`).
- Live sources use a minimal capture buffer to reduce stream lag.

## Controls

| Input | Action |
|-------|--------|
| Left-click | Add polygon vertex |
| Right-click / Enter | Close current polygon (min 3 points) |
| `d` | Delete last zone |
| `c` | Clear all zones |
| `s` | Save zones to `zones.json` |
| `l` | Load zones from `zones.json` |
| `p` | Pause / resume video (auto-recounts the frozen frame on pause) |
| `r` | Recount while paused (or queue recount if one is already running) |
| `q` | Quit |

## Configuration

Full [`config.yaml`](config.yaml) reference:

```yaml
source: 0
model_name: DM-Count
model_weights: SHB
inference_interval_seconds: 5
show_density_overlay: true
zones_file: zones.json
```

| Key | Description |
|-----|-------------|
| `source` | Webcam index, RTSP/HTTP URL, or path to a video file |
| `inference_interval_seconds` | Seconds between crowd-count updates (default `5`) |
| `model_name` | LWCC model: `DM-Count`, `CSRNet`, `SFANet`, `Bay` |
| `model_weights` | `SHB` (moderate crowds), `SHA` (dense), or `QNRF` |
| `show_density_overlay` | Blend density heatmap over the video |
| `zones_file` | JSON file for saved polygon zones |

## How it works

```mermaid
flowchart LR
  subgraph display [Main thread - every frame]
    ReadFrame[Read frame]
    ShowUI[Draw video + previous counts]
  end
  subgraph infer [Background thread - every 5s]
    Snapshot[Snapshot current frame]
    Model[Density model]
    ZoneCount[Sum density per zone]
  end
  ReadFrame --> ShowUI
  Snapshot --> Model --> ZoneCount
  ZoneCount -.->|swap in when done| ShowUI
```

1. The **main thread** reads and shows frames continuously at video FPS (or live rate).
2. Every **N seconds** (`inference_interval_seconds`), a background thread snapshots the current frame and runs the model **without blocking playback**.
3. While calculating, the HUD and heatmap from the **last completed** result stay visible.
4. The model outputs a heatmap; the global count is the sum of all density values.
5. For each polygon zone, density is summed only inside the mask (`cv2.fillPoly`).
6. Results stay on screen until the next interval completes.

Overlapping zones will double-count people in the shared area.

## Test footage tips

Record a short top-down clip (phone above a busy area) and place it in `samples/`. Eye-level webcam footage may produce less reliable counts because these models are trained on overhead crowd imagery.

## Project layout

```
src/
  main.py
  config.py
  models/density_model.py
  sources/video_source.py
  pipeline/visualizer.py
  zones/polygon_editor.py
  zones/zone_counter.py
```

See also [`zone_density_counting.plan.md`](zone_density_counting.plan.md) for the full design document.
