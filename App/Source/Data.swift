import Foundation
import SQLite3

struct ProjectField: Codable, Identifiable, Equatable {
    let name: String
    let options: [String]
    var id: String { name }
    var label: String { name }
    /// The first option is the default.
    var `default`: String { options[0] }
}

/// A reusable field set (table `archetypes`). Each topic takes one archetype;
/// one project may mix archetypes. An archetype with no fields is standalone.
struct Archetype {
    let id: String
    let name: String
    let fields: [ProjectField]

    func validate() throws {
        let names = fields.map(\.name)
        guard Set(names).count == names.count,
              names.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) else {
            throw CatalogError("Invalid field names in archetype \(name).")
        }
        for field in fields {
            guard !field.options.isEmpty, Set(field.options).count == field.options.count,
                  field.options.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) else {
                throw CatalogError("Invalid options for \(field.name) in archetype \(name).")
            }
        }
    }
}

struct ViewerFile: Identifiable {
    enum Kind { case pdf, png, video }
    let id: String
    let url: URL
    let relativePath: String
    /// One option per field of the topic's archetype, keyed by field name.
    let values: [String: String]
    var kind: Kind {
        switch url.pathExtension.lowercased() {
        case "png": return .png
        case "mov": return .video
        default: return .pdf
        }
    }
}

struct ViewerTopic: Identifiable {
    let folder: String
    let name: String
    /// The fields of this topic's archetype, in button order.
    let fields: [ProjectField]
    let files: [ViewerFile]
    var id: String { Self.key(folder: folder, name: name) }

    static func key(folder: String, name: String) -> String {
        // JSON prevents ambiguity between names and separator characters.
        String(data: try! JSONEncoder().encode([folder, name]), encoding: .utf8)!
    }

    func file(values: [String: String]) -> ViewerFile? {
        files.first { $0.values == values }
    }

    /// Every field gets a value: the proposed one if it is an option, else the default.
    /// Combinations without a file are kept, so the full cycle of options stays available.
    func resolvedValues(_ proposed: [String: String]) -> [String: String] {
        Dictionary(uniqueKeysWithValues: fields.map { field in
            let value = proposed[field.name] ?? field.default
            return (field.name, field.options.contains(value) ? value : field.default)
        })
    }
}

struct ViewerProject: Identifiable {
    let id: String
    let name: String
    let topics: [ViewerTopic]
}

struct LibraryNode: Identifiable {
    let id: String
    let name: String
    let topic: ViewerTopic?
    let children: [LibraryNode]

    static func tree(_ topics: [ViewerTopic], path: [String] = []) -> [LibraryNode] {
        var folders: [String: [ViewerTopic]] = [:]
        var nodes: [LibraryNode] = []
        for topic in topics {
            let parts = topic.folder.split(separator: "/").map(String.init)
            if parts.count == path.count {
                nodes.append(LibraryNode(id: "topic:" + topic.id, name: topic.name, topic: topic, children: []))
            } else if parts.count > path.count {
                folders[parts[path.count], default: []].append(topic)
            }
        }
        for (name, contents) in folders {
            let nested = path + [name]
            nodes.append(LibraryNode(id: "folder:" + nested.joined(separator: "/"), name: name,
                                     topic: nil, children: tree(contents, path: nested)))
        }
        return nodes.sorted {
            if ($0.topic == nil) != ($1.topic == nil) { return $0.topic == nil }
            return $0.name.localizedStandardCompare($1.name) == .orderedAscending
        }
    }

    struct Row: Identifiable {
        let node: LibraryNode
        let depth: Int
        var id: String { node.id }
    }

    static func visibleRows(_ nodes: [LibraryNode], expanded: Set<String>, depth: Int = 0) -> [Row] {
        nodes.flatMap { node in
            [Row(node: node, depth: depth)] + (expanded.contains(node.id)
                ? visibleRows(node.children, expanded: expanded, depth: depth + 1) : [])
        }
    }
}

struct CatalogError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

private final class CatalogDatabase {
    private var handle: OpaquePointer?

    init(url: URL) throws {
        guard sqlite3_open_v2(url.path, &handle, SQLITE_OPEN_READONLY, nil) == SQLITE_OK else {
            let reason = handle.map { String(cString: sqlite3_errmsg($0)) } ?? "Unknown error"
            sqlite3_close(handle)
            handle = nil
            throw CatalogError("Could not open library database: \(reason)")
        }
        sqlite3_busy_timeout(handle, 1500)
        try execute("PRAGMA foreign_keys=ON")
        try execute("BEGIN")
    }
    deinit { sqlite3_close(handle) }

    func execute(_ sql: String) throws {
        guard sqlite3_exec(handle, sql, nil, nil, nil) == SQLITE_OK else {
            throw CatalogError(String(cString: sqlite3_errmsg(handle)))
        }
    }

    func rows(_ sql: String) throws -> [[String: String]] {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(handle, sql, -1, &statement, nil) == SQLITE_OK else {
            throw CatalogError(String(cString: sqlite3_errmsg(handle)))
        }
        defer { sqlite3_finalize(statement) }
        var rows: [[String: String]] = []
        while true {
            let result = sqlite3_step(statement)
            if result == SQLITE_DONE { break }
            guard result == SQLITE_ROW else { throw CatalogError(String(cString: sqlite3_errmsg(handle))) }
            var row: [String: String] = [:]
            for i in 0..<sqlite3_column_count(statement) {
                if let value = sqlite3_column_text(statement, i) {
                    row[String(cString: sqlite3_column_name(statement, i))] = String(cString: value)
                }
            }
            rows.append(row)
        }
        return rows
    }
}

struct AppData {
    let directory: URL
    init(bundleURL: URL = Bundle.main.bundleURL) {
        // The app bundle sits in the project root, next to Data/.
        directory = bundleURL.deletingLastPathComponent()
            .appendingPathComponent("Data", isDirectory: true)
    }
    init(directory: URL) { self.directory = directory }

    func projects() throws -> [ViewerProject] {
        let db = try CatalogDatabase(url: directory.appendingPathComponent("db/content.db"))
        var archetypes: [String: Archetype] = [:]
        for row in try db.rows("SELECT archetype_id, name, fields_json FROM archetypes") {
            guard let id = row["archetype_id"]?.lowercased(), let name = row["name"],
                  let json = row["fields_json"]?.data(using: .utf8) else {
                throw CatalogError("Invalid archetype record.")
            }
            let archetype = Archetype(id: id, name: name, fields: try JSONDecoder().decode([ProjectField].self, from: json))
            try archetype.validate()
            archetypes[id] = archetype
        }
        return try db.rows("SELECT * FROM projects ORDER BY name COLLATE NOCASE").map { row in
            guard let id = row["project_id"], let name = row["name"], let table = row["table_name"],
                  table.range(of: "^[a-z][a-z0-9_]*$", options: .regularExpression) != nil else {
                throw CatalogError("Invalid project catalog record.")
            }
            var grouped: [String: (folder: String, name: String, archetype: Archetype, files: [ViewerFile])] = [:]
            for file in try db.rows("SELECT * FROM \"\(table)\" ORDER BY folder,topic,file_id") {
                guard let fileID = file["file_id"], UUID(uuidString: fileID) != nil,
                      let folder = file["folder"], let topic = file["topic"], !topic.isEmpty,
                      let relativePath = file["document_path"],
                      ["pdf/\(fileID).pdf", "mov/\(fileID).mov"].contains(relativePath) else {
                    throw CatalogError("Invalid document record in \(name).")
                }
                let url = directory.appendingPathComponent(relativePath).standardizedFileURL
                guard url.resolvingSymlinksInPath().path.hasPrefix(directory.resolvingSymlinksInPath().path + "/") else {
                    throw CatalogError("Document is outside the library: \(relativePath)")
                }
                guard let archetypeID = file["archetype_id"]?.lowercased(), let archetype = archetypes[archetypeID],
                      let json = file["values_json"]?.data(using: .utf8),
                      let values = try? JSONDecoder().decode([String: String].self, from: json),
                      Set(values.keys) == Set(archetype.fields.map(\.name)),
                      archetype.fields.allSatisfy({ $0.options.contains(values[$0.name]!) }) else {
                    throw CatalogError("Invalid archetype values for \(topic).")
                }
                let key = ViewerTopic.key(folder: folder, name: topic)
                if grouped[key] == nil { grouped[key] = (folder, topic, archetype, []) }
                guard grouped[key]!.archetype.id == archetype.id else {
                    throw CatalogError("Files of \(topic) use different archetypes.")
                }
                guard !grouped[key]!.files.contains(where: { $0.values == values }) else {
                    throw CatalogError("Duplicate variant for \(topic).")
                }
                grouped[key]!.files.append(ViewerFile(id: fileID, url: url, relativePath: relativePath, values: values))
            }
            let topics = grouped.values.map {
                ViewerTopic(folder: $0.folder, name: $0.name, fields: $0.archetype.fields, files: $0.files)
            }.sorted {
                if $0.folder != $1.folder { return $0.folder.localizedStandardCompare($1.folder) == .orderedAscending }
                return $0.name.localizedStandardCompare($1.name) == .orderedAscending
            }
            return ViewerProject(id: id, name: name, topics: topics)
        }
    }

    func catalogFingerprint() -> String {
        ["db/content.db", "db/content.db-wal"].map { fileFingerprint(directory.appendingPathComponent($0)) }.joined(separator: ";")
    }

    func sourceText(for file: ViewerFile) throws -> String {
        guard UUID(uuidString: file.id) != nil else {
            throw CatalogError("Invalid document identifier.")
        }
        let source = directory.appendingPathComponent("tex/\(file.id).tex")
        let sourceDirectory = directory.resolvingSymlinksInPath().appendingPathComponent("tex").path + "/"
        guard source.resolvingSymlinksInPath().path.hasPrefix(sourceDirectory) else {
            throw CatalogError("The TeX source is outside the library's source folder.")
        }
        // Read the current file verbatim; do not expand macros or database content.
        return try String(contentsOf: source, encoding: .utf8)
    }

    func fileFingerprint(_ url: URL) -> String {
        guard let values = try? FileManager.default.attributesOfItem(atPath: url.path) else { return "missing" }
        let modified = (values[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        return "\(modified)|\(values[.size] ?? "")|\(values[.systemFileNumber] ?? "")"
    }
}
