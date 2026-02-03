// CaptureManager.swift
// Manages ARKit capture and frame processing
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import Foundation
import ARKit
import Combine
import AVFoundation

/// Capture mode: offline logging or real-time streaming
enum CaptureMode {
    case offline    // Save episodes to local storage
    case streaming  // Stream frames to server
}

/// Manages ARKit session and frame capture
@MainActor
class CaptureManager: ObservableObject {
    // MARK: - Published State
    
    @Published var isCapturing = false
    @Published var mode: CaptureMode = .offline
    @Published var trackingState: ARCamera.TrackingState = .notAvailable
    @Published var frameCount: Int = 0
    @Published var currentEpisodeId: String?
    @Published var hasLiDAR: Bool = false
    @Published var permissionsGranted: Bool = false
    
    // MARK: - Internal State
    
    var arSession: ARSession?
    
    private var episodeStartTime: Date?
    private var frameBuffer: [CapturedFrame] = []
    private let maxBufferSize = 30
    
    private var connectionManager: ConnectionManager?
    private var episodeStorage: EpisodeStorage?
    
    // Frame rate control
    private var lastFrameTime: CFTimeInterval = 0
    private let targetFrameInterval: CFTimeInterval = 1.0 / 30.0  // 30 fps
    
    // MARK: - Initialization
    
    init() {
        hasLiDAR = ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth)
        episodeStorage = EpisodeStorage()
    }
    
    func setConnectionManager(_ manager: ConnectionManager) {
        self.connectionManager = manager
    }
    
    // MARK: - Permissions
    
    func checkPermissions() {
        // Camera permission
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            permissionsGranted = true
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
                DispatchQueue.main.async {
                    self?.permissionsGranted = granted
                }
            }
        default:
            permissionsGranted = false
        }
    }
    
    // MARK: - Mode Control
    
    func toggleMode() {
        guard !isCapturing else { return }  // Don't change while capturing
        mode = mode == .offline ? .streaming : .offline
    }
    
    // MARK: - Capture Control
    
    func startCapture() {
        guard !isCapturing else { return }
        
        // Generate episode ID
        let timestamp = ISO8601DateFormatter().string(from: Date())
            .replacingOccurrences(of: ":", with: "-")
        currentEpisodeId = "ep_\(timestamp)_\(UUID().uuidString.prefix(8))"
        
        episodeStartTime = Date()
        frameCount = 0
        frameBuffer.removeAll()
        
        isCapturing = true
        
        // Send episode start if streaming
        if mode == .streaming {
            Task {
                await sendEpisodeStart()
            }
        }
        
        print("Started capture: \(currentEpisodeId ?? "unknown")")
    }
    
    func stopCapture() {
        guard isCapturing else { return }
        
        isCapturing = false
        
        // Flush buffer
        if mode == .offline {
            Task {
                await flushBuffer()
                await finalizeEpisode()
            }
        } else {
            Task {
                await sendEpisodeStop()
            }
        }
        
        print("Stopped capture: \(frameCount) frames")
    }
    
    // MARK: - Frame Processing
    
    nonisolated func processFrame(_ frame: ARFrame) {
        // Rate limiting
        let currentTime = CACurrentMediaTime()
        guard currentTime - lastFrameTime >= targetFrameInterval else { return }
        lastFrameTime = currentTime
        
        // Extract data from ARFrame
        guard let capturedFrame = extractFrameData(frame) else { return }
        
        // Process based on mode
        Task { @MainActor in
            self.frameCount += 1
            
            if self.mode == .streaming {
                await self.streamFrame(capturedFrame)
            } else {
                self.bufferFrame(capturedFrame)
            }
        }
    }
    
    private nonisolated func extractFrameData(_ frame: ARFrame) -> CapturedFrame? {
        // Get RGB image
        let pixelBuffer = frame.capturedImage
        guard let rgbData = extractRGBData(from: pixelBuffer) else { return nil }
        
        // Get depth (LiDAR if available)
        var depthData: Data?
        var depthResolution: (width: Int, height: Int)?
        var confidenceData: Data?
        
        if let sceneDepth = frame.sceneDepth {
            depthData = extractDepthData(from: sceneDepth.depthMap)
            depthResolution = (
                CVPixelBufferGetWidth(sceneDepth.depthMap),
                CVPixelBufferGetHeight(sceneDepth.depthMap)
            )
            
            if let confidenceMap = sceneDepth.confidenceMap {
                confidenceData = extractConfidenceData(from: confidenceMap)
            }
        }
        
        // Get camera transform (6DoF pose)
        let transform = frame.camera.transform
        
        // Get intrinsics
        let intrinsics = frame.camera.intrinsics
        let resolution = frame.camera.imageResolution
        
        return CapturedFrame(
            frameNumber: 0,  // Set by caller
            timestamp: Date(),
            rgbData: rgbData,
            rgbResolution: (Int(resolution.width), Int(resolution.height)),
            depthData: depthData,
            depthResolution: depthResolution,
            confidenceData: confidenceData,
            transform: transform,
            intrinsics: intrinsics,
            trackingState: frame.camera.trackingState
        )
    }
    
    private nonisolated func extractRGBData(from pixelBuffer: CVPixelBuffer) -> Data? {
        // Convert to JPEG for efficiency
        let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
        let context = CIContext()
        
        guard let colorSpace = CGColorSpace(name: CGColorSpace.sRGB),
              let jpegData = context.jpegRepresentation(of: ciImage, colorSpace: colorSpace, options: [:]) else {
            return nil
        }
        
        return jpegData
    }
    
    private nonisolated func extractDepthData(from depthMap: CVPixelBuffer) -> Data? {
        CVPixelBufferLockBaseAddress(depthMap, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(depthMap, .readOnly) }
        
        let width = CVPixelBufferGetWidth(depthMap)
        let height = CVPixelBufferGetHeight(depthMap)
        let bytesPerRow = CVPixelBufferGetBytesPerRow(depthMap)
        
        guard let baseAddress = CVPixelBufferGetBaseAddress(depthMap) else { return nil }
        
        // Copy depth data (Float32)
        let totalBytes = height * bytesPerRow
        return Data(bytes: baseAddress, count: totalBytes)
    }
    
    private nonisolated func extractConfidenceData(from confidenceMap: CVPixelBuffer) -> Data? {
        CVPixelBufferLockBaseAddress(confidenceMap, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(confidenceMap, .readOnly) }
        
        let width = CVPixelBufferGetWidth(confidenceMap)
        let height = CVPixelBufferGetHeight(confidenceMap)
        
        guard let baseAddress = CVPixelBufferGetBaseAddress(confidenceMap) else { return nil }
        
        // Confidence is ARConfidenceLevel (UInt8: 0, 1, or 2)
        let totalBytes = width * height
        return Data(bytes: baseAddress, count: totalBytes)
    }
    
    // MARK: - Buffering (Offline Mode)
    
    private func bufferFrame(_ frame: CapturedFrame) {
        var framedFrame = frame
        framedFrame.frameNumber = frameCount - 1
        frameBuffer.append(framedFrame)
        
        // Flush if buffer full
        if frameBuffer.count >= maxBufferSize {
            Task {
                await flushBuffer()
            }
        }
    }
    
    private func flushBuffer() async {
        guard let episodeId = currentEpisodeId, !frameBuffer.isEmpty else { return }
        
        let framesToWrite = frameBuffer
        frameBuffer.removeAll()
        
        await episodeStorage?.writeFrames(framesToWrite, episodeId: episodeId)
    }
    
    private func finalizeEpisode() async {
        guard let episodeId = currentEpisodeId,
              let startTime = episodeStartTime else { return }
        
        let duration = Date().timeIntervalSince(startTime)
        
        let manifest = EpisodeManifest(
            episodeId: episodeId,
            schemaVersion: 1,
            deviceModel: deviceModel(),
            hasLiDAR: hasLiDAR,
            frameCount: frameCount,
            durationSeconds: duration,
            rgbResolution: (1920, 1440),  // Typical
            depthResolution: hasLiDAR ? (256, 192) : nil
        )
        
        await episodeStorage?.writeManifest(manifest)
        
        currentEpisodeId = nil
        episodeStartTime = nil
    }
    
    // MARK: - Streaming Mode
    
    private func sendEpisodeStart() async {
        guard let episodeId = currentEpisodeId else { return }
        
        let message = EpisodeStartMessage(
            episodeId: episodeId,
            timestamp: Date(),
            deviceModel: deviceModel(),
            hasLiDAR: hasLiDAR
        )
        
        await connectionManager?.send(message)
    }
    
    private func streamFrame(_ frame: CapturedFrame) async {
        var framedFrame = frame
        framedFrame.frameNumber = frameCount - 1
        await connectionManager?.send(framedFrame)
    }
    
    private func sendEpisodeStop() async {
        guard let episodeId = currentEpisodeId else { return }
        
        let message = EpisodeStopMessage(
            episodeId: episodeId,
            timestamp: Date(),
            totalFrames: frameCount,
            reason: .userStopped
        )
        
        await connectionManager?.send(message)
        
        currentEpisodeId = nil
        episodeStartTime = nil
    }
    
    // MARK: - Helpers
    
    private func deviceModel() -> String {
        var systemInfo = utsname()
        uname(&systemInfo)
        let modelCode = withUnsafePointer(to: &systemInfo.machine) {
            $0.withMemoryRebound(to: CChar.self, capacity: 1) {
                String(validatingUTF8: $0)
            }
        }
        return modelCode ?? "Unknown"
    }
}

// MARK: - Supporting Types

struct CapturedFrame {
    var frameNumber: Int
    let timestamp: Date
    let rgbData: Data
    let rgbResolution: (width: Int, height: Int)
    let depthData: Data?
    let depthResolution: (width: Int, height: Int)?
    let confidenceData: Data?
    let transform: simd_float4x4
    let intrinsics: simd_float3x3
    let trackingState: ARCamera.TrackingState
}

struct EpisodeManifest: Codable {
    let episodeId: String
    let schemaVersion: Int
    let deviceModel: String
    let hasLiDAR: Bool
    let frameCount: Int
    let durationSeconds: Double
    let rgbResolution: (width: Int, height: Int)
    let depthResolution: (width: Int, height: Int)?
    
    enum CodingKeys: String, CodingKey {
        case episodeId = "episode_id"
        case schemaVersion = "schema_version"
        case deviceModel = "device_model"
        case hasLiDAR = "has_lidar"
        case frameCount = "frame_count"
        case durationSeconds = "duration_seconds"
        case rgbResolution = "rgb_resolution"
        case depthResolution = "depth_resolution"
    }
    
    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(episodeId, forKey: .episodeId)
        try container.encode(schemaVersion, forKey: .schemaVersion)
        try container.encode(deviceModel, forKey: .deviceModel)
        try container.encode(hasLiDAR, forKey: .hasLiDAR)
        try container.encode(frameCount, forKey: .frameCount)
        try container.encode(durationSeconds, forKey: .durationSeconds)
        try container.encode([rgbResolution.width, rgbResolution.height], forKey: .rgbResolution)
        if let depth = depthResolution {
            try container.encode([depth.width, depth.height], forKey: .depthResolution)
        }
    }
    
    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        episodeId = try container.decode(String.self, forKey: .episodeId)
        schemaVersion = try container.decode(Int.self, forKey: .schemaVersion)
        deviceModel = try container.decode(String.self, forKey: .deviceModel)
        hasLiDAR = try container.decode(Bool.self, forKey: .hasLiDAR)
        frameCount = try container.decode(Int.self, forKey: .frameCount)
        durationSeconds = try container.decode(Double.self, forKey: .durationSeconds)
        let rgb = try container.decode([Int].self, forKey: .rgbResolution)
        rgbResolution = (rgb[0], rgb[1])
        if let depth = try container.decodeIfPresent([Int].self, forKey: .depthResolution) {
            depthResolution = (depth[0], depth[1])
        } else {
            depthResolution = nil
        }
    }
    
    init(episodeId: String, schemaVersion: Int, deviceModel: String, hasLiDAR: Bool,
         frameCount: Int, durationSeconds: Double,
         rgbResolution: (width: Int, height: Int),
         depthResolution: (width: Int, height: Int)?) {
        self.episodeId = episodeId
        self.schemaVersion = schemaVersion
        self.deviceModel = deviceModel
        self.hasLiDAR = hasLiDAR
        self.frameCount = frameCount
        self.durationSeconds = durationSeconds
        self.rgbResolution = rgbResolution
        self.depthResolution = depthResolution
    }
}
