// MontyTesterApp.swift
// Main entry point for the MontyTester iOS app
//
// Copyright 2026 Thousand Brains Project
// SPDX-License-Identifier: MIT

import SwiftUI

@main
struct MontyTesterApp: App {
    @StateObject private var captureManager = CaptureManager()
    @StateObject private var connectionManager = ConnectionManager()
    
    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(captureManager)
                .environmentObject(connectionManager)
        }
    }
}
