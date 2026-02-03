# iOS LiDAR Monty Integration - Decision Log

This document records key architectural decisions and how they preserve compatibility with the Monty runner.

---

## Decision 1: Extend SaccadeOnImageEnvironment (not create new base)

**Date:** 2026-02-02  
**Status:** Accepted

### Context
The existing Monty codebase has `SaccadeOnImageEnvironment` and `SaccadeOnImageFromStreamEnvironment` for 2D RGBD data. We needed to decide whether to extend these or create a parallel hierarchy.

### Decision
Extend `SaccadeOnImageEnvironment` for replay and `SaccadeOnImageFromStreamEnvironment` for streaming.

### Rationale
- **Reuse**: These classes already handle depth→3D transforms via `DepthTo3DLocations`
- **Observation format**: They emit `Observations` dicts with `rgba`, `depth`, `semantic_3d`, `world_camera` — exactly what we need
- **Proven**: Monty-Meets-World uses this pattern successfully

### Runner Compatibility
✅ No changes to runner. Environment emits standard `Observations` format.

---

## Decision 2: Use ARKit world_camera transform directly

**Date:** 2026-02-02  
**Status:** Accepted

### Context
Monty's observation format includes `world_camera` — a 4×4 transform from camera space to world space. For simulated environments, this is computed from the agent's position. For iOS, we have ARKit's `camera.transform`.

### Decision
Directly use ARKit's `camera.transform` as the `world_camera` observation field.

### Rationale
- **Existing field**: `world_camera` is already in the observation schema
- **Addresses limitation**: The benchmark docs note "we cannot track the movement of the iPad through space" — this solves it
- **No sensor module changes**: The sensor module already expects `world_camera`

### Runner Compatibility
✅ Field already exists. No schema changes needed.

---

## Decision 3: WebSocket for streaming (not HTTP PUT only)

**Date:** 2026-02-02  
**Status:** Accepted

### Context
The existing Monty-Meets-World server uses HTTP PUT for frame uploads. For Phase 3 active perception, we need bidirectional communication.

### Decision
Primary transport is WebSocket. HTTP PUT retained for legacy compatibility.

### Rationale
- **Lower latency**: WebSocket avoids HTTP overhead per frame
- **Bidirectional**: Server can push guidance back to device
- **Connection state**: Single connection vs connection-per-frame

### Runner Compatibility
✅ Transport is abstracted by environment class. Runner sees same `step()` interface.

---

## Decision 4: Protobuf for episode schema

**Date:** 2026-02-02  
**Status:** Accepted

### Context
Episodes need a serialization format for cross-platform (Swift ↔ Python) communication.

### Alternatives Considered
- **JSON**: Human-readable but verbose, slow for binary data
- **CBOR/MessagePack**: Compact but no schema enforcement
- **Protobuf**: Schema-enforced, code generation, efficient

### Decision
Use Protocol Buffers with fallback to legacy PNG+binary format.

### Rationale
- **Type safety**: Schema defines exact structure
- **Code generation**: Swift and Python from same `.proto`
- **Efficiency**: Binary format, smaller than JSON
- **Backward compatible**: Legacy loader preserved

### Runner Compatibility
✅ Episode format is internal to environment. Runner sees `Observations`.

---

## Decision 5: Separate iOS app repository

**Date:** 2026-02-02  
**Status:** Accepted

### Context
The iOS app could live in tbp.monty, monty_lab, or a separate repo.

### Decision
Separate repository for iOS app + schema. Monty-side changes as PR to tbp.monty.

### Rationale
- **Precedent**: monty_lab hosts Monty-Meets-World iOS app separately
- **Build systems**: Swift Package Manager vs Python packaging
- **Contribution path**: iOS changes don't require Monty review, Monty changes go through standard PR

### Runner Compatibility
✅ Only environment/sensor/config files go into tbp.monty.

---

## Decision 6: Feature extraction in sensor module (not environment)

**Date:** 2026-02-02  
**Status:** Accepted

### Context
Where should feature extraction (pose_vectors, curvatures, HSV) happen?

### Decision
Sensor module extracts features, matching existing `HabitatDistantPatchSM` pattern.

### Rationale
- **Separation of concerns**: Environment provides raw observations, SM extracts features
- **Reuse**: Same feature extractors work for any RGBD source
- **Config flexibility**: Features can be configured per experiment

### Runner Compatibility
✅ Standard SM interface. LM receives `State` objects as expected.

---

## Decision 7: Confidence threshold filtering

**Date:** 2026-02-02  
**Status:** Accepted

### Context
ARKit provides per-pixel depth confidence (0=low, 1=medium, 2=high). How should we handle low-confidence regions?

### Decision
Configurable threshold (default: 1). Pixels below threshold treated as invalid (set to max_depth).

### Rationale
- **Quality vs coverage tradeoff**: High threshold = fewer points but more accurate
- **Configurable**: User can tune per use case
- **Matches existing**: Monty-Meets-World filters by distance already

### Runner Compatibility
✅ Filtering happens in environment before observations emitted.

---

## Decision 8: Frame rate limiting in capture

**Date:** 2026-02-02  
**Status:** Accepted

### Context
ARKit can deliver frames at 60fps. Should we capture all of them?

### Decision
Configurable target (default: 30fps). Frames exceeding rate are dropped at capture time.

### Rationale
- **Bandwidth**: 30fps is sufficient for exploration, reduces data volume
- **Processing**: Monty may not process faster than 30fps anyway
- **Device battery**: Lower capture rate saves power

### Runner Compatibility
✅ Frame rate is iOS app config. Monty processes whatever arrives.

---

## Decision 9: Episode auto-start on frame receipt

**Date:** 2026-02-02  
**Status:** Accepted

### Context
What if frames arrive before `EpisodeStart` message?

### Decision
Auto-create episode on first frame if none active.

### Rationale
- **Robustness**: Handle message loss or out-of-order delivery
- **User experience**: Recording "just works" even if start message lost
- **Logging**: Auto-episodes clearly marked in manifest

### Runner Compatibility
✅ Environment handles internally. Episode structure unchanged.

---

## Decision 10: Hydra config inheritance

**Date:** 2026-02-02  
**Status:** Accepted

### Context
How to structure live vs replay experiment configs?

### Decision
`ios_lidar_live.yaml` inherits from `ios_lidar_replay.yaml` and overrides environment class.

### Rationale
- **DRY**: Common config (features, LM, logging) defined once
- **Standard pattern**: Matches existing Monty config inheritance
- **Easy switching**: Same flags work for both modes

### Runner Compatibility
✅ Standard Hydra inheritance. `run.py` handles normally.

---

## Summary

| Decision | Runner Impact |
|----------|---------------|
| Extend SaccadeOnImageEnvironment | ✅ None |
| Use ARKit world_camera | ✅ None |
| WebSocket transport | ✅ None |
| Protobuf schema | ✅ None |
| Separate iOS repo | ✅ None |
| SM feature extraction | ✅ None |
| Confidence filtering | ✅ None |
| Frame rate limiting | ✅ None |
| Episode auto-start | ✅ None |
| Config inheritance | ✅ None |

**All decisions preserve full compatibility with `python run.py experiment=<name>`.**
