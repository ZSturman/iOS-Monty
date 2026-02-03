# Monty Runner Compatibility Memo

**Project:** iOS LiDAR/RGBD "Monty Tester" Integration  
**Date:** February 2, 2026  
**Author:** Generated via tbp.monty research  

---

## Executive Summary

This memo documents how the iOS LiDAR/RGBD integration will plug into the existing tbp.monty runner infrastructure. The design extends the proven **Monty-Meets-World** architecture (existing iOS RGBD integration) while adding:

1. **6DoF pose tracking** via ARKit (addresses documented limitation)
2. **Deterministic episode replay** for reproducible experiments
3. **LiDAR depth** (rear camera) vs TrueDepth (front camera)

All execution flows through `python run.py experiment=<name>` with Hydra configs.

---

## 1. Integration Points in tbp.monty

### 1.1 New Environment Classes

**Location:** `src/tbp/monty/frameworks/environments/ios_lidar.py` (new file)

| Class | Base Class | Purpose |
|-------|------------|---------|
| `IOSLiDARReplayEnvironment` | `SaccadeOnImageEnvironment` | Deterministic replay from logged episodes |
| `IOSLiDARStreamEnvironment` | `SaccadeOnImageFromStreamEnvironment` | Real-time streaming from device |

**Why these base classes?**
- `SaccadeOnImageEnvironment` already handles 2D RGBD data with depth→3D transforms
- `SaccadeOnImageFromStreamEnvironment` provides file-watching for streamed data
- Both are used by the existing Monty-Meets-World iOS integration

**Key additions over base classes:**
1. **Pose integration:** Accept `world_camera` transform from ARKit 6DoF tracking
2. **LiDAR intrinsics:** iPhone 12+ rear LiDAR has different HFOV (~58°) than iPad front camera (54.201°)
3. **Episode protocol:** Structured episode format vs ad-hoc file naming

### 1.2 New Sensor Module

**Location:** `src/tbp/monty/frameworks/models/sensor_modules.py` (extend existing file)

| Class | Base Class | Purpose |
|-------|------------|---------|
| `IOSLiDARSensorModule` | `HabitatDistantPatchSM` | Extract features from iOS RGBD+pose data |

**Why extend HabitatDistantPatchSM?**
- Already implements feature extraction: `pose_vectors`, `principal_curvatures`, `hsv`, `rgba`
- Handles depth→3D coordinate transforms via `DepthTo3DLocations`
- Used by existing 2D image experiments

**Key adaptations:**
1. Use ARKit-provided `world_camera` transform instead of computing from simulator state
2. Handle LiDAR confidence masks (filter low-confidence depth values)
3. Adjust curvature computation for LiDAR noise characteristics

### 1.3 Environment Interface

**Location:** `src/tbp/monty/frameworks/environments/embodied_data.py` (extend existing)

| Class | Base Class | Purpose |
|-------|------------|---------|
| `IOSLiDAREnvironmentInterface` | `SaccadeOnImageEnvironmentInterface` | Episode/epoch management for iOS data |

**Responsibilities:**
- Load episode manifests from `$MONTY_DATA/ios_lidar_episodes/`
- Cycle through episodes across training epochs
- Provide motor system integration (for Phase 3 active perception)

---

## 2. Hydra Configuration

### 2.1 New Config Files

**Location:** `src/tbp/monty/conf/experiment/`

```
experiment/
├── ios_lidar_replay.yaml      # Deterministic replay
├── ios_lidar_live.yaml        # Real-time streaming
└── ios_lidar_active.yaml      # Phase 3: active perception loop
```

### 2.2 Config Structure: `ios_lidar_replay.yaml`

```yaml
defaults:
  - clear_base_sensor_module_configs
  - clear_base_learning_module_configs
  - clear_base_monty_configs

experiment:
  # Environment interface
  environment_interface_class: ${monty.class:tbp.monty.frameworks.environments.ios_lidar.IOSLiDAREnvironmentInterface}
  environment_interface_args:
    episodes_dir: ${path.expanduser:~/tbp/data/ios_lidar_episodes}
    episode_ids: null  # null = all episodes in directory
    env:
      _target_: tbp.monty.frameworks.environments.ios_lidar.IOSLiDARReplayEnvironment
      patch_size: 64
      hfov: 58.0  # iPhone LiDAR rear camera
      max_depth: 5.0
      use_pose: true  # Use ARKit 6DoF pose

  # Monty config
  monty_config:
    monty_class: ${monty.class:tbp.monty.frameworks.models.monty_base.MontyForGraphMatching}
    
    sensor_module_configs:
      - sensor_module_class: ${monty.class:tbp.monty.frameworks.models.sensor_modules.IOSLiDARSensorModule}
        sensor_module_args:
          sensor_module_id: patch
          features:
            - pose_vectors
            - principal_curvatures
            - hsv
          save_raw_obs: false

    learning_module_configs:
      - learning_module_class: ${monty.class:tbp.monty.frameworks.models.evidence_matching.EvidenceGraphLM}
        learning_module_args:
          # Standard LM config...

  # Logging
  logging_config:
    handlers:
      - handler_class: ${monty.class:tbp.monty.frameworks.logging.BasicCSVStatsHandler}
        handler_args:
          output_dir: ${path.expanduser:~/tbp/results/monty/ios_lidar}
```

### 2.3 Config Structure: `ios_lidar_live.yaml`

```yaml
defaults:
  - ios_lidar_replay  # Inherit base config

experiment:
  environment_interface_args:
    env:
      _target_: tbp.monty.frameworks.environments.ios_lidar.IOSLiDARStreamEnvironment
      stream_server_port: 8765
      stream_protocol: websocket  # or http_put for compatibility
      timeout_seconds: 300
```

### 2.4 Run Commands

```bash
# Replay a logged episode
python run.py experiment=ios_lidar_replay

# Replay specific episodes
python run.py experiment=ios_lidar_replay \
  experiment.environment_interface_args.episode_ids='["ep_001", "ep_002"]'

# Live streaming (start server, wait for iOS device)
python run.py experiment=ios_lidar_live

# Live with custom port
python run.py experiment=ios_lidar_live \
  experiment.environment_interface_args.env.stream_server_port=9000
```

---

## 3. Logging Strategy

### 3.1 Alignment with Monty Logging Expectations

Per [Logging and Analysis docs](https://thousandbrainsproject.readme.io/docs/logging-and-analysis), Monty uses:

| Log Level | Content | Our Usage |
|-----------|---------|-----------|
| `BASIC` | Episode-level stats (accuracy, steps, time) | Default for replay experiments |
| `DETAILED` | Per-step observations, actions, LM states | Enabled for debugging |
| `DEBUG` | Full state dumps, raw sensor data | Development only |

### 3.2 Custom Log Handlers

**Location:** `src/tbp/monty/frameworks/logging/ios_handlers.py` (new file)

```python
class IOSEpisodeHandler(MontyHandler):
    """Logs iOS-specific episode metadata alongside standard Monty logs."""
    
    def report_episode(self, **kwargs):
        # Standard Monty stats
        self.log_standard_stats(kwargs)
        
        # iOS-specific: pose trajectory, depth quality metrics
        self.log_pose_trajectory(kwargs.get('pose_history'))
        self.log_depth_quality(kwargs.get('depth_confidence_stats'))
```

### 3.3 Log Output Structure

```
~/tbp/results/monty/ios_lidar/
├── run_2026-02-02_14-30-00/
│   ├── stats.csv              # Standard Monty episode stats
│   ├── detailed_logs/         # Per-step logs (if DETAILED level)
│   │   ├── episode_001/
│   │   │   ├── step_000.json
│   │   │   └── ...
│   ├── ios_metadata/          # iOS-specific logs
│   │   ├── pose_trajectories.json
│   │   └── depth_quality.csv
│   └── config.yaml            # Hydra config snapshot
```

### 3.4 Episode Log Format (for replay)

Stored under `$MONTY_DATA/ios_lidar_episodes/<episode_id>/`:

```
episode_001/
├── manifest.json              # Episode metadata
├── frames/
│   ├── 000000.frame           # Protobuf Frame message
│   ├── 000001.frame
│   └── ...
└── rgb_preview/               # Optional: PNG previews for debugging
    ├── 000000.png
    └── ...
```

---

## 4. Data Flow

### 4.1 Replay Mode

```
Episode Log (disk)
    ↓
IOSLiDARReplayEnvironment.step()
    ↓
Load Frame → Extract (RGB, depth, pose, intrinsics)
    ↓
Build Observations dict:
  - rgba: RGB image
  - depth: LiDAR depth map
  - world_camera: ARKit 6DoF transform  ← NEW
  - semantic_3d: computed from depth + intrinsics
    ↓
IOSLiDARSensorModule.step(observations)
    ↓
Extract features → CMP State
    ↓
Learning Module → Hypothesis update
    ↓
MontyHandler.report_episode() → Logs
```

### 4.2 Live Streaming Mode

```
iOS Device
    ↓ WebSocket
Streaming Server (port 8765)
    ↓ Write to $MONTY_DATA/ios_stream/
IOSLiDARStreamEnvironment (file watcher)
    ↓
[Same as replay from here]
```

### 4.3 Phase 3: Active Perception Loop

```
iOS Device ←──────────────────────────────────┐
    ↓ WebSocket (frames)                      │
Streaming Server                              │
    ↓                                         │
IOSLiDARStreamEnvironment                     │
    ↓                                         │
Monty Learning Module                         │
    ↓                                         │
Policy: compute_next_action()                 │
    ↓                                         │
NextActionGuidance ───────────────────────────┘
  (suggested movement, hypothesis confidence)
```

---

## 5. Addressing Benchmark Limitations

Per [Benchmark Experiments docs](https://thousandbrainsproject.readme.io/docs/benchmark-experiments):

> "One key limitation is that we cannot track the movement of the iPad through space"

**Our solution:**

| Limitation | Solution |
|------------|----------|
| No device motion tracking | ARKit 6DoF pose (position + orientation) streamed per frame |
| Pose integrated into `world_camera` | Standard Monty observation field, used by existing transforms |
| Enables true active perception | Device movement updates `world_camera`, LM can reason about exploration |

---

## 6. File Placement Summary

| Component | Location | Convention Source |
|-----------|----------|-------------------|
| `IOSLiDARReplayEnvironment` | `src/tbp/monty/frameworks/environments/ios_lidar.py` | Alongside `two_d_data.py` |
| `IOSLiDARStreamEnvironment` | `src/tbp/monty/frameworks/environments/ios_lidar.py` | Same file |
| `IOSLiDAREnvironmentInterface` | `src/tbp/monty/frameworks/environments/ios_lidar.py` | Same file |
| `IOSLiDARSensorModule` | `src/tbp/monty/frameworks/models/sensor_modules.py` | Extend existing |
| `ios_lidar_replay.yaml` | `src/tbp/monty/conf/experiment/ios_lidar_replay.yaml` | Standard location |
| `ios_lidar_live.yaml` | `src/tbp/monty/conf/experiment/ios_lidar_live.yaml` | Standard location |
| `IOSEpisodeHandler` | `src/tbp/monty/frameworks/logging/ios_handlers.py` | Alongside other handlers |
| iOS App | Separate repo: `ios-monty-tester/` | Matches `monty_lab` precedent |
| Episode schema | `ios-monty-tester/schema/` | With iOS app |

---

## 7. Validation Plan

### 7.1 Unit Tests

```
tests/unit/
├── test_ios_lidar_environment.py
├── test_ios_lidar_sensor_module.py
└── test_episode_schema.py
```

### 7.2 Integration Tests

```bash
# Test replay with sample episode
python run.py experiment=ios_lidar_replay \
  experiment.environment_interface_args.episode_ids='["test_episode"]'

# Verify logs match expected format
python -m tbp.monty.tools.verify_logs ~/tbp/results/monty/ios_lidar/
```

### 7.3 Benchmark Alignment

Run same evaluation protocol as Monty-Meets-World benchmarks:
- Standard lighting conditions
- Various object distances
- With/without device motion

---

## 8. Decision Log

| Decision | Rationale | Runner Compatibility |
|----------|-----------|---------------------|
| Extend `SaccadeOnImageEnvironment` | Reuse proven RGBD handling | ✓ Same observation format |
| WebSocket for live streaming | Lower latency than HTTP PUT | ✓ Environment abstraction unchanged |
| Protobuf for episode schema | Type safety, cross-platform | ✓ Internal to environment |
| Separate repo for iOS app | Matches `monty_lab` precedent | ✓ Monty-side changes are PRs to tbp.monty |
| Add `world_camera` from ARKit | Addresses pose tracking limitation | ✓ Field already exists in Observations |

---

## Appendix A: References

- [tbp.monty repository](https://github.com/thousandbrainsproject/tbp.monty)
- [Code Base Structure](https://thousandbrainsproject.readme.io/docs/code-base-structure)
- [Running Your First Experiment](https://thousandbrainsproject.readme.io/docs/running-your-first-experiment)
- [Running Benchmarks](https://thousandbrainsproject.readme.io/docs/running-benchmarks)
- [Logging and Analysis](https://thousandbrainsproject.readme.io/docs/logging-and-analysis)
- [Benchmark Experiments](https://thousandbrainsproject.readme.io/docs/benchmark-experiments)
- [Monty-Meets-World (existing iOS integration)](https://github.com/thousandbrainsproject/monty_lab/tree/main/monty_meets_world)
