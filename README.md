# iOS LiDAR Monty Integration

Integration of iOS LiDAR/RGBD capture with the Thousand Brains Project's [Monty](https://github.com/thousandbrainsproject/tbp.monty) framework.

## Overview

This project enables running Monty experiments with real-world sensor data from iOS devices equipped with LiDAR. It addresses a key limitation in the original Monty-Meets-World implementation: **6DoF device pose tracking** via ARKit.

### Architecture

```
┌─────────────────┐     WebSocket      ┌─────────────────┐
│   iOS Device    │ ──────────────────▶│ Streaming Server│
│  (LiDAR + RGB)  │                    │                 │
│                 │ ◀────────────────── │  (guidance)     │
└─────────────────┘     Phase 3        └────────┬────────┘
                                                │
                                                ▼
                                       ┌─────────────────┐
                                       │     Monty       │
                                       │  (run.py +      │
                                       │   Hydra config) │
                                       └─────────────────┘
```

## Components

| Component | Location | Description |
|-----------|----------|-------------|
| **Compatibility Memo** | [docs/MONTY_RUNNER_COMPATIBILITY_MEMO.md](docs/MONTY_RUNNER_COMPATIBILITY_MEMO.md) | Integration design document |
| **Episode Schema** | [schema/episode.proto](schema/episode.proto) | Protocol Buffer definitions |
| **Environment Classes** | [monty_integration/](monty_integration/) | Monty environment + sensor modules |
| **Hydra Configs** | [monty_integration/.../experiment/](monty_integration/src/tbp/monty/conf/experiment/) | Experiment configurations |
| **Streaming Server** | [monty_integration/.../ios_stream_server.py](monty_integration/src/tbp/monty/frameworks/environment_utils/ios_stream_server.py) | WebSocket server |
| **iOS App** | [ios_app/MontyTester/](ios_app/MontyTester/) | Swift capture app |
| **Quickstart** | [QUICKSTART.md](QUICKSTART.md) | Usage instructions |
| **Decision Log** | [docs/DECISION_LOG.md](docs/DECISION_LOG.md) | Architectural decisions |

## Quick Start

### Replay Mode (Deterministic)

```bash
# Copy integration files to tbp.monty (see QUICKSTART.md)
# Then run:
python run.py experiment=ios_lidar_replay
```

### Live Streaming Mode

```bash
# Terminal 1: Start server
python -m tbp.monty.frameworks.environment_utils.ios_stream_server

# Terminal 2: Start Monty
python run.py experiment=ios_lidar_live

# Connect iOS app and start streaming
```

See [QUICKSTART.md](QUICKSTART.md) for detailed instructions.

## Key Features

- **6DoF Pose Tracking**: Full camera position and orientation from ARKit
- **LiDAR Depth**: Dense depth maps from iPhone/iPad LiDAR
- **Deterministic Replay**: Reproducible experiments from logged episodes
- **Real-time Streaming**: Low-latency WebSocket transport
- **Monty-Native**: Uses `run.py` + Hydra configs, standard logging

## Requirements

- **Server**: Python 3.10+, tbp.monty
- **iOS**: iOS 16+, device with LiDAR (iPhone 12 Pro+, iPad Pro 2020+)

## Project Status

| Phase | Status | Description |
|-------|--------|-------------|
| 1 | ✅ Complete | Research + compatibility memo |
| 2 | ✅ Complete | MVP (replay + streaming) |
| 3 | 🔲 Planned | Active perception loop |

## References

- [tbp.monty](https://github.com/thousandbrainsproject/tbp.monty)
- [Monty Documentation](https://thousandbrainsproject.readme.io/docs)
- [Monty-Meets-World](https://github.com/thousandbrainsproject/monty_lab/tree/main/monty_meets_world)
- [Thousand Brains Project](https://thousandbrains.org/)

## License

MIT License - See individual files for details.

---

*Part of the Thousand Brains Project ecosystem*
