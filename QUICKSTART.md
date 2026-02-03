# iOS LiDAR Monty Integration - Quickstart Guide

This guide covers how to run Monty experiments with iOS LiDAR/RGBD data.

## Prerequisites

1. **tbp.monty** repository cloned and set up
2. Python 3.10+ with required dependencies
3. For live streaming: iOS device with LiDAR (iPhone 12 Pro+, iPad Pro 2020+)
4. For replay: Pre-recorded episodes in `$MONTY_DATA/ios_lidar_episodes/`

## Installation

### 1. Install iOS integration module

Copy the integration files to your tbp.monty installation:

```bash
# From this repository
cp -r monty_integration/src/tbp/monty/frameworks/environments/ios_lidar.py \
      /path/to/tbp.monty/src/tbp/monty/frameworks/environments/

cp -r monty_integration/src/tbp/monty/frameworks/models/ios_sensor_modules.py \
      /path/to/tbp.monty/src/tbp/monty/frameworks/models/

cp -r monty_integration/src/tbp/monty/frameworks/environment_utils/ios_stream_server.py \
      /path/to/tbp.monty/src/tbp/monty/frameworks/environment_utils/

cp -r monty_integration/src/tbp/monty/conf/experiment/ios_lidar_*.yaml \
      /path/to/tbp.monty/src/tbp/monty/conf/experiment/
```

### 2. Install additional dependencies

```bash
pip install websockets
pip install protobuf  # Optional, for protobuf schema
```

### 3. Build iOS app (optional, for live capture)

```bash
cd ios_app/MontyTester
open MontyTester.xcodeproj  # Or use swift build
```

---

## Running Experiments

### Mode 1: Deterministic Replay

Replay pre-recorded episodes through Monty.

#### Prepare episodes

Episodes should be in `$MONTY_DATA/ios_lidar_episodes/` (default: `~/tbp/data/ios_lidar_episodes/`):

```
ios_lidar_episodes/
├── episode_001/
│   ├── manifest.json
│   ├── frames/
│   │   ├── 000000.pb   # Or .jpg + .depth + .pose
│   │   ├── 000001.pb
│   │   └── ...
│   └── rgb_preview/    # Optional
└── episode_002/
    └── ...
```

#### Run replay experiment

```bash
cd /path/to/tbp.monty

# Run with all episodes in directory
python run.py experiment=ios_lidar_replay

# Run with specific episodes
python run.py experiment=ios_lidar_replay \
  experiment.environment_interface_args.episode_ids='["episode_001", "episode_002"]'

# With custom data directory
MONTY_DATA=/path/to/data python run.py experiment=ios_lidar_replay

# With detailed logging
python run.py experiment=ios_lidar_replay \
  experiment.logging_config.handlers.0.handler_args.log_level=DETAILED
```

#### Output logs

Logs appear in `$MONTY_LOGS/ios_lidar/` (default: `~/tbp/results/monty/ios_lidar/`):

```
ios_lidar/
├── run_2026-02-02_14-30-00/
│   ├── stats.csv          # Episode-level statistics
│   ├── config.yaml        # Hydra config snapshot
│   └── detailed_logs/     # Per-step logs (if enabled)
```

---

### Mode 2: Live Streaming

Stream frames in real-time from iOS device to Monty.

#### Step 1: Start the streaming server

```bash
# Terminal 1: Start server
python -m tbp.monty.frameworks.environment_utils.ios_stream_server

# With custom port
python -m tbp.monty.frameworks.environment_utils.ios_stream_server --port 9000

# Verbose logging
python -m tbp.monty.frameworks.environment_utils.ios_stream_server -v
```

Server output:
```
2026-02-02 14:30:00 [INFO] ios_stream_server: WebSocket server started on ws://0.0.0.0:8765
2026-02-02 14:30:00 [INFO] ios_stream_server: HTTP fallback server started on http://0.0.0.0:8766
2026-02-02 14:30:00 [INFO] ios_stream_server: Data directory: /Users/you/tbp/data/ios_stream
```

#### Step 2: Start Monty with live environment

```bash
# Terminal 2: Start Monty
python run.py experiment=ios_lidar_live
```

Monty will wait for frames from the streaming server.

#### Step 3: Connect iOS app

1. Open MontyTester app on iOS device
2. Go to Settings → Enter server address (e.g., `ws://192.168.1.100:8765`)
3. Tap "Connect"
4. Switch to "Stream" mode (toggle at bottom)
5. Tap record button to start streaming

#### Output

- Real-time stats printed to console
- Episodes saved to `$MONTY_DATA/ios_stream/archive/`
- Logs in `$MONTY_LOGS/ios_lidar_live/`

---

## Configuration Options

### Environment options

| Option | Default | Description |
|--------|---------|-------------|
| `patch_size` | 64 | Observation patch size in pixels |
| `hfov` | 58.0 | Horizontal field of view (degrees) |
| `max_depth` | 5.0 | Maximum valid depth (meters) |
| `min_depth` | 0.1 | Minimum valid depth (meters) |
| `use_pose` | true | Use ARKit 6DoF pose data |
| `confidence_threshold` | 1 | Minimum depth confidence (0-2) |

### Sensor module options

| Option | Default | Description |
|--------|---------|-------------|
| `features` | `[pose_vectors, principal_curvatures, hsv]` | Features to extract |
| `save_raw_obs` | false | Save raw observations for debugging |

### Override via command line

```bash
python run.py experiment=ios_lidar_replay \
  experiment.environment_interface_args.env.patch_size=128 \
  experiment.environment_interface_args.env.max_depth=3.0 \
  experiment.monty_config.sensor_module_configs.0.sensor_module_args.features='[pose_vectors,hsv]'
```

---

## Troubleshooting

### "No episodes found"

Check that episodes exist in the correct directory:
```bash
ls -la ~/tbp/data/ios_lidar_episodes/
```

Each episode needs a `manifest.json` file.

### "Waiting for frames..." (streaming)

1. Verify server is running: `curl http://localhost:8766/health`
2. Check iOS app is connected (green indicator)
3. Verify network connectivity between device and server
4. Check firewall allows port 8765

### "ModuleNotFoundError: tbp.monty.frameworks.environments.ios_lidar"

The integration files weren't copied to the correct location. Re-run the installation steps.

### Poor tracking quality

- Ensure good lighting
- Move device slowly
- Keep objects in frame
- Check that ARKit tracking state is "Normal" (green indicator in app)

### Out of memory

Reduce `patch_size` or `max_depth`:
```bash
python run.py experiment=ios_lidar_replay \
  experiment.environment_interface_args.env.patch_size=32
```

---

## Sample Episode Format

### manifest.json

```json
{
  "episode_id": "ep_2026-02-02_143000_abc123",
  "schema_version": 1,
  "device": {
    "model": "iPhone14,2",
    "os_version": "17.2",
    "has_lidar": true
  },
  "capture": {
    "camera": "back",
    "resolution": [1920, 1440],
    "depth_resolution": [256, 192],
    "target_fps": 30
  },
  "frames": {
    "count": 450,
    "first_timestamp_ms": 1706889000000,
    "duration_seconds": 15.0
  },
  "stats": {
    "actual_fps": 29.8,
    "avg_depth_confidence": 1.85
  }
}
```

### Frame files

For protobuf format: `frames/000000.pb` (see `schema/episode.proto`)

For legacy format:
- `frames/000000.jpg` - RGB image
- `frames/000000.depth` - Depth as float32 binary
- `frames/000000.pose` - JSON with transform matrix

---

## Next Steps

- **Phase 3**: Active perception with guidance overlay
- **Benchmarking**: Compare with Monty-Meets-World results
- **Training**: Learn object models from iOS data

See [MONTY_RUNNER_COMPATIBILITY_MEMO.md](docs/MONTY_RUNNER_COMPATIBILITY_MEMO.md) for architecture details.
