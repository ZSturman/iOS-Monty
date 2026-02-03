// EpisodeStorage.swift
// Local storage for offline episode recording
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import Foundation

/// Manages local storage of captured episodes
actor EpisodeStorage {
    
    // MARK: - Properties
    
    private let fileManager = FileManager.default
    private let documentsDirectory: URL
    private let episodesDirectory: URL
    
    // MARK: - Initialization
    
    init() {
        documentsDirectory = fileManager.urls(for: .documentDirectory, in: .userDomainMask)[0]
        episodesDirectory = documentsDirectory.appendingPathComponent("episodes", isDirectory: true)
        
        // Create episodes directory if needed
        try? fileManager.createDirectory(at: episodesDirectory, withIntermediateDirectories: true)
    }
    
    // MARK: - Episode Management
    
    /// List all stored episodes
    func listEpisodes() -> [StoredEpisode] {
        var episodes: [StoredEpisode] = []
        
        guard let contents = try? fileManager.contentsOfDirectory(
            at: episodesDirectory,
            includingPropertiesForKeys: [.creationDateKey, .fileSizeKey],
            options: .skipsHiddenFiles
        ) else {
            return episodes
        }
        
        for url in contents where url.hasDirectoryPath {
            if let episode = loadEpisodeInfo(at: url) {
                episodes.append(episode)
            }
        }
        
        return episodes.sorted { $0.createdAt > $1.createdAt }
    }
    
    private func loadEpisodeInfo(at url: URL) -> StoredEpisode? {
        let manifestURL = url.appendingPathComponent("manifest.json")
        
        guard let data = try? Data(contentsOf: manifestURL),
              let manifest = try? JSONDecoder().decode(EpisodeManifest.self, from: data) else {
            return nil
        }
        
        // Calculate total size
        let size = calculateDirectorySize(url)
        
        // Get creation date
        let attrs = try? fileManager.attributesOfItem(atPath: url.path)
        let createdAt = attrs?[.creationDate] as? Date ?? Date()
        
        return StoredEpisode(
            id: manifest.episodeId,
            path: url,
            manifest: manifest,
            sizeBytes: size,
            createdAt: createdAt
        )
    }
    
    private func calculateDirectorySize(_ url: URL) -> Int64 {
        var size: Int64 = 0
        
        if let enumerator = fileManager.enumerator(
            at: url,
            includingPropertiesForKeys: [.fileSizeKey],
            options: .skipsHiddenFiles
        ) {
            for case let fileURL as URL in enumerator {
                if let attrs = try? fileURL.resourceValues(forKeys: [.fileSizeKey]),
                   let fileSize = attrs.fileSize {
                    size += Int64(fileSize)
                }
            }
        }
        
        return size
    }
    
    /// Delete an episode
    func deleteEpisode(_ episodeId: String) throws {
        let episodeURL = episodesDirectory.appendingPathComponent(episodeId, isDirectory: true)
        try fileManager.removeItem(at: episodeURL)
    }
    
    /// Get episode directory URL
    func episodeURL(for episodeId: String) -> URL {
        return episodesDirectory.appendingPathComponent(episodeId, isDirectory: true)
    }
    
    // MARK: - Frame Writing
    
    /// Write frames to episode directory
    func writeFrames(_ frames: [CapturedFrame], episodeId: String) async {
        let episodeURL = episodesDirectory.appendingPathComponent(episodeId, isDirectory: true)
        let framesURL = episodeURL.appendingPathComponent("frames", isDirectory: true)
        
        // Create directories
        try? fileManager.createDirectory(at: framesURL, withIntermediateDirectories: true)
        
        for frame in frames {
            let frameURL = framesURL.appendingPathComponent(String(format: "%06d", frame.frameNumber))
            
            // Write RGB as JPEG
            let rgbURL = frameURL.appendingPathExtension("jpg")
            try? frame.rgbData.write(to: rgbURL)
            
            // Write depth as binary float32
            if let depthData = frame.depthData {
                let depthURL = frameURL.appendingPathExtension("depth")
                try? depthData.write(to: depthURL)
            }
            
            // Write pose as JSON
            let poseURL = frameURL.appendingPathExtension("pose")
            let poseData = encodePose(frame.transform, intrinsics: frame.intrinsics)
            try? poseData.write(to: poseURL)
        }
    }
    
    private func encodePose(_ transform: simd_float4x4, intrinsics: simd_float3x3) -> Data {
        var pose: [String: Any] = [:]
        
        // Transform as flat array (column-major for compatibility)
        var transformArray: [Float] = []
        for col in 0..<4 {
            for row in 0..<4 {
                transformArray.append(transform[col][row])
            }
        }
        pose["transform"] = transformArray
        
        // Intrinsics as flat array
        var intrinsicsArray: [Float] = []
        for col in 0..<3 {
            for row in 0..<3 {
                intrinsicsArray.append(intrinsics[col][row])
            }
        }
        pose["intrinsics"] = intrinsicsArray
        
        // Extract readable values
        pose["fx"] = intrinsics[0][0]
        pose["fy"] = intrinsics[1][1]
        pose["cx"] = intrinsics[2][0]
        pose["cy"] = intrinsics[2][1]
        
        pose["position"] = [transform[3][0], transform[3][1], transform[3][2]]
        
        let jsonData = try? JSONSerialization.data(withJSONObject: pose, options: .prettyPrinted)
        return jsonData ?? Data()
    }
    
    /// Write episode manifest
    func writeManifest(_ manifest: EpisodeManifest) async {
        let episodeURL = episodesDirectory.appendingPathComponent(manifest.episodeId, isDirectory: true)
        let manifestURL = episodeURL.appendingPathComponent("manifest.json")
        
        // Create directory if needed
        try? fileManager.createDirectory(at: episodeURL, withIntermediateDirectories: true)
        
        // Encode and write
        if let data = try? JSONEncoder().encode(manifest) {
            try? data.write(to: manifestURL)
        }
    }
    
    // MARK: - Export
    
    /// Export episode to shareable format
    func exportEpisode(_ episodeId: String) async throws -> URL {
        let episodeURL = episodesDirectory.appendingPathComponent(episodeId, isDirectory: true)
        
        // Create zip file in temp directory
        let tempDir = fileManager.temporaryDirectory
        let zipURL = tempDir.appendingPathComponent("\(episodeId).zip")
        
        // Remove existing if present
        try? fileManager.removeItem(at: zipURL)
        
        // Create zip archive
        // Note: In production, use a proper zip library like ZIPFoundation
        let coordinator = NSFileCoordinator()
        var error: NSError?
        
        coordinator.coordinate(readingItemAt: episodeURL, options: .forUploading, error: &error) { (url) in
            try? fileManager.copyItem(at: url, to: zipURL)
        }
        
        if let error = error {
            throw error
        }
        
        return zipURL
    }
}

// MARK: - Supporting Types

struct StoredEpisode: Identifiable {
    let id: String
    let path: URL
    let manifest: EpisodeManifest
    let sizeBytes: Int64
    let createdAt: Date
    
    var formattedSize: String {
        let formatter = ByteCountFormatter()
        formatter.countStyle = .file
        return formatter.string(fromByteCount: sizeBytes)
    }
    
    var formattedDuration: String {
        let formatter = DateComponentsFormatter()
        formatter.allowedUnits = [.minute, .second]
        formatter.unitsStyle = .abbreviated
        return formatter.string(from: manifest.durationSeconds) ?? "0s"
    }
}
