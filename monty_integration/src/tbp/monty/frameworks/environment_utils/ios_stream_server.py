#!/usr/bin/env python3
# Copyright 2026 Thousand Brains Project
# SPDX-License-Identifier: MIT
#
# iOS LiDAR Streaming Server
#
# WebSocket server for receiving real-time RGBD+pose frames from iOS devices.
# Writes frames to disk for consumption by IOSLiDARStreamEnvironment.
#
# Intended location: src/tbp/monty/frameworks/environment_utils/ios_stream_server.py
#
# Usage:
#   python -m tbp.monty.frameworks.environment_utils.ios_stream_server
#   python -m tbp.monty.frameworks.environment_utils.ios_stream_server --port 9000

"""iOS LiDAR streaming server for Monty.

This server receives RGBD+pose frames from iOS devices over WebSocket
and writes them to disk in a format consumable by IOSLiDARStreamEnvironment.

Architecture:
    iOS App → WebSocket → This Server → Disk → IOSLiDARStreamEnvironment → Monty

Features:
    - WebSocket transport for low-latency streaming
    - Protobuf message parsing
    - Episode management (start/stop)
    - Frame buffering and writing
    - Health monitoring and logging
    - Optional: HTTP fallback for legacy compatibility

Phase 3 additions:
    - Bidirectional: send NextActionGuidance back to device
    - Hypothesis state streaming
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

# WebSocket library
try:
    import websockets
    from websockets.server import WebSocketServerProtocol
    HAS_WEBSOCKETS = True
except ImportError:
    HAS_WEBSOCKETS = False
    websockets = None

# Protocol buffer support
try:
    from monty_ios_schema import episode_pb2
    HAS_PROTOBUF = True
except ImportError:
    HAS_PROTOBUF = False
    episode_pb2 = None

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger("ios_stream_server")


# =============================================================================
# Configuration
# =============================================================================

@dataclass
class ServerConfig:
    """Server configuration."""
    # Network
    host: str = "0.0.0.0"
    port: int = 8765
    
    # Data paths
    data_dir: Path = field(default_factory=lambda: Path(
        os.environ.get("MONTY_DATA", os.path.expanduser("~/tbp/data"))
    ) / "ios_stream")
    
    # Current episode data (for environment to read)
    current_episode_dir: Path = field(init=False)
    
    # Archive directory (completed episodes)
    archive_dir: Path = field(init=False)
    
    # Buffering
    max_buffer_frames: int = 100
    write_batch_size: int = 10
    
    # Timeouts
    connection_timeout: float = 60.0
    frame_timeout: float = 30.0
    
    # Logging
    log_every_n_frames: int = 30
    
    def __post_init__(self):
        self.current_episode_dir = self.data_dir / "current"
        self.archive_dir = self.data_dir / "archive"
        
        # Ensure directories exist
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.current_episode_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)


# =============================================================================
# Episode Manager
# =============================================================================

@dataclass
class EpisodeState:
    """State for a recording episode."""
    episode_id: str
    start_time: float
    frame_count: int = 0
    last_frame_time: float = 0.0
    manifest: Dict[str, Any] = field(default_factory=dict)
    is_active: bool = True
    error: Optional[str] = None


class EpisodeManager:
    """Manages episode lifecycle and frame storage."""
    
    def __init__(self, config: ServerConfig):
        self.config = config
        self._current_episode: Optional[EpisodeState] = None
        self._frame_buffer: List[bytes] = []
        self._write_lock = asyncio.Lock()
    
    async def start_episode(self, episode_start: Any) -> EpisodeState:
        """Start a new episode.
        
        Args:
            episode_start: EpisodeStart protobuf message
            
        Returns:
            New EpisodeState
        """
        # Archive previous episode if exists
        if self._current_episode is not None:
            await self.stop_episode("new_episode_started")
        
        # Clear current directory
        await self._clear_current_dir()
        
        # Create episode state
        episode_id = episode_start.episode_id if HAS_PROTOBUF else f"ep_{int(time.time())}"
        
        self._current_episode = EpisodeState(
            episode_id=episode_id,
            start_time=time.time(),
            manifest={
                "episode_id": episode_id,
                "schema_version": 1,
                "device": {
                    "model": episode_start.device_info.model if HAS_PROTOBUF else "unknown",
                    "has_lidar": episode_start.device_info.has_lidar if HAS_PROTOBUF else True,
                },
                "capture": {
                    "resolution": [1920, 1440],  # Updated from frame
                    "depth_resolution": [256, 192],
                },
                "frames": {
                    "count": 0,
                    "duration_seconds": 0,
                },
            },
        )
        
        # Create frames directory
        frames_dir = self.config.current_episode_dir / "frames"
        frames_dir.mkdir(exist_ok=True)
        
        logger.info(f"Started episode: {episode_id}")
        return self._current_episode
    
    async def add_frame(self, frame: Any) -> int:
        """Add a frame to the current episode.
        
        Args:
            frame: Frame protobuf message
            
        Returns:
            Frame number
        """
        if self._current_episode is None:
            # Auto-start episode if none active
            logger.warning("Frame received without EpisodeStart, auto-starting")
            await self.start_episode(type('obj', (object,), {
                'episode_id': f"auto_{int(time.time())}",
                'device_info': type('obj', (object,), {'model': 'unknown', 'has_lidar': True})(),
            })())
        
        frame_num = self._current_episode.frame_count
        
        # Serialize frame
        if HAS_PROTOBUF and hasattr(frame, 'SerializeToString'):
            frame_bytes = frame.SerializeToString()
        else:
            frame_bytes = frame  # Assume already bytes
        
        # Write immediately to current directory
        async with self._write_lock:
            frame_path = self.config.current_episode_dir / "frames" / f"{frame_num:06d}.pb"
            with open(frame_path, "wb") as f:
                f.write(frame_bytes)
        
        # Update state
        self._current_episode.frame_count += 1
        self._current_episode.last_frame_time = time.time()
        
        # Log periodically
        if frame_num % self.config.log_every_n_frames == 0:
            elapsed = time.time() - self._current_episode.start_time
            fps = frame_num / elapsed if elapsed > 0 else 0
            logger.info(f"Frame {frame_num} received (avg {fps:.1f} fps)")
        
        return frame_num
    
    async def stop_episode(self, reason: str = "completed") -> Optional[str]:
        """Stop the current episode and archive it.
        
        Args:
            reason: Reason for stopping
            
        Returns:
            Archived episode path, or None if no episode active
        """
        if self._current_episode is None:
            return None
        
        episode = self._current_episode
        episode.is_active = False
        
        # Update manifest
        duration = time.time() - episode.start_time
        episode.manifest["frames"]["count"] = episode.frame_count
        episode.manifest["frames"]["duration_seconds"] = duration
        episode.manifest["stop_reason"] = reason
        
        # Write manifest
        manifest_path = self.config.current_episode_dir / "manifest.json"
        with open(manifest_path, "w") as f:
            json.dump(episode.manifest, f, indent=2)
        
        # Archive episode
        archive_path = self.config.archive_dir / episode.episode_id
        if archive_path.exists():
            # Add timestamp suffix if exists
            archive_path = self.config.archive_dir / f"{episode.episode_id}_{int(time.time())}"
        
        # Move current to archive
        import shutil
        shutil.move(str(self.config.current_episode_dir), str(archive_path))
        
        # Recreate current directory
        self.config.current_episode_dir.mkdir(parents=True, exist_ok=True)
        
        logger.info(
            f"Episode {episode.episode_id} archived: "
            f"{episode.frame_count} frames, {duration:.1f}s"
        )
        
        self._current_episode = None
        return str(archive_path)
    
    async def _clear_current_dir(self):
        """Clear the current episode directory."""
        import shutil
        
        for item in self.config.current_episode_dir.iterdir():
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
    
    @property
    def current_episode(self) -> Optional[EpisodeState]:
        """Get current episode state."""
        return self._current_episode


# =============================================================================
# WebSocket Handler
# =============================================================================

class StreamHandler:
    """Handles WebSocket connections from iOS devices."""
    
    def __init__(self, config: ServerConfig, episode_manager: EpisodeManager):
        self.config = config
        self.episode_manager = episode_manager
        self._connections: Set[WebSocketServerProtocol] = set()
        self._guidance_callback: Optional[Callable] = None
    
    def set_guidance_callback(self, callback: Callable[[Dict], None]):
        """Set callback for sending guidance back to device (Phase 3)."""
        self._guidance_callback = callback
    
    async def handle_connection(self, websocket: WebSocketServerProtocol, path: str):
        """Handle a new WebSocket connection.
        
        Args:
            websocket: WebSocket connection
            path: Request path
        """
        client_info = f"{websocket.remote_address[0]}:{websocket.remote_address[1]}"
        logger.info(f"New connection from {client_info}")
        
        self._connections.add(websocket)
        
        try:
            async for message in websocket:
                await self._handle_message(websocket, message)
        except websockets.exceptions.ConnectionClosed as e:
            logger.info(f"Connection closed: {client_info} ({e.code})")
        except Exception as e:
            logger.error(f"Error handling connection {client_info}: {e}")
        finally:
            self._connections.discard(websocket)
            
            # Stop episode if this was the only connection
            if not self._connections and self.episode_manager.current_episode:
                await self.episode_manager.stop_episode("connection_closed")
    
    async def _handle_message(self, websocket: WebSocketServerProtocol, message: bytes):
        """Handle an incoming message.
        
        Args:
            websocket: Source connection
            message: Raw message bytes
        """
        if not HAS_PROTOBUF:
            # Fallback: assume raw frame data
            await self._handle_legacy_message(websocket, message)
            return
        
        # Parse as StreamMessage
        stream_msg = episode_pb2.StreamMessage()
        try:
            stream_msg.ParseFromString(message)
        except Exception as e:
            logger.error(f"Failed to parse message: {e}")
            return
        
        # Route by payload type
        payload_type = stream_msg.WhichOneof("payload")
        
        if payload_type == "episode_start":
            await self._handle_episode_start(websocket, stream_msg.episode_start)
        elif payload_type == "frame":
            await self._handle_frame(websocket, stream_msg.frame)
        elif payload_type == "episode_stop":
            await self._handle_episode_stop(websocket, stream_msg.episode_stop)
        else:
            logger.warning(f"Unknown payload type: {payload_type}")
    
    async def _handle_episode_start(self, websocket: WebSocketServerProtocol, episode_start):
        """Handle EpisodeStart message."""
        episode = await self.episode_manager.start_episode(episode_start)
        
        # Send acknowledgment
        await self._send_ack(websocket, frame_number=0)
    
    async def _handle_frame(self, websocket: WebSocketServerProtocol, frame):
        """Handle Frame message."""
        frame_num = await self.episode_manager.add_frame(frame)
        
        # Send acknowledgment
        await self._send_ack(websocket, frame_number=frame_num)
        
        # Phase 3: Send guidance if callback registered
        if self._guidance_callback:
            guidance = self._guidance_callback({"frame_number": frame_num})
            if guidance:
                await self._send_guidance(websocket, guidance)
    
    async def _handle_episode_stop(self, websocket: WebSocketServerProtocol, episode_stop):
        """Handle EpisodeStop message."""
        reason = episode_pb2.StopReason.Name(episode_stop.reason) if HAS_PROTOBUF else "completed"
        archive_path = await self.episode_manager.stop_episode(reason.lower())
        
        # Send acknowledgment
        await self._send_ack(websocket, frame_number=-1)
    
    async def _handle_legacy_message(self, websocket: WebSocketServerProtocol, message: bytes):
        """Handle message in legacy format (raw frame data)."""
        # Simple format: 4-byte type, then data
        if len(message) < 4:
            return
        
        msg_type = struct.unpack(">I", message[:4])[0]
        data = message[4:]
        
        if msg_type == 1:  # Episode start
            # Create minimal episode
            class FakeStart:
                episode_id = f"legacy_{int(time.time())}"
                device_info = type('obj', (object,), {'model': 'unknown', 'has_lidar': True})()
            await self.episode_manager.start_episode(FakeStart())
        elif msg_type == 2:  # Frame
            await self.episode_manager.add_frame(data)
        elif msg_type == 3:  # Episode stop
            await self.episode_manager.stop_episode("completed")
    
    async def _send_ack(self, websocket: WebSocketServerProtocol, frame_number: int):
        """Send acknowledgment message."""
        if not HAS_PROTOBUF:
            # Simple ack: just the frame number
            await websocket.send(struct.pack(">i", frame_number))
            return
        
        ack = episode_pb2.ServerAck()
        ack.frame_number = frame_number
        ack.server_timestamp_ms = int(time.time() * 1000)
        
        stream_msg = episode_pb2.StreamMessage()
        stream_msg.ack.CopyFrom(ack)
        
        await websocket.send(stream_msg.SerializeToString())
    
    async def _send_guidance(self, websocket: WebSocketServerProtocol, guidance: Dict):
        """Send NextActionGuidance message (Phase 3)."""
        if not HAS_PROTOBUF:
            await websocket.send(json.dumps(guidance).encode())
            return
        
        msg = episode_pb2.NextActionGuidance()
        msg.confidence = guidance.get("confidence", 0.0)
        msg.status_message = guidance.get("status", "")
        
        stream_msg = episode_pb2.StreamMessage()
        stream_msg.guidance.CopyFrom(msg)
        
        await websocket.send(stream_msg.SerializeToString())
    
    async def broadcast_guidance(self, guidance: Dict):
        """Broadcast guidance to all connected clients."""
        if not self._connections:
            return
        
        for ws in self._connections:
            try:
                await self._send_guidance(ws, guidance)
            except Exception as e:
                logger.warning(f"Failed to send guidance: {e}")


# =============================================================================
# HTTP Fallback Server (Legacy Compatibility)
# =============================================================================

class HTTPFallbackHandler:
    """HTTP PUT handler for legacy compatibility with Monty-Meets-World."""
    
    def __init__(self, config: ServerConfig, episode_manager: EpisodeManager):
        self.config = config
        self.episode_manager = episode_manager
        self._frame_counter = 0
    
    async def handle_request(self, reader, writer):
        """Handle HTTP PUT request."""
        try:
            # Read request line
            request_line = await reader.readline()
            method, path, _ = request_line.decode().strip().split()
            
            if method != "PUT":
                await self._send_response(writer, 405, "Method Not Allowed")
                return
            
            # Read headers
            content_length = 0
            while True:
                line = await reader.readline()
                if line == b"\r\n":
                    break
                if line.lower().startswith(b"content-length:"):
                    content_length = int(line.split(b":")[1].strip())
            
            # Read body
            body = await reader.read(content_length)
            
            # Handle based on path
            filename = Path(path).name
            
            if "rgb" in filename:
                await self._handle_rgb(filename, body)
            elif "depth" in filename:
                await self._handle_depth(filename, body)
            
            await self._send_response(writer, 200, "OK")
            
        except Exception as e:
            logger.error(f"HTTP error: {e}")
            await self._send_response(writer, 500, str(e))
        finally:
            writer.close()
            await writer.wait_closed()
    
    async def _handle_rgb(self, filename: str, data: bytes):
        """Handle RGB image upload."""
        # Auto-start episode if needed
        if self.episode_manager.current_episode is None:
            class FakeStart:
                episode_id = f"http_{int(time.time())}"
                device_info = type('obj', (object,), {'model': 'unknown', 'has_lidar': True})()
            await self.episode_manager.start_episode(FakeStart())
        
        # Write RGB file
        rgb_path = self.config.current_episode_dir / f"rgb_{self._frame_counter}.png"
        with open(rgb_path, "wb") as f:
            f.write(data)
    
    async def _handle_depth(self, filename: str, data: bytes):
        """Handle depth data upload."""
        # Write depth file
        depth_path = self.config.current_episode_dir / f"depth_{self._frame_counter}.data"
        with open(depth_path, "wb") as f:
            f.write(data)
        
        # Increment frame counter after depth (assuming RGB comes first)
        self._frame_counter += 1
    
    async def _send_response(self, writer, status: int, message: str):
        """Send HTTP response."""
        response = f"HTTP/1.1 {status} {message}\r\nContent-Length: 0\r\n\r\n"
        writer.write(response.encode())
        await writer.drain()


# =============================================================================
# Main Server
# =============================================================================

class IOSStreamServer:
    """Main streaming server coordinating WebSocket and HTTP handlers."""
    
    def __init__(self, config: Optional[ServerConfig] = None):
        self.config = config or ServerConfig()
        self.episode_manager = EpisodeManager(self.config)
        self.stream_handler = StreamHandler(self.config, self.episode_manager)
        self.http_handler = HTTPFallbackHandler(self.config, self.episode_manager)
        
        self._ws_server = None
        self._http_server = None
        self._running = False
    
    async def start(self):
        """Start the server."""
        if not HAS_WEBSOCKETS:
            logger.error("websockets package not installed. Install with: pip install websockets")
            return
        
        self._running = True
        
        # Start WebSocket server
        self._ws_server = await websockets.serve(
            self.stream_handler.handle_connection,
            self.config.host,
            self.config.port,
        )
        
        logger.info(f"WebSocket server started on ws://{self.config.host}:{self.config.port}")
        
        # Start HTTP fallback server on port+1
        http_port = self.config.port + 1
        self._http_server = await asyncio.start_server(
            self.http_handler.handle_request,
            self.config.host,
            http_port,
        )
        
        logger.info(f"HTTP fallback server started on http://{self.config.host}:{http_port}")
        logger.info(f"Data directory: {self.config.data_dir}")
        
        # Wait for shutdown
        await self._wait_for_shutdown()
    
    async def _wait_for_shutdown(self):
        """Wait for shutdown signal."""
        stop_event = asyncio.Event()
        
        def signal_handler():
            logger.info("Shutdown signal received")
            stop_event.set()
        
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, signal_handler)
            except NotImplementedError:
                # Windows doesn't support add_signal_handler
                pass
        
        await stop_event.wait()
        await self.stop()
    
    async def stop(self):
        """Stop the server gracefully."""
        self._running = False
        
        # Stop current episode
        if self.episode_manager.current_episode:
            await self.episode_manager.stop_episode("server_shutdown")
        
        # Close servers
        if self._ws_server:
            self._ws_server.close()
            await self._ws_server.wait_closed()
        
        if self._http_server:
            self._http_server.close()
            await self._http_server.wait_closed()
        
        logger.info("Server stopped")


# =============================================================================
# Entry Point
# =============================================================================

def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="iOS LiDAR streaming server for Monty"
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="WebSocket port (default: 8765)"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Data directory (default: $MONTY_DATA/ios_stream)"
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable verbose logging"
    )
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Build config
    config = ServerConfig(
        host=args.host,
        port=args.port,
    )
    if args.data_dir:
        config.data_dir = args.data_dir
        config.current_episode_dir = config.data_dir / "current"
        config.archive_dir = config.data_dir / "archive"
    
    # Run server
    server = IOSStreamServer(config)
    
    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        logger.info("Interrupted by user")


if __name__ == "__main__":
    main()
