import AppKit
import PDFKit
import AVFoundation
import Combine

private struct LibraryPreferences: Codable {
    var topics: [String: String] = [:]
    var variants: [String: [String: String]] = [:]
    var expanded: [String: [String]] = [:]
}

@MainActor
final class Backend: ObservableObject {
    private let data: AppData
    private let defaults: UserDefaults
    private var preferences: LibraryPreferences
    private var refreshing = false
    private var timer: Timer?
    private var catalogStamp = ""
    private var fileStamp = ""
    private let preferencesKey = "projectLibraryPreferences.v1"

    @Published private(set) var projects: [ViewerProject] = []
    @Published private(set) var selectedProjectID: String?
    @Published var selectedID: String? {
        didSet {
            guard !refreshing else { return }
            if let project = selectedProjectID { preferences.topics[project] = selectedID }
            savePreferences()
            loadSelection()
        }
    }
    @Published private(set) var expandedFolders = Set<String>()
    @Published private(set) var document: PDFDocument?
    @Published private(set) var image: NSImage?
    @Published private(set) var player: AVPlayer?
    private var playerURL: URL?
    @Published private(set) var error: String?
    @Published private(set) var emptyTitle = "No projects yet"
    @Published private(set) var emptyDetail = "Add a project to the library to get started."
    @Published private var selectionRevision = 0

    var selectedProject: ViewerProject? { projects.first { $0.id == selectedProjectID } }
    var selectedTopic: ViewerTopic? { selectedProject?.topics.first { $0.id == selectedID } }
    var selectedFile: ViewerFile? { selectedTopic.flatMap { $0.file(values: values(for: $0)) } }
    var title: String {
        selectedProject?.name ?? "Immortality"
    }

    init(data: AppData = AppData(), defaults: UserDefaults = .standard, autoRefresh: Bool = true) {
        self.data = data
        self.defaults = defaults
        preferences = defaults.data(forKey: "projectLibraryPreferences.v1")
            .flatMap { try? JSONDecoder().decode(LibraryPreferences.self, from: $0) } ?? LibraryPreferences()
        refresh()
        if autoRefresh {
            timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                Task { @MainActor [weak self] in self?.checkForChanges() }
            }
        }
    }
    deinit { timer?.invalidate() }

    private func preferenceKey(_ topic: ViewerTopic) -> String {
        (selectedProjectID ?? "") + ":" + topic.id
    }

    func values(for topic: ViewerTopic) -> [String: String] {
        guard let project = selectedProject else { return [:] }
        let defaults = Dictionary(uniqueKeysWithValues: project.fields.map { ($0.name, $0.default) })
        // A new topic opens its first available combination; later choices may be missing.
        let first = topic.file(values: topic.resolvedValues(defaults, fields: project.fields))?.values ?? topic.files.sorted { a, b in
            for field in project.fields {
                let left = field.options.firstIndex(of: a.values[field.name] ?? "") ?? 0
                let right = field.options.firstIndex(of: b.values[field.name] ?? "") ?? 0
                if left != right { return left < right }
            }
            return a.id < b.id
        }.first?.values ?? defaults
        let stored = preferences.variants[preferenceKey(topic)] ?? first
        return topic.resolvedValues(stored, fields: project.fields)
    }

    func fields(for topic: ViewerTopic) -> [ProjectField] {
        let selected = values(for: topic)
        return selectedProject?.fields.filter { selected[$0.name] != nil } ?? []
    }

    func selectionDescription(for topic: ViewerTopic) -> String {
        let selected = values(for: topic)
        return selectedProject?.fields.compactMap { selected[$0.name] }.joined(separator: " · ") ?? ""
    }

    func cycle(_ field: ProjectField, for topic: ViewerTopic) {
        let current = values(for: topic)
        guard current[field.name] != nil else { return }
        // Keep remembered choices for temporarily hidden fields. They return
        // when the user cycles back to a branch where those fields apply.
        var chosen = preferences.variants[preferenceKey(topic)] ?? [:]
        chosen.merge(current) { _, selected in selected }
        let index = field.options.firstIndex(of: chosen[field.name] ?? field.default) ?? 0
        chosen[field.name] = field.options[(index + 1) % field.options.count]
        preferences.variants[preferenceKey(topic)] = chosen
        selectionRevision += 1
        selectedID = topic.id
    }

    func toggleFolder(_ id: String) {
        if !expandedFolders.insert(id).inserted { expandedFolders.remove(id) }
        if let project = selectedProjectID { preferences.expanded[project] = Array(expandedFolders) }
        savePreferences()
    }

    /// Toolbar Refresh: like `refresh`, but also reopens the selected video from disk.
    func reload() {
        stopVideo()
        refresh()
    }

    func refresh() {
        refreshing = true
        defer { refreshing = false }
        do {
            let updated = try data.projects()
            projects = updated
            restoreProjectSelection()
            catalogStamp = data.catalogFingerprint()
        } catch {
            projects = []
            selectedID = nil
            document = nil
            image = nil
            stopVideo()
            self.error = error.localizedDescription
        }
    }

    func copySource(to pasteboard: NSPasteboard = .general) throws {
        guard let file = selectedFile else {
            throw CatalogError("Select a document to copy its TeX source.")
        }
        // Finish reading before touching the clipboard so read failures preserve it.
        let text = try data.sourceText(for: file)
        pasteboard.clearContents()
        guard pasteboard.setString(text, forType: .string) else {
            throw CatalogError("Could not copy the TeX source to the clipboard.")
        }
    }

    func copyPDF(to pasteboard: NSPasteboard = .general) throws {
        guard let file = selectedFile, file.kind == .pdf else {
            throw CatalogError("Select a PDF document to copy it.")
        }
        // macOS PDFKit/AppKit viewers may prefer a raster flavor when offered
        // several representations. Publish only the original PDF file URL so
        // paste targets receive the PDF file itself.
        let fileURL = file.url
        pasteboard.clearContents()
        guard pasteboard.writeObjects([fileURL as NSURL]) else {
            throw CatalogError("Could not copy the PDF to the clipboard.")
        }
    }

    func selectProject(_ id: String) {
        guard selectedProjectID == nil, projects.contains(where: { $0.id == id }) else { return }
        // Every window chooses explicitly, while restoring that project's last-used view.
        preferences = defaults.data(forKey: preferencesKey)
            .flatMap { try? JSONDecoder().decode(LibraryPreferences.self, from: $0) } ?? LibraryPreferences()
        refreshing = true
        selectedProjectID = id
        restoreProjectSelection()
        refreshing = false
    }

    private func restoreProjectSelection() {
        guard let project = selectedProject else {
            selectedID = nil
            expandedFolders = []
            savePreferences()
            loadSelection()
            return
        }
        let wanted = preferences.topics[project.id]
        selectedID = project.topics.first { $0.id == wanted }?.id ?? project.topics.first?.id
        expandedFolders = Set(preferences.expanded[project.id] ?? [])
        // Keep the selected topic visible on first use of a project.
        if preferences.expanded[project.id] == nil || wanted != selectedID, let topic = selectedTopic {
            let parts = topic.folder.split(separator: "/")
            for i in parts.indices {
                expandedFolders.insert("folder:" + parts[...i].joined(separator: "/"))
            }
        }
        preferences.topics[project.id] = selectedID
        savePreferences()
        loadSelection()
    }

    private func savePreferences() {
        guard let project = selectedProjectID, selectedProject != nil else { return }
        // Other windows may have saved another project since this window opened.
        var merged = defaults.data(forKey: preferencesKey)
            .flatMap { try? JSONDecoder().decode(LibraryPreferences.self, from: $0) } ?? LibraryPreferences()
        merged.topics[project] = preferences.topics[project]
        merged.expanded[project] = preferences.expanded[project]
        for (key, value) in preferences.variants where key.hasPrefix(project + ":") {
            merged.variants[key] = value
        }
        if let encoded = try? JSONEncoder().encode(merged) { defaults.set(encoded, forKey: preferencesKey) }
    }

    private func stopVideo() {
        player?.pause()
        player = nil
        playerURL = nil
    }

    private func loadSelection() {
        // Catalog reloads re-run this; keep an already-open video playing rather than restarting it.
        let keepVideo = selectedFile.map {
            $0.kind == .video && $0.url == playerURL && FileManager.default.fileExists(atPath: $0.url.path)
        } ?? false
        if !keepVideo { stopVideo() }
        document = nil
        image = nil
        error = nil
        emptyTitle = selectedProject == nil ? "Project unavailable" : "No topics yet"
        emptyDetail = selectedProject == nil
            ? "This project's catalog entry is no longer available. Open a new window to choose another project."
            : "Add a document entry to this project to get started."
        guard let topic = selectedTopic else { fileStamp = ""; return }
        emptyTitle = "No file for this combination"
        emptyDetail = [topic.name, selectionDescription(for: topic)].filter { !$0.isEmpty }.joined(separator: " · ")
        guard let file = selectedFile else { fileStamp = ""; return }
        fileStamp = data.fileFingerprint(file.url)
        guard FileManager.default.fileExists(atPath: file.url.path) else {
            emptyTitle = "Document not available yet"
            return
        }
        switch file.kind {
        case .pdf:
            guard let loaded = PDFDocument(url: file.url), loaded.pageCount > 0 else {
                error = "Could not open PDF: \(file.relativePath)"; return
            }
            document = loaded
        case .png:
            guard let loaded = NSImage(contentsOf: file.url), loaded.isValid else {
                error = "Could not open image: \(file.relativePath)"; return
            }
            image = loaded
        case .video:
            guard !keepVideo else { return }
            let asset = AVURLAsset(url: file.url)
            player = AVPlayer(playerItem: AVPlayerItem(asset: asset))
            playerURL = file.url
        }
    }

    func checkForChanges() {
        if data.catalogFingerprint() != catalogStamp { refresh() }
        // Videos are not polled: reloading would restart playback. Use Refresh after replacing one.
        else if let file = selectedFile, file.kind != .video, data.fileFingerprint(file.url) != fileStamp { loadSelection() }
    }
}
