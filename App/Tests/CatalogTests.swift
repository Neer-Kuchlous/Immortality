import Foundation
import AppKit

@main
struct CatalogTests {
    @MainActor static func main() throws {
        let root = URL(fileURLWithPath: CommandLine.arguments[1])
        let data = AppData(directory: root)
        let projects = try data.projects()
        precondition(projects.count == 5)
        let notes = projects.first { $0.name == "Notes" }!
        let other = projects.first { $0.name == "Research" }!
        precondition(notes.fields.count == 2 && other.fields.count == 3)
        precondition(notes.topics.count == 1 && other.topics.count == 1)
        let tree = LibraryNode.tree(notes.topics)
        precondition(tree.count == 1 && tree[0].topic == nil && tree[0].name == "IMO")
        precondition(LibraryNode.visibleRows(tree, expanded: []).count == 1)
        precondition(LibraryNode.visibleRows(tree, expanded: ["folder:IMO"]).count == 2)
        let suite = "Immortality.tests." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let nullable = projects.first { $0.name == "Nullable" }!
        let variants = Backend(data: data, defaults: defaults, autoRefresh: false)
        variants.selectProject(nullable.id)
        let algebra = variants.selectedTopic!
        precondition(algebra.name == "Algebra" && variants.fields(for: algebra).count == 2)
        variants.cycle(nullable.fields[1], for: algebra)
        precondition(variants.values(for: algebra)["field_2"] == "Solution")
        variants.cycle(nullable.fields[0], for: algebra)
        precondition(variants.values(for: algebra) == ["field_1": "Exercise"])
        precondition(variants.fields(for: algebra).map(\.name) == ["field_1"])
        precondition(variants.selectedFile != nil && variants.selectionDescription(for: algebra) == "Exercise")
        variants.cycle(nullable.fields[1], for: algebra) // Hidden fields cannot be cycled.
        precondition(variants.values(for: algebra) == ["field_1": "Exercise"])
        variants.refresh()
        precondition(variants.values(for: algebra) == ["field_1": "Exercise"])
        variants.cycle(nullable.fields[0], for: algebra)
        precondition(variants.values(for: algebra) == ["field_1": "LongList"])
        variants.cycle(nullable.fields[0], for: algebra)
        precondition(variants.selectedFile == nil) // Missing enum combinations still work.
        variants.cycle(nullable.fields[0], for: algebra)
        precondition(variants.values(for: algebra) == ["field_1": "Derivation", "field_2": "Solution"])
        let standalone = nullable.topics.first { $0.name == "Standalone" }!
        variants.selectedID = standalone.id
        precondition(variants.values(for: standalone).isEmpty && variants.fields(for: standalone).isEmpty)
        precondition(variants.selectedFile != nil && variants.selectionDescription(for: standalone).isEmpty)
        let reopened = Backend(data: data, defaults: defaults, autoRefresh: false)
        reopened.selectProject(nullable.id)
        precondition(reopened.selectedID == standalone.id && reopened.selectedFile != nil)
        let firstNull = nullable.topics.first { $0.name == "First null" }!
        variants.selectedID = firstNull.id
        precondition(variants.fields(for: firstNull).map(\.name) == ["field_2"])
        variants.cycle(nullable.fields[1], for: firstNull)
        precondition(variants.values(for: firstNull) == ["field_2": "Solution"])
        let optimization = projects.first { $0.name == "Optimization" }!
        precondition(optimization.fields.isEmpty)
        let vessel = Backend(data: data, defaults: defaults, autoRefresh: false)
        vessel.selectProject(optimization.id)
        precondition(vessel.values(for: vessel.selectedTopic!).isEmpty)
        precondition(vessel.document != nil && vessel.selectedFile != nil)
        precondition(vessel.expandedFolders.contains("folder:Vessel"))
        let vesselTree = LibraryNode.tree(optimization.topics)
        precondition(vesselTree.count == 1 && vesselTree[0].name == "Vessel")
        precondition(vesselTree[0].children[0].name == "Vessel Optimization")
        vessel.refresh()
        precondition(vessel.document != nil && vessel.selectionDescription(for: vessel.selectedTopic!).isEmpty)
        // Video rows open an AVPlayer that survives catalog reloads; explicit reload reopens it.
        let videos = projects.first { $0.name == "Videos" }!
        let clip = Backend(data: data, defaults: defaults, autoRefresh: false)
        clip.selectProject(videos.id)
        precondition(clip.selectedFile?.kind == .video && clip.document == nil && clip.image == nil)
        let firstPlayer = clip.player!
        clip.refresh()
        precondition(clip.player === firstPlayer)
        clip.reload()
        precondition(clip.player != nil && clip.player !== firstPlayer)
        let backend = Backend(data: data, defaults: defaults, autoRefresh: false)
        precondition(backend.selectedProjectID == nil && backend.selectedTopic == nil && backend.document == nil)
        let clipboard = NSPasteboard.withUniqueName()
        defer { clipboard.releaseGlobally() }
        clipboard.setString("Keep this clipboard value", forType: .string)
        do { try backend.copySource(to: clipboard); preconditionFailure("Copied without a selection") } catch {}
        precondition(clipboard.string(forType: .string) == "Keep this clipboard value")
        backend.refresh()
        precondition(backend.selectedProjectID == nil)
        backend.selectProject("missing")
        precondition(backend.selectedProjectID == nil)
        backend.selectProject(notes.id)
        let topic = backend.selectedTopic!
        precondition(backend.selectedFile != nil && backend.document != nil)
        // Verify exact source text, fresh reads, and selection-specific UUIDs on
        // a private pasteboard without changing the user's clipboard.
        let sources = root.appendingPathComponent("tex", isDirectory: true)
        try FileManager.default.createDirectory(at: sources, withIntermediateDirectories: true)
        let mainSource = sources.appendingPathComponent("\(backend.selectedFile!.id).tex")
        let raw = "% Unicode λ and whitespace\r\n\\usenugget{00000000-0000-0000-0000-000000000001}\n\\input{Constants.tex}\n  \n"
        try raw.write(to: mainSource, atomically: true, encoding: .utf8)
        try backend.copySource(to: clipboard)
        precondition(clipboard.string(forType: .string) == raw)
        try (raw + "% edited\n").write(to: mainSource, atomically: true, encoding: .utf8)
        try backend.copySource(to: clipboard)
        precondition(clipboard.string(forType: .string) == raw + "% edited\n")
        backend.cycle(notes.fields[1], for: topic)
        precondition(backend.selectedFile != nil && backend.document == nil)
        let solutionSource = sources.appendingPathComponent("\(backend.selectedFile!.id).tex")
        precondition(solutionSource != mainSource)
        let solutionText = "\\solutionentry{00000000-0000-0000-0000-000000000002}\n"
        try solutionText.write(to: solutionSource, atomically: true, encoding: .utf8)
        try backend.copySource(to: clipboard)
        precondition(clipboard.string(forType: .string) == solutionText)
        try FileManager.default.removeItem(at: solutionSource)
        do { try backend.copySource(to: clipboard); preconditionFailure("Copied a missing source") } catch {}
        precondition(clipboard.string(forType: .string) == solutionText && backend.error == nil)
        backend.cycle(notes.fields[1], for: topic) // Restore the original main variant.
        backend.cycle(notes.fields[0], for: topic)
        precondition(backend.values(for: topic)["field_1"] == "Exercise")
        precondition(backend.selectedFile == nil && backend.document == nil && backend.error == nil)
        precondition(backend.emptyTitle == "No file for this combination")
        backend.cycle(notes.fields[1], for: topic)
        precondition(backend.values(for: topic)["field_2"] == "Solution")
        backend.refresh()
        precondition(backend.values(for: topic)["field_1"] == "Exercise")
        backend.toggleFolder("folder:IMO")
        let expanded = backend.expandedFolders
        backend.selectProject(other.id)
        precondition(backend.selectedProjectID == notes.id) // A window stays with its chosen project.
        let research = Backend(data: data, defaults: defaults, autoRefresh: false)
        precondition(research.selectedProjectID == nil)
        research.selectProject(other.id)
        precondition(research.selectedProject!.fields.count == 3)
        research.cycle(other.fields[2], for: research.selectedTopic!)
        backend.refresh()
        precondition(backend.expandedFolders == expanded)
        precondition(backend.values(for: topic)["field_1"] == "Exercise")
        let restored = Backend(data: data, defaults: defaults, autoRefresh: false)
        precondition(restored.selectedProjectID == nil && restored.document == nil)
        restored.selectProject(notes.id)
        precondition(restored.selectedProjectID == notes.id && restored.selectedID == topic.id)
        precondition(restored.values(for: topic)["field_2"] == "Solution")
        precondition(restored.expandedFolders == expanded)
        for _ in 0..<3 { restored.cycle(notes.fields[0], for: topic) }
        precondition(backend.values(for: topic)["field_1"] == "Exercise") // Same-project windows are independent.
        let researchRestored = Backend(data: data, defaults: defaults, autoRefresh: false)
        researchRestored.selectProject(other.id)
        precondition(researchRestored.values(for: researchRestored.selectedTopic!)["field_3"] == "Last")
        precondition(restored.values(for: topic)["field_1"] == "Derivation")
        precondition(restored.selectedFile != nil && restored.document == nil)
        precondition(restored.emptyTitle == "Document not available yet")
        let missingURL = restored.selectedFile!.url
        let mainURL = topic.files.first { $0.values["field_2"] == "Main" }!.url
        try FileManager.default.copyItem(at: mainURL, to: missingURL)
        restored.checkForChanges()
        precondition(restored.document != nil)
        try FileManager.default.removeItem(at: missingURL)
        restored.checkForChanges()
        precondition(restored.document == nil && restored.error == nil)
        // A temporary catalog failure must not switch a window to another project.
        let catalogURL = root.appendingPathComponent("db/content.db")
        let backupURL = root.appendingPathComponent("db/catalog-paused.db")
        try FileManager.default.moveItem(at: catalogURL, to: backupURL)
        restored.refresh()
        precondition(restored.error != nil && restored.selectedProjectID == notes.id)
        try FileManager.default.moveItem(at: backupURL, to: catalogURL)
        restored.refresh()
        precondition(restored.error == nil && restored.selectedProjectID == notes.id)
        // Invalid enum metadata is detected rather than interpolated into SQL.
        let invalid = ProjectSchema(version: 1, fields: [ProjectField(name: "field_1; DROP TABLE projects", options: ["x"], default: "x")])
        do { try invalid.validate(); preconditionFailure("Unsafe field was accepted") } catch {}
        print("PASS: raw TeX clipboard copying, video playback persistence, explicit project choice, locked project windows, independent window selections, shared preference preservation, catalog recovery, fields, missing files, and refresh")
    }
}
