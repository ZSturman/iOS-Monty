// ContentView.swift
// Main UI for MontyTester
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import SwiftUI
import ARKit

struct ContentView: View {
    @EnvironmentObject var captureManager: CaptureManager
    @EnvironmentObject var connectionManager: ConnectionManager
    
    @State private var showSettings = false
    @State private var showEpisodeList = false
    
    var body: some View {
        ZStack {
            // AR Camera View
            ARViewContainer()
                .environmentObject(captureManager)
                .edgesIgnoringSafeArea(.all)
            
            // Overlay UI
            VStack {
                // Top bar: Status and settings
                TopStatusBar(showSettings: $showSettings)
                
                Spacer()
                
                // Guidance overlay (Phase 3)
                if let guidance = connectionManager.lastGuidance {
                    GuidanceOverlay(guidance: guidance)
                }
                
                Spacer()
                
                // Bottom controls
                BottomControls(showEpisodeList: $showEpisodeList)
            }
            .padding()
        }
        .sheet(isPresented: $showSettings) {
            SettingsView()
        }
        .sheet(isPresented: $showEpisodeList) {
            EpisodeListView()
        }
        .onAppear {
            captureManager.checkPermissions()
        }
    }
}

// MARK: - Top Status Bar

struct TopStatusBar: View {
    @EnvironmentObject var captureManager: CaptureManager
    @EnvironmentObject var connectionManager: ConnectionManager
    @Binding var showSettings: Bool
    
    var body: some View {
        HStack {
            // Connection status
            ConnectionStatusIndicator()
            
            Spacer()
            
            // Tracking status
            TrackingStatusIndicator()
            
            Spacer()
            
            // Settings button
            Button(action: { showSettings = true }) {
                Image(systemName: "gear")
                    .font(.title2)
                    .foregroundColor(.white)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(Color.black.opacity(0.5))
        .cornerRadius(12)
    }
}

struct ConnectionStatusIndicator: View {
    @EnvironmentObject var connectionManager: ConnectionManager
    
    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(connectionManager.isConnected ? Color.green : Color.red)
                .frame(width: 10, height: 10)
            
            Text(connectionManager.isConnected ? "Connected" : "Offline")
                .font(.caption)
                .foregroundColor(.white)
        }
    }
}

struct TrackingStatusIndicator: View {
    @EnvironmentObject var captureManager: CaptureManager
    
    var statusColor: Color {
        switch captureManager.trackingState {
        case .normal: return .green
        case .limited: return .yellow
        case .notAvailable: return .red
        @unknown default: return .gray
        }
    }
    
    var statusText: String {
        switch captureManager.trackingState {
        case .normal: return "Tracking"
        case .limited: return "Limited"
        case .notAvailable: return "No Tracking"
        @unknown default: return "Unknown"
        }
    }
    
    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(statusColor)
                .frame(width: 10, height: 10)
            
            Text(statusText)
                .font(.caption)
                .foregroundColor(.white)
        }
    }
}

// MARK: - Bottom Controls

struct BottomControls: View {
    @EnvironmentObject var captureManager: CaptureManager
    @EnvironmentObject var connectionManager: ConnectionManager
    @Binding var showEpisodeList: Bool
    
    var body: some View {
        HStack(spacing: 30) {
            // Episode list button
            Button(action: { showEpisodeList = true }) {
                VStack {
                    Image(systemName: "folder")
                        .font(.title2)
                    Text("Episodes")
                        .font(.caption2)
                }
                .foregroundColor(.white)
            }
            
            // Main capture button
            CaptureButton()
            
            // Mode toggle
            ModeToggleButton()
        }
        .padding(.horizontal, 30)
        .padding(.vertical, 20)
        .background(Color.black.opacity(0.5))
        .cornerRadius(20)
    }
}

struct CaptureButton: View {
    @EnvironmentObject var captureManager: CaptureManager
    
    var body: some View {
        Button(action: {
            if captureManager.isCapturing {
                captureManager.stopCapture()
            } else {
                captureManager.startCapture()
            }
        }) {
            ZStack {
                Circle()
                    .fill(Color.white)
                    .frame(width: 70, height: 70)
                
                if captureManager.isCapturing {
                    // Stop icon
                    RoundedRectangle(cornerRadius: 4)
                        .fill(Color.red)
                        .frame(width: 28, height: 28)
                } else {
                    // Record icon
                    Circle()
                        .fill(Color.red)
                        .frame(width: 54, height: 54)
                }
            }
        }
    }
}

struct ModeToggleButton: View {
    @EnvironmentObject var captureManager: CaptureManager
    
    var body: some View {
        Button(action: {
            captureManager.toggleMode()
        }) {
            VStack {
                Image(systemName: captureManager.mode == .offline ? "arrow.down.doc" : "wifi")
                    .font(.title2)
                Text(captureManager.mode == .offline ? "Offline" : "Stream")
                    .font(.caption2)
            }
            .foregroundColor(.white)
        }
    }
}

// MARK: - Guidance Overlay (Phase 3)

struct GuidanceOverlay: View {
    let guidance: GuidanceMessage
    
    var body: some View {
        VStack(spacing: 12) {
            // Confidence bar
            HStack {
                Text("Confidence:")
                    .font(.caption)
                ProgressView(value: Double(guidance.confidence))
                    .progressViewStyle(.linear)
                    .frame(width: 100)
                Text("\(Int(guidance.confidence * 100))%")
                    .font(.caption)
            }
            
            // Action instruction
            if let instruction = guidance.instruction {
                HStack {
                    Image(systemName: guidance.actionIcon)
                        .font(.title)
                    Text(instruction)
                        .font(.headline)
                }
            }
            
            // Status message
            if let status = guidance.statusMessage {
                Text(status)
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
        .padding()
        .background(Color.black.opacity(0.7))
        .cornerRadius(12)
        .foregroundColor(.white)
    }
}

// MARK: - AR View Container

struct ARViewContainer: UIViewRepresentable {
    @EnvironmentObject var captureManager: CaptureManager
    
    func makeUIView(context: Context) -> ARSCNView {
        let arView = ARSCNView()
        arView.delegate = context.coordinator
        arView.session.delegate = context.coordinator
        arView.automaticallyUpdatesLighting = true
        
        // Configure session
        let configuration = ARWorldTrackingConfiguration()
        
        // Enable LiDAR if available
        if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) {
            configuration.sceneReconstruction = .mesh
        }
        
        // Enable depth
        if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
            configuration.frameSemantics.insert(.sceneDepth)
        }
        
        // Enable plane detection for better tracking
        configuration.planeDetection = [.horizontal, .vertical]
        
        arView.session.run(configuration)
        
        // Store reference in capture manager
        captureManager.arSession = arView.session
        
        return arView
    }
    
    func updateUIView(_ uiView: ARSCNView, context: Context) {
        // Updates handled by delegate
    }
    
    func makeCoordinator() -> Coordinator {
        Coordinator(captureManager: captureManager)
    }
    
    class Coordinator: NSObject, ARSCNViewDelegate, ARSessionDelegate {
        let captureManager: CaptureManager
        
        init(captureManager: CaptureManager) {
            self.captureManager = captureManager
        }
        
        func session(_ session: ARSession, didUpdate frame: ARFrame) {
            // Update tracking state
            DispatchQueue.main.async {
                self.captureManager.trackingState = frame.camera.trackingState
            }
            
            // Capture frame if recording
            if captureManager.isCapturing {
                captureManager.processFrame(frame)
            }
        }
        
        func session(_ session: ARSession, didFailWithError error: Error) {
            print("AR Session failed: \(error.localizedDescription)")
        }
        
        func sessionWasInterrupted(_ session: ARSession) {
            print("AR Session interrupted")
        }
        
        func sessionInterruptionEnded(_ session: ARSession) {
            print("AR Session interruption ended")
        }
    }
}

// MARK: - Preview

struct ContentView_Previews: PreviewProvider {
    static var previews: some View {
        ContentView()
            .environmentObject(CaptureManager())
            .environmentObject(ConnectionManager())
    }
}
