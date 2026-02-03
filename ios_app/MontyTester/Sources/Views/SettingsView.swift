// SettingsView.swift
// Settings screen for MontyTester
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import SwiftUI

struct SettingsView: View {
    @EnvironmentObject var connectionManager: ConnectionManager
    @EnvironmentObject var captureManager: CaptureManager
    @Environment(\.dismiss) var dismiss
    
    @AppStorage("serverAddress") private var serverAddress = "ws://localhost:8765"
    @AppStorage("targetFPS") private var targetFPS = 30
    @AppStorage("jpegQuality") private var jpegQuality = 85
    @AppStorage("autoReconnect") private var autoReconnect = true
    
    var body: some View {
        NavigationView {
            Form {
                // Connection Section
                Section("Server Connection") {
                    TextField("Server Address", text: $serverAddress)
                        .textContentType(.URL)
                        .keyboardType(.URL)
                        .autocapitalization(.none)
                        .disableAutocorrection(true)
                    
                    Toggle("Auto Reconnect", isOn: $autoReconnect)
                    
                    HStack {
                        Text("Status")
                        Spacer()
                        Text(connectionManager.isConnected ? "Connected" : "Disconnected")
                            .foregroundColor(connectionManager.isConnected ? .green : .red)
                    }
                    
                    if connectionManager.isConnected {
                        HStack {
                            Text("Latency")
                            Spacer()
                            Text(String(format: "%.0f ms", connectionManager.latency * 1000))
                        }
                    }
                    
                    Button(connectionManager.isConnected ? "Disconnect" : "Connect") {
                        if connectionManager.isConnected {
                            connectionManager.disconnect()
                        } else {
                            connectionManager.serverAddress = serverAddress
                            connectionManager.connect()
                        }
                    }
                }
                
                // Capture Settings
                Section("Capture Settings") {
                    Picker("Target FPS", selection: $targetFPS) {
                        Text("15 fps").tag(15)
                        Text("30 fps").tag(30)
                        Text("60 fps").tag(60)
                    }
                    
                    VStack(alignment: .leading) {
                        Text("JPEG Quality: \(jpegQuality)%")
                        Slider(value: Binding(
                            get: { Double(jpegQuality) },
                            set: { jpegQuality = Int($0) }
                        ), in: 50...100, step: 5)
                    }
                }
                
                // Device Info
                Section("Device Capabilities") {
                    HStack {
                        Text("LiDAR Available")
                        Spacer()
                        Image(systemName: captureManager.hasLiDAR ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundColor(captureManager.hasLiDAR ? .green : .red)
                    }
                    
                    HStack {
                        Text("Camera Permission")
                        Spacer()
                        Image(systemName: captureManager.permissionsGranted ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundColor(captureManager.permissionsGranted ? .green : .red)
                    }
                }
                
                // Storage
                Section("Storage") {
                    NavigationLink("Manage Episodes") {
                        EpisodeListView()
                    }
                }
                
                // About
                Section("About") {
                    HStack {
                        Text("Version")
                        Spacer()
                        Text("1.0.0")
                            .foregroundColor(.secondary)
                    }
                    
                    Link("Documentation", destination: URL(string: "https://github.com/thousandbrainsproject/tbp.monty")!)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        dismiss()
                    }
                }
            }
        }
    }
}

// MARK: - Episode List View

struct EpisodeListView: View {
    @State private var episodes: [StoredEpisode] = []
    @State private var isLoading = true
    @State private var showingExportSheet = false
    @State private var exportURL: URL?
    @State private var selectedEpisode: StoredEpisode?
    
    private let storage = EpisodeStorage()
    
    var body: some View {
        List {
            if isLoading {
                HStack {
                    Spacer()
                    ProgressView()
                    Spacer()
                }
            } else if episodes.isEmpty {
                Text("No episodes recorded yet")
                    .foregroundColor(.secondary)
            } else {
                ForEach(episodes) { episode in
                    EpisodeRow(episode: episode)
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            Button(role: .destructive) {
                                deleteEpisode(episode)
                            } label: {
                                Label("Delete", systemImage: "trash")
                            }
                        }
                        .swipeActions(edge: .leading) {
                            Button {
                                exportEpisode(episode)
                            } label: {
                                Label("Export", systemImage: "square.and.arrow.up")
                            }
                            .tint(.blue)
                        }
                }
            }
        }
        .navigationTitle("Episodes")
        .refreshable {
            await loadEpisodes()
        }
        .task {
            await loadEpisodes()
        }
        .sheet(isPresented: $showingExportSheet) {
            if let url = exportURL {
                ShareSheet(items: [url])
            }
        }
    }
    
    private func loadEpisodes() async {
        isLoading = true
        episodes = await storage.listEpisodes()
        isLoading = false
    }
    
    private func deleteEpisode(_ episode: StoredEpisode) {
        Task {
            try? await storage.deleteEpisode(episode.id)
            await loadEpisodes()
        }
    }
    
    private func exportEpisode(_ episode: StoredEpisode) {
        Task {
            if let url = try? await storage.exportEpisode(episode.id) {
                exportURL = url
                showingExportSheet = true
            }
        }
    }
}

struct EpisodeRow: View {
    let episode: StoredEpisode
    
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(episode.id)
                .font(.headline)
                .lineLimit(1)
            
            HStack {
                Label("\(episode.manifest.frameCount) frames", systemImage: "film")
                Spacer()
                Label(episode.formattedDuration, systemImage: "clock")
                Spacer()
                Label(episode.formattedSize, systemImage: "doc")
            }
            .font(.caption)
            .foregroundColor(.secondary)
            
            Text(episode.createdAt, style: .relative)
                .font(.caption2)
                .foregroundColor(.secondary)
        }
        .padding(.vertical, 4)
    }
}

// MARK: - Share Sheet

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }
    
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

// MARK: - Preview

struct SettingsView_Previews: PreviewProvider {
    static var previews: some View {
        SettingsView()
            .environmentObject(ConnectionManager())
            .environmentObject(CaptureManager())
    }
}
