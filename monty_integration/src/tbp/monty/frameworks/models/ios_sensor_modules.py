# Copyright 2026 Thousand Brains Project
# SPDX-License-Identifier: MIT
#
# iOS LiDAR Sensor Module for Monty
#
# Intended location in tbp.monty:
#   Add to src/tbp/monty/frameworks/models/sensor_modules.py
#   or create separate file: src/tbp/monty/frameworks/models/ios_sensor_modules.py

"""iOS LiDAR sensor module for feature extraction.

This module extends the existing sensor module infrastructure to handle
iOS LiDAR/RGBD data with ARKit 6DoF pose information.

Key features:
- Uses ARKit-provided world_camera transform instead of simulator state
- Handles LiDAR-specific noise characteristics
- Filters by depth confidence when available
- Supports same feature set as HabitatDistantPatchSM
"""

from __future__ import annotations

import abc
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import numpy.typing as npt
from scipy import ndimage

logger = logging.getLogger(__name__)


# =============================================================================
# Type Definitions (matching Monty's CMP state format)
# =============================================================================

@dataclass
class SensorState:
    """State emitted by sensor module to learning modules.
    
    This matches the State format expected by Monty's evidence matching LMs.
    """
    # Whether sensor is on an object (vs background)
    on_object: bool
    
    # Position in world coordinates
    location: npt.NDArray[np.float64]  # Shape: (3,)
    
    # Surface normal at sensed point
    morphological_features: Dict[str, Any]
    
    # Features dict for evidence matching
    non_morphological_features: Dict[str, Any]
    
    # Confidence in this observation
    confidence: float = 1.0
    
    # Source sensor ID
    sender_id: str = "patch"
    
    # Additional metadata
    sender_type: str = "SM"
    use_state: bool = True


# =============================================================================
# Feature Extractors
# =============================================================================

class FeatureExtractor(abc.ABC):
    """Base class for extracting features from sensor data."""
    
    @abc.abstractmethod
    def extract(
        self,
        rgba: npt.NDArray,
        depth: npt.NDArray,
        point_cloud: npt.NDArray,
        mask: npt.NDArray,
    ) -> Dict[str, Any]:
        """Extract features from sensor patch.
        
        Args:
            rgba: RGB(A) image patch, shape (H, W, 3 or 4)
            depth: Depth values, shape (H, W)
            point_cloud: 3D points, shape (H, W, 3)
            mask: Valid pixel mask, shape (H, W)
            
        Returns:
            Dictionary of feature name -> value
        """
        pass


class HSVFeatureExtractor(FeatureExtractor):
    """Extract HSV color features."""
    
    def extract(self, rgba, depth, point_cloud, mask) -> Dict[str, Any]:
        """Extract mean HSV values from valid pixels."""
        import colorsys
        
        # Get RGB values
        rgb = rgba[:, :, :3].astype(np.float32) / 255.0
        
        # Apply mask
        valid_pixels = rgb[mask]
        
        if len(valid_pixels) == 0:
            return {"hsv": np.array([0.0, 0.0, 0.0])}
        
        # Convert to HSV
        hsv_values = []
        for pixel in valid_pixels[:100]:  # Sample for efficiency
            h, s, v = colorsys.rgb_to_hsv(pixel[0], pixel[1], pixel[2])
            hsv_values.append([h, s, v])
        
        mean_hsv = np.mean(hsv_values, axis=0)
        return {"hsv": mean_hsv}


class PoseVectorExtractor(FeatureExtractor):
    """Extract pose vectors (surface normal direction in sensor frame)."""
    
    def extract(self, rgba, depth, point_cloud, mask) -> Dict[str, Any]:
        """Extract pose vectors from point cloud."""
        # Compute surface normal using gradient
        valid_depth = depth.copy()
        valid_depth[~mask] = np.nan
        
        # Gradient in x and y
        gy, gx = np.gradient(valid_depth)
        
        # Surface normal components (simplified)
        # Full computation would use point cloud coordinates
        nx = -gx
        ny = -gy
        nz = np.ones_like(gx)
        
        # Normalize
        norm = np.sqrt(nx**2 + ny**2 + nz**2)
        norm[norm == 0] = 1
        
        nx /= norm
        ny /= norm
        nz /= norm
        
        # Mean normal in valid region
        mean_normal = np.array([
            np.nanmean(nx[mask]),
            np.nanmean(ny[mask]),
            np.nanmean(nz[mask]),
        ])
        
        # Normalize again
        norm = np.linalg.norm(mean_normal)
        if norm > 0:
            mean_normal /= norm
        
        return {"pose_vectors": mean_normal}


class CurvatureExtractor(FeatureExtractor):
    """Extract principal curvatures from depth map."""
    
    def __init__(self, scale: float = 1.0):
        self.scale = scale
    
    def extract(self, rgba, depth, point_cloud, mask) -> Dict[str, Any]:
        """Compute principal curvatures using Hessian of depth."""
        valid_depth = depth.copy()
        valid_depth[~mask] = np.nan
        
        # Smooth depth for stable derivatives
        smoothed = ndimage.gaussian_filter(
            np.nan_to_num(valid_depth, nan=np.nanmean(valid_depth)),
            sigma=1.0
        )
        
        # Compute Hessian
        dyy, dyx = np.gradient(np.gradient(smoothed, axis=0), axis=0), np.gradient(np.gradient(smoothed, axis=0), axis=1)
        dxy, dxx = np.gradient(np.gradient(smoothed, axis=1), axis=0), np.gradient(np.gradient(smoothed, axis=1), axis=1)
        
        # Eigenvalues of Hessian = principal curvatures
        trace = dxx + dyy
        det = dxx * dyy - dxy * dyx
        
        discriminant = np.sqrt(np.maximum(trace**2 / 4 - det, 0))
        k1 = trace / 2 + discriminant  # Max principal curvature
        k2 = trace / 2 - discriminant  # Min principal curvature
        
        # Mean in valid region
        mean_k1 = np.nanmean(k1[mask]) * self.scale
        mean_k2 = np.nanmean(k2[mask]) * self.scale
        
        # Gaussian and mean curvature
        gaussian = mean_k1 * mean_k2
        mean_curv = (mean_k1 + mean_k2) / 2
        
        return {
            "principal_curvatures": np.array([mean_k1, mean_k2]),
            "gaussian_curvature": gaussian,
            "mean_curvature": mean_curv,
        }


class DepthStatsExtractor(FeatureExtractor):
    """Extract depth statistics."""
    
    def extract(self, rgba, depth, point_cloud, mask) -> Dict[str, Any]:
        """Compute min/mean depth in valid region."""
        valid_depths = depth[mask]
        
        if len(valid_depths) == 0:
            return {
                "min_depth": 0.0,
                "mean_depth": 0.0,
            }
        
        return {
            "min_depth": float(np.min(valid_depths)),
            "mean_depth": float(np.mean(valid_depths)),
        }


class ObjectCoverageExtractor(FeatureExtractor):
    """Extract object coverage (fraction of valid pixels)."""
    
    def extract(self, rgba, depth, point_cloud, mask) -> Dict[str, Any]:
        """Compute fraction of patch covered by valid depth."""
        total_pixels = mask.size
        valid_pixels = np.sum(mask)
        
        return {
            "object_coverage": float(valid_pixels / total_pixels) if total_pixels > 0 else 0.0
        }


# =============================================================================
# Main Sensor Module
# =============================================================================

class IOSLiDARSensorModule:
    """Sensor module for iOS LiDAR/RGBD data.
    
    Extracts features from RGBD patches with 6DoF pose, producing
    CMP states for Monty learning modules.
    
    This module is designed to work with IOSLiDARReplayEnvironment and
    IOSLiDARStreamEnvironment, utilizing the ARKit-provided world_camera
    transform for accurate pose information.
    
    Args:
        sensor_module_id: Unique identifier for this sensor
        features: List of features to extract (default: standard set)
        save_raw_obs: Whether to include raw observations in state
        max_depth: Maximum valid depth in meters
        min_depth: Minimum valid depth in meters
        confidence_threshold: Minimum depth confidence (0-2)
    """
    
    # Available feature extractors
    FEATURE_EXTRACTORS = {
        "hsv": HSVFeatureExtractor,
        "pose_vectors": PoseVectorExtractor,
        "principal_curvatures": CurvatureExtractor,
        "gaussian_curvature": CurvatureExtractor,
        "mean_curvature": CurvatureExtractor,
        "min_depth": DepthStatsExtractor,
        "mean_depth": DepthStatsExtractor,
        "object_coverage": ObjectCoverageExtractor,
    }
    
    # Default feature set matching HabitatDistantPatchSM
    DEFAULT_FEATURES = [
        "pose_vectors",
        "principal_curvatures",
        "hsv",
    ]
    
    def __init__(
        self,
        sensor_module_id: str = "patch",
        features: Optional[List[str]] = None,
        save_raw_obs: bool = False,
        max_depth: float = 5.0,
        min_depth: float = 0.1,
        confidence_threshold: int = 1,
    ):
        self.sensor_module_id = sensor_module_id
        self.features = features or self.DEFAULT_FEATURES
        self.save_raw_obs = save_raw_obs
        self.max_depth = max_depth
        self.min_depth = min_depth
        self.confidence_threshold = confidence_threshold
        
        # Instantiate extractors (deduplicated)
        self._extractors: Dict[str, FeatureExtractor] = {}
        for feat in self.features:
            if feat in self.FEATURE_EXTRACTORS:
                extractor_class = self.FEATURE_EXTRACTORS[feat]
                if extractor_class not in [type(e) for e in self._extractors.values()]:
                    self._extractors[feat] = extractor_class()
        
        # State tracking
        self._current_state: Optional[SensorState] = None
        self._step_count = 0
        
        logger.info(f"IOSLiDARSensorModule initialized: features={self.features}")
    
    def state_dict(self) -> Dict[str, Any]:
        """Return serializable state for checkpointing."""
        return {
            "sensor_module_id": self.sensor_module_id,
            "features": self.features,
            "step_count": self._step_count,
        }
    
    def load_state_dict(self, state_dict: Dict[str, Any]):
        """Load state from checkpoint."""
        self._step_count = state_dict.get("step_count", 0)
    
    def update_state(self, agent_state: Dict[str, Any]):
        """Update internal state from agent.
        
        For iOS integration, the agent_state includes the world_camera
        transform from ARKit, which we use directly rather than computing
        from simulator state.
        """
        pass  # State is updated in step() from observations
    
    def pre_episode(self, rng: Optional[np.random.RandomState] = None):
        """Reset state at episode start."""
        self._current_state = None
        self._step_count = 0
    
    def step(self, observation: Dict[str, Any]) -> Optional[SensorState]:
        """Process observation and extract features.
        
        Args:
            observation: Dictionary containing:
                - rgba: RGB(A) image, shape (H, W, 3 or 4)
                - depth: Depth map, shape (H, W)
                - world_camera: 4x4 transform matrix from ARKit
                - semantic_3d: 3D coordinates per pixel (optional)
                - confidence: Depth confidence per pixel (optional)
                
        Returns:
            SensorState with extracted features, or None if observation invalid
        """
        self._step_count += 1
        
        # Extract required fields
        rgba = observation.get("rgba")
        depth = observation.get("depth")
        world_camera = observation.get("world_camera")
        
        if rgba is None or depth is None:
            logger.warning(f"Step {self._step_count}: Missing rgba or depth")
            return None
        
        # Build validity mask
        mask = self._compute_validity_mask(depth, observation.get("confidence"))
        
        # Check if on object
        on_object = np.any(mask)
        if not on_object:
            # No valid depth - off object
            return self._create_off_object_state()
        
        # Get 3D point cloud
        if "semantic_3d" in observation:
            point_cloud = observation["semantic_3d"]
        else:
            # Compute from depth (simplified - would need intrinsics)
            point_cloud = self._depth_to_point_cloud(depth, world_camera)
        
        # Compute center location (mean of valid 3D points)
        valid_points = point_cloud[mask]
        center_location = np.mean(valid_points, axis=0)
        
        # Extract features
        all_features = {}
        for name, extractor in self._extractors.items():
            try:
                features = extractor.extract(rgba, depth, point_cloud, mask)
                all_features.update(features)
            except Exception as e:
                logger.warning(f"Feature extraction failed for {name}: {e}")
        
        # Split into morphological and non-morphological
        morphological = {}
        non_morphological = {}
        
        for key, value in all_features.items():
            if key in ("pose_vectors", "principal_curvatures", "gaussian_curvature", "mean_curvature"):
                morphological[key] = value
            else:
                non_morphological[key] = value
        
        # Build state
        state = SensorState(
            on_object=True,
            location=center_location,
            morphological_features=morphological,
            non_morphological_features=non_morphological,
            confidence=np.mean(observation.get("confidence", np.ones_like(depth))[mask]) / 2.0 if observation.get("confidence") is not None else 1.0,
            sender_id=self.sensor_module_id,
        )
        
        self._current_state = state
        return state
    
    def _compute_validity_mask(
        self,
        depth: npt.NDArray,
        confidence: Optional[npt.NDArray],
    ) -> npt.NDArray[np.bool_]:
        """Compute mask of valid depth pixels.
        
        Args:
            depth: Depth map in meters
            confidence: Optional ARKit confidence (0-2 per pixel)
            
        Returns:
            Boolean mask of valid pixels
        """
        # Range check
        mask = (depth >= self.min_depth) & (depth <= self.max_depth)
        
        # NaN check
        mask &= ~np.isnan(depth)
        
        # Confidence check
        if confidence is not None and self.confidence_threshold > 0:
            mask &= (confidence >= self.confidence_threshold)
        
        return mask
    
    def _depth_to_point_cloud(
        self,
        depth: npt.NDArray,
        world_camera: Optional[npt.NDArray],
    ) -> npt.NDArray:
        """Convert depth map to 3D point cloud.
        
        Simplified implementation - production version would use
        proper camera intrinsics and DepthTo3DLocations transform.
        
        Args:
            depth: Depth map, shape (H, W)
            world_camera: Optional 4x4 transform
            
        Returns:
            Point cloud, shape (H, W, 3)
        """
        h, w = depth.shape
        
        # Create pixel grid
        v, u = np.meshgrid(np.arange(h), np.arange(w), indexing='ij')
        
        # Assume centered principal point and reasonable focal length
        cx, cy = w / 2, h / 2
        f = w / (2 * np.tan(np.radians(58 / 2)))  # Approximate for iPhone
        
        # Back-project to camera frame
        z = depth
        x = (u - cx) * z / f
        y = (v - cy) * z / f
        
        # Stack to (H, W, 3)
        points_camera = np.stack([x, y, z], axis=-1)
        
        # Transform to world frame if transform provided
        if world_camera is not None:
            # Reshape for matrix multiplication
            points_flat = points_camera.reshape(-1, 3)
            
            # Homogeneous coordinates
            ones = np.ones((points_flat.shape[0], 1))
            points_homo = np.concatenate([points_flat, ones], axis=1)
            
            # Transform
            points_world = (world_camera @ points_homo.T).T[:, :3]
            
            # Reshape back
            points_camera = points_world.reshape(h, w, 3)
        
        return points_camera
    
    def _create_off_object_state(self) -> SensorState:
        """Create state for when sensor is off object (no valid depth)."""
        return SensorState(
            on_object=False,
            location=np.zeros(3),
            morphological_features={},
            non_morphological_features={},
            confidence=0.0,
            sender_id=self.sensor_module_id,
        )
    
    @property
    def current_state(self) -> Optional[SensorState]:
        """Get most recent state."""
        return self._current_state


# =============================================================================
# Factory function for Hydra instantiation
# =============================================================================

def create_ios_lidar_sensor_module(**kwargs) -> IOSLiDARSensorModule:
    """Factory function for Hydra _target_ instantiation.
    
    Usage in Hydra config:
        sensor_module_class: ${monty.class:tbp.monty.frameworks.models.ios_sensor_modules.create_ios_lidar_sensor_module}
        sensor_module_args:
          sensor_module_id: patch
          features: [pose_vectors, principal_curvatures, hsv]
    """
    return IOSLiDARSensorModule(**kwargs)
