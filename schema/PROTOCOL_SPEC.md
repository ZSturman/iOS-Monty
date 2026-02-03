# Episode Protocol Specification

**Version:** 1.0.0  
**Date:** February 2, 2026  

---

## Overview

This document specifies the wire protocol for iOS RGBD+pose episodes. The protocol supports both:
- **Offline logging**: Episodes saved to device, transferred later
- **Real-time streaming**: Frames sent over WebSocket as captured

The schema is defined in Protocol Buffers (`episode.proto`) for type safety and cross-platform compatibility (Swift ↔ Python).

---

## Message Types

### 1. EpisodeStart

Sent once at the beginning of each recording session.

| Field | Type | Description |
|-------|------|-------------|
| `episode_id` | string | Unique identifier (UUID) |
| `start_timestamp_ms` | int64 | Unix timestamp in milliseconds |
| `device_info` | DeviceInfo | Device model, OS, capabilities |
| `camera_config` | CameraConfig | Camera position, resolution, depth mode |
| `metadata` | map | User-defined key-value pairs |
| `schema_version` | uint32 | Protocol version (currently 1) |

### 2. Frame

Sent for each captured frame. This is the primary data message.

| Field | Type | Description |
|-------|------|-------------|
| `frame_number` | uint32 | Sequence number (0-indexed) |
| `timestamp_ms` | int64 | Unix timestamp of capture |
| `relative_time_ns` | int64 | Nanoseconds since episode start |
| `rgb` | ImageData | RGB image (JPEG or PNG encoded) |
| `depth` | DepthData | LiDAR depth map |
| `intrinsics` | CameraIntrinsics | Focal length, principal point, FOV |
| `pose` | CameraPose | 6DoF transform from ARKit |
| `tracking_state` | enum | ARKit tracking quality |
| `arkit_metadata` | ARKitMetadata | Optional: planes, lighting |

### 3. EpisodeStop

Sent once when recording ends.

| Field | Type | Description |
|-------|------|-------------|
| `episode_id` | string | Must match EpisodeStart |
| `stop_timestamp_ms` | int64 | Unix timestamp |
| `total_frames` | uint32 | Frame count for validation |
| `reason` | enum | Why recording stopped |
| `error_message` | string | If reason is ERROR |
| `stats` | EpisodeStats | FPS, dropped frames, quality metrics |

---

## Data Encodings

### RGB Image

| Encoding | Use Case | Typical Size (1920×1440) |
|----------|----------|--------------------------|
| JPEG (q=85) | Streaming (low bandwidth) | ~200-400 KB |
| PNG | Offline (lossless) | ~3-5 MB |
| RAW_RGBA | Debugging only | ~11 MB |

**Recommendation:** JPEG q=90 for streaming, PNG for offline logging.

### Depth Map

| Encoding | Precision | Size (256×192) | Notes |
|----------|-----------|----------------|-------|
| FLOAT32 | Full | 192 KB | Lossless |
| FLOAT16 | ~1mm @ 5m | 96 KB | Recommended |
| UINT16 + scale | ~0.1mm | 96 KB | Best compression ratio |

**Recommendation:** FLOAT16 for most use cases. FLOAT32 if sub-millimeter precision needed.

### Confidence Map

ARKit provides per-pixel confidence (0=low, 1=medium, 2=high). Encoded as uint8 per pixel.

---

## Camera Pose Format

The `CameraPose` message includes the 4×4 transformation matrix from ARKit:

```
[ r00 r01 r02 tx ]
[ r10 r11 r12 ty ]
[ r20 r21 r22 tz ]
[  0   0   0   1 ]
```

Stored as 16 floats in **row-major** order:
```
[r00, r01, r02, tx, r10, r11, r12, ty, r20, r21, r22, tz, 0, 0, 0, 1]
```

**Coordinate System:** ARKit uses right-handed Y-up:
- +X: Right
- +Y: Up  
- +Z: Towards user (out of screen)

---

## Streaming Protocol

### WebSocket Connection

```
ws://<server>:8765/stream
```

### Message Flow

```
Client                              Server
   |                                   |
   |------ EpisodeStart (binary) ----->|
   |<--------- ServerAck -------------|
   |                                   |
   |-------- Frame 0 (binary) -------->|
   |<--------- ServerAck -------------|
   |                                   |
   |-------- Frame 1 (binary) -------->|
   |<--------- ServerAck -------------|
   |<------ NextActionGuidance -------|  (Phase 3)
   |                                   |
   |           ...                     |
   |                                   |
   |------ EpisodeStop (binary) ------>|
   |<--------- ServerAck -------------|
   |                                   |
```

### Framing

Each WebSocket message is a serialized `StreamMessage` protobuf containing one of:
- `episode_start`
- `frame`
- `episode_stop`

Server responses are also `StreamMessage` with:
- `ack`
- `guidance` (Phase 3)

---

## Offline Episode Format

### Directory Structure

```
$MONTY_DATA/ios_lidar_episodes/
├── ep_2026-02-02_143000_abc123/
│   ├── manifest.json
│   ├── episode_start.pb
│   ├── frames/
│   │   ├── 000000.pb
│   │   ├── 000001.pb
│   │   └── ...
│   ├── episode_stop.pb
│   └── preview/              # Optional
│       ├── 000000.jpg
│       └── ...
```

### manifest.json

```json
{
  "schema_version": 1,
  "episode_id": "ep_2026-02-02_143000_abc123",
  "device": {
    "model": "iPhone 14 Pro",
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
    "last_timestamp_ms": 1706889015000,
    "duration_seconds": 15.0
  },
  "stats": {
    "actual_fps": 29.8,
    "dropped_frames": 3,
    "avg_depth_confidence": 1.85,
    "total_distance_meters": 0.45
  }
}
```

---

## Python Deserialization

```python
from monty.ios import episode_pb2

# Load a frame
with open("frames/000000.pb", "rb") as f:
    frame = episode_pb2.Frame()
    frame.ParseFromString(f.read())

# Access data
rgb_bytes = frame.rgb.data
depth_bytes = frame.depth.data
pose_matrix = np.array(frame.pose.transform_matrix).reshape(4, 4)

# Decode depth
if frame.depth.encoding == episode_pb2.DEPTH_ENCODING_FLOAT16:
    depth = np.frombuffer(depth_bytes, dtype=np.float16).reshape(
        frame.depth.resolution.height,
        frame.depth.resolution.width
    )
```

---

## Swift Serialization

```swift
import MontyIOSSchema  // Generated from episode.proto

func captureFrame() -> MIOFrame {
    var frame = MIOFrame()
    frame.frameNumber = currentFrameNumber
    frame.timestampMs = Int64(Date().timeIntervalSince1970 * 1000)
    
    // RGB
    var rgb = MIOImageData()
    rgb.encoding = .jpeg
    rgb.data = captureRGBAsJPEG()
    frame.rgb = rgb
    
    // Depth
    var depth = MIODepthData()
    depth.encoding = .float16
    depth.data = captureLiDARAsFloat16()
    frame.depth = depth
    
    // Pose
    var pose = MIOCameraPose()
    let transform = arSession.currentFrame?.camera.transform
    pose.transformMatrix = transform.flattenedRowMajor()
    frame.pose = pose
    
    return frame
}
```

---

## Version Compatibility

| Schema Version | Changes |
|----------------|---------|
| 1 | Initial release |

**Forward Compatibility:** Unknown fields are preserved by protobuf. Older readers can parse newer messages (with reduced functionality).

**Backward Compatibility:** New readers can parse older messages. Missing fields use default values.

---

## Appendix: Camera Intrinsics Reference

### iPhone 14 Pro (LiDAR)

| Parameter | Value |
|-----------|-------|
| RGB Resolution | 1920 × 1440 |
| Depth Resolution | 256 × 192 |
| HFOV | ~58° |
| Focal Length (fx, fy) | ~1500 px @ 1920w |

### iPad Pro (TrueDepth)

| Parameter | Value |
|-----------|-------|
| RGB Resolution | 1920 × 1440 |
| Depth Resolution | 640 × 480 |
| HFOV | ~54.2° |

Note: Actual values vary by device and should be read from `CameraIntrinsics` per frame.
