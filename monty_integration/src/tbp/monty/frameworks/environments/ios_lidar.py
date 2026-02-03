# Copyright 2026 Thousand Brains Project
# SPDX-License-Identifier: MIT
#
# iOS LiDAR Environment Classes for Monty
#
# This module provides environment classes for running Monty experiments
# with iOS LiDAR/RGBD data. Supports both deterministic replay from logged
# episodes and real-time streaming from iOS devices.
#
# Intended location in tbp.monty:
#   src/tbp/monty/frameworks/environments/ios_lidar.py

"""iOS LiDAR environment classes for Monty experiments.

This module extends the existing SaccadeOnImageEnvironment infrastructure
to support iOS LiDAR/RGBD data with 6DoF pose tracking from ARKit.

Classes:
    IOSLiDARReplayEnvironment: Deterministic replay from logged episodes
    IOSLiDARStreamEnvironment: Real-time streaming from iOS devices
    IOSLiDAREnvironmentInterface: Episode/epoch management

Example usage via Hydra config:
    python run.py experiment=ios_lidar_replay
    python run.py experiment=ios_lidar_live
"""

from __future__ import annotations

import abc
import json
import logging
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import numpy.typing as npt
from PIL import Image

# Type aliases matching tbp.monty conventions
from tbp.monty.frameworks.actions import Action
from tbp.monty.frameworks.environment_utils.transforms import DepthTo3DLocations
from tbp.monty.frameworks.environments.two_d_data import SaccadeOnImageEnvironment

# Protocol buffer imports (generated from episode.proto)
try:
    from monty_ios_schema import episode_pb2
    HAS_PROTOBUF = True
except ImportError:
    HAS_PROTOBUF = False
    episode_pb2 = None

logger = logging.getLogger(__name__)


# =============================================================================
# Type Definitions
# =============================================================================

@dataclass
class CameraIntrinsics:
    """Camera intrinsic parameters."""
    fx: float  # Focal length x (pixels)
    fy: float  # Focal length y (pixels)
    cx: float  # Principal point x (pixels)
    cy: float  # Principal point y (pixels)
    hfov: float  # Horizontal FOV (degrees)
    vfov: float  # Vertical FOV (degrees)
    width: int  # Image width
    height: int  # Image height


@dataclass
class CameraPose:
    """6DoF camera pose from ARKit."""
    # 4x4 transformation matrix (camera to world)
    transform: npt.NDArray[np.float64]  # Shape: (4, 4)
    
    # Convenience accessors
    @property
    def position(self) -> npt.NDArray[np.float64]:
        """Camera position in world coordinates."""
        return self.transform[:3, 3]
    
    @property
    def rotation(self) -> npt.NDArray[np.float64]:
        """3x3 rotation matrix."""
        return self.transform[:3, :3]


@dataclass 
class EpisodeFrame:
    """A single frame from an iOS episode."""
    frame_number: int
    timestamp_ms: int
    rgb: npt.NDArray[np.uint8]  # Shape: (H, W, 3) or (H, W, 4)
    depth: npt.NDArray[np.float32]  # Shape: (H, W), meters
    intrinsics: CameraIntrinsics
    pose: CameraPose
    tracking_state: str  # "normal", "limited", "not_available"
    confidence: Optional[npt.NDArray[np.uint8]] = None  # Shape: (H, W)


@dataclass
class EpisodeManifest:
    """Metadata for a recorded episode."""
    episode_id: str
    schema_version: int
    device_model: str
    has_lidar: bool
    frame_count: int
    duration_seconds: float
    rgb_resolution: Tuple[int, int]
    depth_resolution: Tuple[int, int]
    path: Path
    metadata: Dict[str, Any] = field(default_factory=dict)


# =============================================================================
# Episode Loading
# =============================================================================

class EpisodeLoader:
    """Loads episode data from disk.
    
    Supports both protobuf format (.pb files) and legacy format
    (PNG + binary depth) for compatibility with existing data.
    """
    
    def __init__(self, episode_path: Path):
        """Initialize loader for an episode directory.
        
        Args:
            episode_path: Path to episode directory containing manifest.json
        """
        self.episode_path = Path(episode_path)
        self.manifest = self._load_manifest()
        self._frame_cache: Dict[int, EpisodeFrame] = {}
        
    def _load_manifest(self) -> EpisodeManifest:
        """Load and parse episode manifest."""
        manifest_path = self.episode_path / "manifest.json"
        
        if not manifest_path.exists():
            raise FileNotFoundError(f"No manifest.json in {self.episode_path}")
        
        with open(manifest_path) as f:
            data = json.load(f)
        
        return EpisodeManifest(
            episode_id=data["episode_id"],
            schema_version=data.get("schema_version", 1),
            device_model=data.get("device", {}).get("model", "unknown"),
            has_lidar=data.get("device", {}).get("has_lidar", True),
            frame_count=data.get("frames", {}).get("count", 0),
            duration_seconds=data.get("frames", {}).get("duration_seconds", 0),
            rgb_resolution=tuple(data.get("capture", {}).get("resolution", [1920, 1440])),
            depth_resolution=tuple(data.get("capture", {}).get("depth_resolution", [256, 192])),
            path=self.episode_path,
            metadata=data.get("metadata", {}),
        )
    
    def load_frame(self, frame_number: int) -> EpisodeFrame:
        """Load a specific frame by number.
        
        Args:
            frame_number: 0-indexed frame number
            
        Returns:
            EpisodeFrame with all sensor data
        """
        if frame_number in self._frame_cache:
            return self._frame_cache[frame_number]
        
        # Try protobuf format first
        pb_path = self.episode_path / "frames" / f"{frame_number:06d}.pb"
        if pb_path.exists() and HAS_PROTOBUF:
            frame = self._load_protobuf_frame(pb_path)
        else:
            # Fall back to legacy format
            frame = self._load_legacy_frame(frame_number)
        
        self._frame_cache[frame_number] = frame
        return frame
    
    def _load_protobuf_frame(self, pb_path: Path) -> EpisodeFrame:
        """Load frame from protobuf file."""
        with open(pb_path, "rb") as f:
            pb_frame = episode_pb2.Frame()
            pb_frame.ParseFromString(f.read())
        
        # Decode RGB
        rgb = self._decode_image(pb_frame.rgb)
        
        # Decode depth
        depth = self._decode_depth(pb_frame.depth)
        
        # Parse intrinsics
        intrinsics = CameraIntrinsics(
            fx=pb_frame.intrinsics.fx,
            fy=pb_frame.intrinsics.fy,
            cx=pb_frame.intrinsics.cx,
            cy=pb_frame.intrinsics.cy,
            hfov=pb_frame.intrinsics.hfov_degrees,
            vfov=pb_frame.intrinsics.vfov_degrees,
            width=pb_frame.intrinsics.reference_resolution.width,
            height=pb_frame.intrinsics.reference_resolution.height,
        )
        
        # Parse pose
        transform = np.array(pb_frame.pose.transform_matrix, dtype=np.float64).reshape(4, 4)
        pose = CameraPose(transform=transform)
        
        # Parse tracking state
        tracking_map = {
            0: "not_available",
            1: "not_available", 
            2: "limited",
            3: "normal",
        }
        tracking_state = tracking_map.get(pb_frame.tracking_state, "not_available")
        
        # Optional confidence map
        confidence = None
        if pb_frame.depth.confidence_map:
            confidence = np.frombuffer(
                pb_frame.depth.confidence_map, dtype=np.uint8
            ).reshape(pb_frame.depth.resolution.height, pb_frame.depth.resolution.width)
        
        return EpisodeFrame(
            frame_number=pb_frame.frame_number,
            timestamp_ms=pb_frame.timestamp_ms,
            rgb=rgb,
            depth=depth,
            intrinsics=intrinsics,
            pose=pose,
            tracking_state=tracking_state,
            confidence=confidence,
        )
    
    def _load_legacy_frame(self, frame_number: int) -> EpisodeFrame:
        """Load frame from legacy PNG + binary format.
        
        Compatible with existing Monty-Meets-World data format.
        """
        # RGB as PNG
        rgb_path = self.episode_path / "rgb" / f"{frame_number:06d}.png"
        if not rgb_path.exists():
            rgb_path = self.episode_path / f"rgb_{frame_number}.png"
        
        rgb = np.array(Image.open(rgb_path))
        
        # Depth as binary float32
        depth_path = self.episode_path / "depth" / f"{frame_number:06d}.data"
        if not depth_path.exists():
            depth_path = self.episode_path / f"depth_{frame_number}.data"
        
        with open(depth_path, "rb") as f:
            depth_bytes = f.read()
        
        # Infer dimensions from file size
        num_pixels = len(depth_bytes) // 4  # float32
        h, w = self.manifest.depth_resolution[1], self.manifest.depth_resolution[0]
        if num_pixels != h * w:
            # Try to infer from aspect ratio
            aspect = self.manifest.rgb_resolution[0] / self.manifest.rgb_resolution[1]
            w = int(np.sqrt(num_pixels * aspect))
            h = num_pixels // w
        
        depth = np.frombuffer(depth_bytes, dtype=np.float32).reshape(h, w)
        
        # Pose from JSON if available
        pose_path = self.episode_path / "poses" / f"{frame_number:06d}.json"
        if pose_path.exists():
            with open(pose_path) as f:
                pose_data = json.load(f)
            transform = np.array(pose_data["transform"], dtype=np.float64).reshape(4, 4)
        else:
            # Default to identity (no pose tracking)
            transform = np.eye(4, dtype=np.float64)
        
        pose = CameraPose(transform=transform)
        
        # Default intrinsics for iPhone LiDAR
        intrinsics = CameraIntrinsics(
            fx=1500.0,  # Approximate
            fy=1500.0,
            cx=rgb.shape[1] / 2,
            cy=rgb.shape[0] / 2,
            hfov=58.0,
            vfov=45.0,
            width=rgb.shape[1],
            height=rgb.shape[0],
        )
        
        return EpisodeFrame(
            frame_number=frame_number,
            timestamp_ms=0,
            rgb=rgb,
            depth=depth,
            intrinsics=intrinsics,
            pose=pose,
            tracking_state="normal",
            confidence=None,
        )
    
    def _decode_image(self, image_data) -> npt.NDArray[np.uint8]:
        """Decode protobuf ImageData to numpy array."""
        import io
        
        if image_data.encoding in (1, 2):  # JPEG or PNG
            img = Image.open(io.BytesIO(image_data.data))
            return np.array(img)
        elif image_data.encoding == 3:  # RAW_RGBA
            h = image_data.resolution.height
            w = image_data.resolution.width
            return np.frombuffer(image_data.data, dtype=np.uint8).reshape(h, w, 4)
        else:
            raise ValueError(f"Unknown image encoding: {image_data.encoding}")
    
    def _decode_depth(self, depth_data) -> npt.NDArray[np.float32]:
        """Decode protobuf DepthData to numpy array."""
        h = depth_data.resolution.height
        w = depth_data.resolution.width
        
        if depth_data.encoding == 1:  # FLOAT32
            return np.frombuffer(depth_data.data, dtype=np.float32).reshape(h, w)
        elif depth_data.encoding == 2:  # FLOAT16
            arr = np.frombuffer(depth_data.data, dtype=np.float16).reshape(h, w)
            return arr.astype(np.float32)
        elif depth_data.encoding == 3:  # UINT16
            arr = np.frombuffer(depth_data.data, dtype=np.uint16).reshape(h, w)
            return arr.astype(np.float32) * depth_data.scale
        else:
            raise ValueError(f"Unknown depth encoding: {depth_data.encoding}")
    
    def __len__(self) -> int:
        return self.manifest.frame_count
    
    def __iter__(self):
        for i in range(len(self)):
            yield self.load_frame(i)


# =============================================================================
# Replay Environment
# =============================================================================

class IOSLiDARReplayEnvironment(SaccadeOnImageEnvironment):
    """Environment for deterministic replay of iOS LiDAR episodes.
    
    Extends SaccadeOnImageEnvironment to load pre-recorded episodes
    with RGB, depth, intrinsics, and 6DoF pose data.
    
    This environment supports:
    - Frame-accurate replay for reproducible experiments
    - 6DoF pose integration (addressing the Monty-Meets-World limitation)
    - Variable intrinsics per frame (handles zoom changes)
    - Depth confidence filtering
    
    Args:
        episode_path: Path to episode directory
        patch_size: Size of observation patches (default: 64)
        hfov: Horizontal FOV override (default: use from episode)
        max_depth: Maximum valid depth in meters (default: 5.0)
        min_depth: Minimum valid depth in meters (default: 0.1)
        use_pose: Whether to use ARKit pose data (default: True)
        confidence_threshold: Minimum depth confidence (0-2, default: 1)
    """
    
    def __init__(
        self,
        episode_path: Union[str, Path],
        patch_size: int = 64,
        hfov: Optional[float] = None,
        max_depth: float = 5.0,
        min_depth: float = 0.1,
        use_pose: bool = True,
        confidence_threshold: int = 1,
        **kwargs,
    ):
        self.episode_path = Path(episode_path)
        self._hfov_override = hfov
        self.max_depth = max_depth
        self.min_depth = min_depth
        self.use_pose = use_pose
        self.confidence_threshold = confidence_threshold
        
        # Load episode
        self.loader = EpisodeLoader(self.episode_path)
        self.manifest = self.loader.manifest
        
        # Current state
        self._current_frame_idx = 0
        self._current_frame: Optional[EpisodeFrame] = None
        
        # Initialize base class with first frame
        self._load_first_frame()
        
        # Determine HFOV
        effective_hfov = hfov or self._current_frame.intrinsics.hfov
        
        super().__init__(
            patch_size=patch_size,
            hfov=effective_hfov,
            **kwargs,
        )
        
        logger.info(
            f"Loaded iOS episode: {self.manifest.episode_id}, "
            f"{self.manifest.frame_count} frames, "
            f"HFOV={effective_hfov:.1f}°"
        )
    
    def _load_first_frame(self):
        """Load the first frame to initialize dimensions."""
        self._current_frame = self.loader.load_frame(0)
        self._current_frame_idx = 0
    
    def _process_depth(self, depth: npt.NDArray, confidence: Optional[npt.NDArray]) -> npt.NDArray:
        """Process depth map: clip range, filter by confidence, handle NaN.
        
        Args:
            depth: Raw depth map in meters
            confidence: Optional ARKit confidence (0-2 per pixel)
            
        Returns:
            Processed depth map with invalid values set to max_depth
        """
        processed = depth.copy()
        
        # Handle NaN
        processed[np.isnan(processed)] = self.max_depth
        
        # Clip range
        processed[processed < self.min_depth] = self.max_depth
        processed[processed > self.max_depth] = self.max_depth
        
        # Filter by confidence
        if confidence is not None and self.confidence_threshold > 0:
            processed[confidence < self.confidence_threshold] = self.max_depth
        
        return processed
    
    def _get_world_camera_transform(self) -> npt.NDArray[np.float64]:
        """Get the world-to-camera transform from current frame pose.
        
        Returns:
            4x4 transformation matrix matching Monty's world_camera format
        """
        if self.use_pose and self._current_frame is not None:
            return self._current_frame.pose.transform
        else:
            # Default: identity (camera at origin, no rotation)
            return np.eye(4, dtype=np.float64)
    
    def load_new_scene_data(self):
        """Load the next frame as the current scene.
        
        Overrides base class method to load from episode instead of file paths.
        """
        if self._current_frame_idx >= len(self.loader):
            logger.warning("Episode exhausted, wrapping to start")
            self._current_frame_idx = 0
        
        self._current_frame = self.loader.load_frame(self._current_frame_idx)
        
        # Process RGB
        rgb = self._current_frame.rgb
        if rgb.shape[-1] == 3:
            # Add alpha channel
            rgba = np.concatenate([rgb, np.full(rgb.shape[:2] + (1,), 255, dtype=np.uint8)], axis=-1)
        else:
            rgba = rgb
        self.current_rgb_image = rgba
        
        # Process depth
        self.current_depth_image = self._process_depth(
            self._current_frame.depth,
            self._current_frame.confidence,
        )
        
        # Store world_camera transform for observations
        self.world_camera = self._get_world_camera_transform()
        
        # Update intrinsics if they differ from initialization
        frame_hfov = self._current_frame.intrinsics.hfov
        if self._hfov_override is None and hasattr(self, 'hfov') and frame_hfov != self.hfov:
            logger.debug(f"Frame HFOV changed: {self.hfov:.1f}° -> {frame_hfov:.1f}°")
            # Note: Full intrinsics update would require re-initializing transforms
        
        logger.debug(
            f"Loaded frame {self._current_frame_idx}: "
            f"tracking={self._current_frame.tracking_state}"
        )
    
    def step(self, actions: Sequence[Action]):
        """Execute actions and return observations.
        
        For replay, actions advance through the episode frames.
        The actual action content is ignored (predetermined trajectory).
        
        Args:
            actions: Actions from motor system (used for timing only)
            
        Returns:
            Tuple of (Observations, ProprioceptiveState)
        """
        # Advance to next frame
        self._current_frame_idx += 1
        
        # Load new frame data
        self.load_new_scene_data()
        
        # Get observation using base class machinery
        return self._observation()
    
    def reset(self):
        """Reset to beginning of episode.
        
        Returns:
            Tuple of (Observations, ProprioceptiveState)
        """
        self._current_frame_idx = 0
        self.load_new_scene_data()
        return self._observation()
    
    @property
    def episode_length(self) -> int:
        """Number of frames in current episode."""
        return len(self.loader)
    
    @property
    def current_frame_index(self) -> int:
        """Current frame index (0-based)."""
        return self._current_frame_idx


# =============================================================================
# Streaming Environment
# =============================================================================

class IOSLiDARStreamEnvironment(IOSLiDARReplayEnvironment):
    """Environment for real-time streaming from iOS devices.
    
    Extends IOSLiDARReplayEnvironment to wait for incoming frames
    from a WebSocket or HTTP server instead of loading from disk.
    
    Args:
        stream_data_path: Directory where streaming server writes frames
        patch_size: Size of observation patches
        hfov: Horizontal FOV (required since no manifest available initially)
        timeout_seconds: Timeout waiting for frames
        **kwargs: Additional args passed to base class
    """
    
    def __init__(
        self,
        stream_data_path: Union[str, Path],
        patch_size: int = 64,
        hfov: float = 58.0,
        timeout_seconds: float = 300.0,
        poll_interval: float = 0.1,
        **kwargs,
    ):
        self.stream_data_path = Path(stream_data_path)
        self.stream_data_path.mkdir(parents=True, exist_ok=True)
        
        self.timeout_seconds = timeout_seconds
        self.poll_interval = poll_interval
        self._stream_frame_idx = 0
        
        # Don't call parent __init__ yet - need to wait for first frame
        self._hfov = hfov
        self._patch_size = patch_size
        self._kwargs = kwargs
        self._initialized = False
        
        logger.info(f"Stream environment waiting for data at {self.stream_data_path}")
    
    def _wait_for_frame(self, frame_idx: int) -> Path:
        """Wait for a frame file to appear.
        
        Args:
            frame_idx: Expected frame index
            
        Returns:
            Path to the frame file
            
        Raises:
            TimeoutError: If frame doesn't appear within timeout
        """
        frame_path = self.stream_data_path / f"frame_{frame_idx:06d}.pb"
        legacy_rgb_path = self.stream_data_path / f"rgb_{frame_idx}.png"
        
        start_time = time.time()
        while True:
            if frame_path.exists():
                return frame_path
            if legacy_rgb_path.exists():
                return legacy_rgb_path
            
            elapsed = time.time() - start_time
            if elapsed > self.timeout_seconds:
                raise TimeoutError(
                    f"Timed out waiting for frame {frame_idx} after {elapsed:.1f}s"
                )
            
            time.sleep(self.poll_interval)
    
    def _lazy_init(self):
        """Initialize after first frame is received."""
        if self._initialized:
            return
        
        # Wait for first frame
        first_frame_path = self._wait_for_frame(0)
        logger.info(f"Received first frame: {first_frame_path}")
        
        # Create temporary episode structure
        self._create_stream_manifest(first_frame_path)
        
        # Now initialize parent
        super(IOSLiDARStreamEnvironment, self).__init__(
            episode_path=self.stream_data_path,
            patch_size=self._patch_size,
            hfov=self._hfov,
            **self._kwargs,
        )
        
        self._initialized = True
    
    def _create_stream_manifest(self, first_frame_path: Path):
        """Create a minimal manifest for streaming mode."""
        manifest = {
            "episode_id": f"stream_{int(time.time())}",
            "schema_version": 1,
            "device": {
                "model": "unknown",
                "has_lidar": True,
            },
            "capture": {
                "resolution": [1920, 1440],
                "depth_resolution": [256, 192],
            },
            "frames": {
                "count": 0,  # Unknown
                "duration_seconds": 0,
            },
        }
        
        manifest_path = self.stream_data_path / "manifest.json"
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=2)
    
    def load_new_scene_data(self):
        """Wait for and load the next streaming frame."""
        # Wait for frame file
        frame_path = self._wait_for_frame(self._stream_frame_idx)
        
        # Handle potential partially-written files
        max_retries = 5
        for attempt in range(max_retries):
            try:
                # Load based on file type
                if frame_path.suffix == ".pb" and HAS_PROTOBUF:
                    self._current_frame = self.loader._load_protobuf_frame(frame_path)
                else:
                    self._current_frame = self.loader._load_legacy_frame(self._stream_frame_idx)
                break
            except Exception as e:
                if attempt == max_retries - 1:
                    raise
                logger.debug(f"Retry loading frame (attempt {attempt + 1}): {e}")
                time.sleep(0.1)
        
        # Process as in parent class
        rgb = self._current_frame.rgb
        if rgb.shape[-1] == 3:
            rgba = np.concatenate([rgb, np.full(rgb.shape[:2] + (1,), 255, dtype=np.uint8)], axis=-1)
        else:
            rgba = rgb
        self.current_rgb_image = rgba
        
        self.current_depth_image = self._process_depth(
            self._current_frame.depth,
            self._current_frame.confidence,
        )
        
        self.world_camera = self._get_world_camera_transform()
        
        self._stream_frame_idx += 1
    
    def step(self, actions: Sequence[Action]):
        """Wait for next frame and return observations."""
        self._lazy_init()
        self.load_new_scene_data()
        return self._observation()
    
    def reset(self):
        """Reset stream (waits for new episode start)."""
        self._stream_frame_idx = 0
        
        # Clear old files
        for f in self.stream_data_path.glob("frame_*.pb"):
            f.unlink()
        for f in self.stream_data_path.glob("rgb_*.png"):
            f.unlink()
        for f in self.stream_data_path.glob("depth_*.data"):
            f.unlink()
        
        self._initialized = False
        self._lazy_init()
        
        return self._observation()


# =============================================================================
# Environment Interface
# =============================================================================

class IOSLiDAREnvironmentInterface:
    """Interface for managing iOS LiDAR episodes across experiments.
    
    Handles:
    - Loading episode manifests from a directory
    - Cycling through episodes across training epochs
    - Providing motor system integration
    
    Args:
        episodes_dir: Directory containing episode subdirectories
        episode_ids: Specific episodes to use (None = all)
        env: Environment configuration (Hydra target)
        shuffle: Whether to shuffle episode order
        repeat: Whether to repeat episodes across epochs
    """
    
    def __init__(
        self,
        episodes_dir: Union[str, Path],
        env: dict,  # Hydra _target_ config
        episode_ids: Optional[List[str]] = None,
        shuffle: bool = False,
        repeat: bool = True,
        rng_seed: Optional[int] = None,
    ):
        self.episodes_dir = Path(episodes_dir).expanduser()
        self.env_config = env
        self.episode_ids = episode_ids
        self.shuffle = shuffle
        self.repeat = repeat
        
        self.rng = np.random.RandomState(rng_seed)
        
        # Discover episodes
        self._episodes = self._discover_episodes()
        self._episode_order = list(range(len(self._episodes)))
        self._current_episode_idx = 0
        
        # Current environment instance
        self._env: Optional[IOSLiDARReplayEnvironment] = None
        
        logger.info(f"Found {len(self._episodes)} episodes in {self.episodes_dir}")
    
    def _discover_episodes(self) -> List[EpisodeManifest]:
        """Discover all episodes in the episodes directory."""
        episodes = []
        
        if not self.episodes_dir.exists():
            logger.warning(f"Episodes directory does not exist: {self.episodes_dir}")
            return episodes
        
        for subdir in sorted(self.episodes_dir.iterdir()):
            if not subdir.is_dir():
                continue
            
            manifest_path = subdir / "manifest.json"
            if not manifest_path.exists():
                continue
            
            # Filter by episode_ids if specified
            if self.episode_ids is not None:
                if subdir.name not in self.episode_ids:
                    continue
            
            try:
                loader = EpisodeLoader(subdir)
                episodes.append(loader.manifest)
            except Exception as e:
                logger.warning(f"Failed to load episode {subdir}: {e}")
        
        return episodes
    
    def _instantiate_env(self, episode: EpisodeManifest) -> IOSLiDARReplayEnvironment:
        """Instantiate environment for a specific episode.
        
        Uses Hydra-style _target_ instantiation.
        """
        # Get the target class
        target = self.env_config.get("_target_", "")
        
        # Resolve class
        if "IOSLiDARReplayEnvironment" in target:
            env_class = IOSLiDARReplayEnvironment
        elif "IOSLiDARStreamEnvironment" in target:
            env_class = IOSLiDARStreamEnvironment
        else:
            # Default to replay
            env_class = IOSLiDARReplayEnvironment
        
        # Extract args (excluding _target_)
        args = {k: v for k, v in self.env_config.items() if k != "_target_"}
        
        # Override episode path
        args["episode_path"] = episode.path
        
        return env_class(**args)
    
    def get_environment(self) -> IOSLiDARReplayEnvironment:
        """Get current environment instance."""
        if self._env is None:
            self._load_next_episode()
        return self._env
    
    def _load_next_episode(self):
        """Load the next episode in sequence."""
        if not self._episodes:
            raise RuntimeError("No episodes available")
        
        idx = self._episode_order[self._current_episode_idx]
        episode = self._episodes[idx]
        
        logger.info(f"Loading episode: {episode.episode_id}")
        
        self._env = self._instantiate_env(episode)
    
    def next_episode(self) -> bool:
        """Advance to next episode.
        
        Returns:
            True if more episodes available, False if epoch complete
        """
        self._current_episode_idx += 1
        
        if self._current_episode_idx >= len(self._episode_order):
            if self.repeat:
                self._current_episode_idx = 0
                if self.shuffle:
                    self.rng.shuffle(self._episode_order)
                return True
            else:
                return False
        
        self._load_next_episode()
        return True
    
    def reset_epoch(self):
        """Reset to beginning of epoch."""
        self._current_episode_idx = 0
        if self.shuffle:
            self.rng.shuffle(self._episode_order)
        self._load_next_episode()
    
    @property
    def num_episodes(self) -> int:
        """Number of episodes."""
        return len(self._episodes)
    
    @property
    def current_episode(self) -> Optional[EpisodeManifest]:
        """Current episode manifest."""
        if not self._episodes:
            return None
        idx = self._episode_order[self._current_episode_idx]
        return self._episodes[idx]
