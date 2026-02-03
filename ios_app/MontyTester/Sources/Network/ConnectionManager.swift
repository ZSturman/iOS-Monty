// ConnectionManager.swift
// Manages WebSocket connection to Monty server
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import Foundation
import Combine

// Protocol messages
struct EpisodeStartMessage {
    let episodeId: String
    let timestamp: Date
    let deviceModel: String
    let hasLiDAR: Bool
}

struct EpisodeStopMessage {
    let episodeId: String
    let timestamp: Date
    let totalFrames: Int
    let reason: StopReason
    
    enum StopReason: Int {
        case userStopped = 1
        case completed = 2
        case error = 3
        case trackingLost = 4
        case appBackgrounded = 5
    }
}

struct GuidanceMessage {
    let confidence: Float
    let instruction: String?
    let statusMessage: String?
    let actionType: ActionType
    
    enum ActionType: Int {
        case continueExploring = 1
        case moveCloser = 2
        case moveBack = 3
        case orbitLeft = 4
        case orbitRight = 5
        case lookUp = 6
        case lookDown = 7
        case done = 8
    }
    
    var actionIcon: String {
        switch actionType {
        case .continueExploring: return "arrow.forward"
        case .moveCloser: return "arrow.up.forward"
        case .moveBack: return "arrow.down.backward"
        case .orbitLeft: return "arrow.counterclockwise"
        case .orbitRight: return "arrow.clockwise"
        case .lookUp: return "arrow.up"
        case .lookDown: return "arrow.down"
        case .done: return "checkmark.circle"
        }
    }
}

/// Manages WebSocket connection to Monty streaming server
@MainActor
class ConnectionManager: ObservableObject {
    // MARK: - Published State
    
    @Published var isConnected = false
    @Published var serverAddress = "ws://localhost:8765"
    @Published var lastError: String?
    @Published var lastGuidance: GuidanceMessage?
    @Published var latency: TimeInterval = 0
    
    // MARK: - Internal State
    
    private var webSocket: URLSessionWebSocketTask?
    private var urlSession: URLSession?
    private var reconnectTimer: Timer?
    private var pendingFrames: [Int: Date] = [:]  // For latency tracking
    
    private let reconnectInterval: TimeInterval = 5.0
    private var shouldReconnect = false
    
    // MARK: - Connection Management
    
    func connect() {
        guard !isConnected else { return }
        
        guard let url = URL(string: serverAddress) else {
            lastError = "Invalid server address"
            return
        }
        
        shouldReconnect = true
        
        urlSession = URLSession(configuration: .default)
        webSocket = urlSession?.webSocketTask(with: url)
        
        webSocket?.resume()
        
        // Start receiving messages
        receiveMessage()
        
        // Mark as connected (will update on first message or error)
        isConnected = true
        lastError = nil
        
        print("Connecting to \(serverAddress)")
    }
    
    func disconnect() {
        shouldReconnect = false
        reconnectTimer?.invalidate()
        reconnectTimer = nil
        
        webSocket?.cancel(with: .normalClosure, reason: nil)
        webSocket = nil
        
        isConnected = false
        print("Disconnected from server")
    }
    
    private func scheduleReconnect() {
        guard shouldReconnect, reconnectTimer == nil else { return }
        
        reconnectTimer = Timer.scheduledTimer(withTimeInterval: reconnectInterval, repeats: false) { [weak self] _ in
            Task { @MainActor in
                self?.reconnectTimer = nil
                self?.connect()
            }
        }
    }
    
    // MARK: - Message Sending
    
    func send(_ message: EpisodeStartMessage) async {
        let data = encodeEpisodeStart(message)
        await sendData(data)
    }
    
    func send(_ frame: CapturedFrame) async {
        let data = encodeFrame(frame)
        pendingFrames[frame.frameNumber] = Date()
        await sendData(data)
    }
    
    func send(_ message: EpisodeStopMessage) async {
        let data = encodeEpisodeStop(message)
        await sendData(data)
    }
    
    private func sendData(_ data: Data) async {
        guard let webSocket = webSocket else { return }
        
        do {
            try await webSocket.send(.data(data))
        } catch {
            handleError(error)
        }
    }
    
    // MARK: - Message Receiving
    
    private func receiveMessage() {
        webSocket?.receive { [weak self] result in
            Task { @MainActor in
                switch result {
                case .success(let message):
                    self?.handleMessage(message)
                    self?.receiveMessage()  // Continue receiving
                case .failure(let error):
                    self?.handleError(error)
                }
            }
        }
    }
    
    private func handleMessage(_ message: URLSessionWebSocketTask.Message) {
        switch message {
        case .data(let data):
            parseServerMessage(data)
        case .string(let string):
            if let data = string.data(using: .utf8) {
                parseServerMessage(data)
            }
        @unknown default:
            break
        }
    }
    
    private func parseServerMessage(_ data: Data) {
        // Try to parse as acknowledgment
        if let ack = parseAck(data) {
            // Update latency
            if let sendTime = pendingFrames.removeValue(forKey: ack.frameNumber) {
                latency = Date().timeIntervalSince(sendTime)
            }
            return
        }
        
        // Try to parse as guidance (Phase 3)
        if let guidance = parseGuidance(data) {
            lastGuidance = guidance
            return
        }
    }
    
    private func handleError(_ error: Error) {
        lastError = error.localizedDescription
        isConnected = false
        
        print("WebSocket error: \(error.localizedDescription)")
        
        // Schedule reconnect
        scheduleReconnect()
    }
    
    // MARK: - Encoding (Simple binary format)
    // In production, use Protocol Buffers via swift-protobuf
    
    private func encodeEpisodeStart(_ message: EpisodeStartMessage) -> Data {
        var data = Data()
        
        // Message type (4 bytes): 1 = EpisodeStart
        var msgType: UInt32 = 1
        data.append(Data(bytes: &msgType, count: 4))
        
        // Episode ID (length-prefixed string)
        let idData = message.episodeId.data(using: .utf8) ?? Data()
        var idLength: UInt32 = UInt32(idData.count)
        data.append(Data(bytes: &idLength, count: 4))
        data.append(idData)
        
        // Timestamp (8 bytes, milliseconds since epoch)
        var timestamp: Int64 = Int64(message.timestamp.timeIntervalSince1970 * 1000)
        data.append(Data(bytes: &timestamp, count: 8))
        
        // Device model (length-prefixed)
        let modelData = message.deviceModel.data(using: .utf8) ?? Data()
        var modelLength: UInt32 = UInt32(modelData.count)
        data.append(Data(bytes: &modelLength, count: 4))
        data.append(modelData)
        
        // Has LiDAR (1 byte)
        var hasLiDAR: UInt8 = message.hasLiDAR ? 1 : 0
        data.append(Data(bytes: &hasLiDAR, count: 1))
        
        return data
    }
    
    private func encodeFrame(_ frame: CapturedFrame) -> Data {
        var data = Data()
        
        // Message type: 2 = Frame
        var msgType: UInt32 = 2
        data.append(Data(bytes: &msgType, count: 4))
        
        // Frame number
        var frameNum: UInt32 = UInt32(frame.frameNumber)
        data.append(Data(bytes: &frameNum, count: 4))
        
        // Timestamp
        var timestamp: Int64 = Int64(frame.timestamp.timeIntervalSince1970 * 1000)
        data.append(Data(bytes: &timestamp, count: 8))
        
        // RGB data (length-prefixed)
        var rgbLength: UInt32 = UInt32(frame.rgbData.count)
        data.append(Data(bytes: &rgbLength, count: 4))
        data.append(frame.rgbData)
        
        // RGB resolution
        var rgbWidth: UInt32 = UInt32(frame.rgbResolution.width)
        var rgbHeight: UInt32 = UInt32(frame.rgbResolution.height)
        data.append(Data(bytes: &rgbWidth, count: 4))
        data.append(Data(bytes: &rgbHeight, count: 4))
        
        // Depth data (length-prefixed, 0 if nil)
        if let depthData = frame.depthData {
            var depthLength: UInt32 = UInt32(depthData.count)
            data.append(Data(bytes: &depthLength, count: 4))
            data.append(depthData)
            
            var depthWidth: UInt32 = UInt32(frame.depthResolution?.width ?? 0)
            var depthHeight: UInt32 = UInt32(frame.depthResolution?.height ?? 0)
            data.append(Data(bytes: &depthWidth, count: 4))
            data.append(Data(bytes: &depthHeight, count: 4))
        } else {
            var depthLength: UInt32 = 0
            data.append(Data(bytes: &depthLength, count: 4))
        }
        
        // Transform matrix (16 floats = 64 bytes)
        let transform = frame.transform
        var transformData = Data()
        for col in 0..<4 {
            for row in 0..<4 {
                var value = transform[col][row]
                transformData.append(Data(bytes: &value, count: 4))
            }
        }
        data.append(transformData)
        
        // Intrinsics (9 floats = 36 bytes)
        let intrinsics = frame.intrinsics
        var intrinsicsData = Data()
        for col in 0..<3 {
            for row in 0..<3 {
                var value = intrinsics[col][row]
                intrinsicsData.append(Data(bytes: &value, count: 4))
            }
        }
        data.append(intrinsicsData)
        
        // Tracking state (1 byte)
        var trackingState: UInt8
        switch frame.trackingState {
        case .notAvailable: trackingState = 1
        case .limited: trackingState = 2
        case .normal: trackingState = 3
        @unknown default: trackingState = 0
        }
        data.append(Data(bytes: &trackingState, count: 1))
        
        return data
    }
    
    private func encodeEpisodeStop(_ message: EpisodeStopMessage) -> Data {
        var data = Data()
        
        // Message type: 3 = EpisodeStop
        var msgType: UInt32 = 3
        data.append(Data(bytes: &msgType, count: 4))
        
        // Episode ID
        let idData = message.episodeId.data(using: .utf8) ?? Data()
        var idLength: UInt32 = UInt32(idData.count)
        data.append(Data(bytes: &idLength, count: 4))
        data.append(idData)
        
        // Timestamp
        var timestamp: Int64 = Int64(message.timestamp.timeIntervalSince1970 * 1000)
        data.append(Data(bytes: &timestamp, count: 8))
        
        // Total frames
        var totalFrames: UInt32 = UInt32(message.totalFrames)
        data.append(Data(bytes: &totalFrames, count: 4))
        
        // Reason
        var reason: UInt8 = UInt8(message.reason.rawValue)
        data.append(Data(bytes: &reason, count: 1))
        
        return data
    }
    
    // MARK: - Decoding
    
    private func parseAck(_ data: Data) -> (frameNumber: Int, serverTimestamp: Int64)? {
        guard data.count >= 12 else { return nil }
        
        // Check message type (would be in StreamMessage wrapper in production)
        let frameNumber = data.withUnsafeBytes { $0.load(fromByteOffset: 0, as: Int32.self) }
        let serverTimestamp = data.withUnsafeBytes { $0.load(fromByteOffset: 4, as: Int64.self) }
        
        return (Int(frameNumber), serverTimestamp)
    }
    
    private func parseGuidance(_ data: Data) -> GuidanceMessage? {
        // In production, use Protocol Buffers
        // Simple JSON fallback for now
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return nil
        }
        
        guard let confidence = json["confidence"] as? Float else { return nil }
        
        let instruction = json["instruction"] as? String
        let statusMessage = json["status_message"] as? String
        let actionTypeRaw = json["action_type"] as? Int ?? 1
        let actionType = GuidanceMessage.ActionType(rawValue: actionTypeRaw) ?? .continueExploring
        
        return GuidanceMessage(
            confidence: confidence,
            instruction: instruction,
            statusMessage: statusMessage,
            actionType: actionType
        )
    }
}
