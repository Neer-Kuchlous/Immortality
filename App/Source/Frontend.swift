import SwiftUI
import PDFKit
import AVKit

@main
struct ImmortalityApp: App {
    init() {
        NSWindow.allowsAutomaticWindowTabbing = false
    }

    var body: some Scene {
        WindowGroup("Immortality", id: "project") {
            Viewer()
        }
        .commands { ProjectWindowCommands() }
    }
}

private struct ProjectWindowCommands: Commands {
    @Environment(\.openWindow) private var openWindow

    var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("New Project Window") { openWindow(id: "project") }
                .keyboardShortcut("n", modifiers: .command)
        }
    }
}

private struct Viewer: View {
    @StateObject private var backend = Backend()
    @State private var copyError: String?

    var body: some View {
        Group {
            if backend.selectedProjectID == nil {
                projectPicker
            } else {
                projectViewer
            }
        }
        .frame(minWidth: 740, idealWidth: 1100, minHeight: 500, idealHeight: 760)
        .navigationTitle(backend.title)
        .toolbar {
            ToolbarItemGroup {
                Button(action: backend.reload) { Label("Refresh", systemImage: "arrow.clockwise") }
                    .help("Refresh projects and reload the selected document")
                    .keyboardShortcut("r", modifiers: .command)
                Button {
                    do { try backend.copySource() }
                    catch { copyError = error.localizedDescription }
                } label: {
                    Label("Copy TeX source", systemImage: "square.on.square")
                        .labelStyle(.iconOnly)
                }
                .help("Copy the selected document's TeX source")
                .accessibilityLabel("Copy TeX source")
                .disabled(backend.selectedFile == nil || backend.selectedFile?.kind == .video)
                Button {
                    do { try backend.copyPDF() }
                    catch { copyError = error.localizedDescription }
                } label: {
                    Label("Copy PDF", systemImage: "doc.on.doc")
                        .labelStyle(.iconOnly)
                        .foregroundStyle(.secondary)
                }
                .help("Copy the selected PDF")
                .accessibilityLabel("Copy PDF")
                .disabled(backend.selectedFile?.kind != .pdf)
            }
        }
        .alert("Unable to copy file", isPresented: Binding(
            get: { copyError != nil },
            set: { if !$0 { copyError = nil } }
        )) {
            Button("OK", role: .cancel) { copyError = nil }
        } message: {
            Text(copyError ?? "")
        }
    }

    private var projectPicker: some View {
        VStack(spacing: 20) {
            Image(systemName: "books.vertical").font(.system(size: 40)).foregroundColor(.secondary)
            if let error = backend.error {
                placeholder("Unable to load projects", detail: error, symbol: "exclamationmark.triangle")
            } else if backend.projects.isEmpty {
                placeholder("No projects yet", detail: "Add a project to the library to get started.", symbol: "folder")
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(backend.projects) { project in
                            Button { backend.selectProject(project.id) } label: {
                                HStack(spacing: 14) {
                                    Image(systemName: "folder.fill").foregroundColor(.accentColor)
                                    Text(project.name).font(.headline)
                                    Spacer()
                                    Image(systemName: "chevron.right").foregroundColor(.secondary)
                                }
                                .padding(18)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 10))
                            .accessibilityLabel("Open \(project.name)")
                        }
                    }
                    .padding(4)
                }
                .frame(maxWidth: 440, maxHeight: 340)
            }
            Text("⌘N opens another project window.").font(.callout).foregroundColor(.secondary)
        }
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var projectViewer: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 0) {
                List(selection: $backend.selectedID) {
                    ForEach(LibraryNode.visibleRows(
                        LibraryNode.tree(backend.selectedProject?.topics ?? []), expanded: backend.expandedFolders
                    )) { row in
                        if let topic = row.node.topic {
                            topicRow(topic)
                                .padding(.leading, CGFloat(row.depth) * 14)
                                .tag(topic.id)
                        } else {
                            Button { backend.toggleFolder(row.id) } label: {
                                HStack(spacing: 6) {
                                    Image(systemName: backend.expandedFolders.contains(row.id) ? "chevron.down" : "chevron.right")
                                        .font(.system(size: 9, weight: .semibold)).frame(width: 10)
                                    Label(row.node.name, systemImage: backend.expandedFolders.contains(row.id) ? "folder.fill" : "folder")
                                    Spacer(minLength: 0)
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .padding(.leading, CGFloat(row.depth) * 14)
                            .accessibilityLabel("\(backend.expandedFolders.contains(row.id) ? "Collapse" : "Expand") \(row.node.name)")
                        }
                    }
                }
            }
            .frame(minWidth: 240, idealWidth: 300, maxWidth: 520)
            ZStack {
                Color(NSColor.textBackgroundColor)
                if let error = backend.error {
                    placeholder("Unable to display file", detail: error, symbol: "exclamationmark.triangle")
                } else if let document = backend.document {
                    PDFViewer(document: document)
                        // Rebuild PDFKit's view and link interaction state after each reload.
                        .id(ObjectIdentifier(document))
                } else if let image = backend.image {
                    ImageViewer(image: image)
                } else if let player = backend.player {
                    VideoViewer(player: player)
                        .id(ObjectIdentifier(player))
                } else {
                    placeholder(backend.emptyTitle, detail: backend.emptyDetail, symbol: "doc")
                }
            }
            .frame(minWidth: 460, maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func topicRow(_ topic: ViewerTopic) -> some View {
        HStack(spacing: 6) {
            Label(topic.name, systemImage: "doc.richtext")
                .lineLimit(1)
            Spacer(minLength: 4)
            if !backend.fields(for: topic).isEmpty {
                HStack(spacing: 2) { fieldButtons(topic) }
                    .fixedSize()
            }
        }
        .padding(.vertical, 1)
    }

    @ViewBuilder
    private func fieldButtons(_ topic: ViewerTopic) -> some View {
        ForEach(backend.fields(for: topic)) { field in
            let value = backend.values(for: topic)[field.name] ?? field.default
            let index = field.options.firstIndex(of: value) ?? 0
            Button { backend.cycle(field, for: topic) } label: {
                FieldDots(count: field.options.count, selectedIndex: index)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("\(topic.name), \(field.label)")
            .accessibilityValue(value)
            .accessibilityHint("Cycle to the next value")
        }
    }

    private func placeholder(_ title: String, detail: String, symbol: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: symbol).font(.largeTitle).foregroundColor(.secondary)
            Text(title).font(.headline)
            Text(detail).foregroundColor(.secondary).multilineTextAlignment(.center).textSelection(.enabled)
        }
        .padding(32).frame(maxWidth: 540)
    }
}

private struct FieldDots: View {
    let count: Int
    let selectedIndex: Int
    @State private var isHovered = false

    // Match the Draft assets: pairs start at the left, squares at the upper
    // right, and other polygons at the top. Increasing indices go clockwise.
    private var radius: CGFloat { max(7, CGFloat(count) * 0.95) }
    private func offset(for index: Int) -> CGSize {
        guard count > 1 else { return .zero }
        let start: Double = count == 2 ? .pi : (count == 4 ? -.pi / 4 : -.pi / 2)
        let angle: Double = start + 2 * .pi * Double(index) / Double(count)
        return CGSize(width: radius * CGFloat(cos(angle)), height: radius * CGFloat(sin(angle)))
    }

    var body: some View {
        ZStack {
            ForEach(0..<count, id: \.self) { index in
                Circle()
                    .fill(index == selectedIndex ? Color.black : Color(white: 0.65))
                    .frame(width: 4.5, height: 4.5)
                    .offset(offset(for: index))
            }
        }
        .frame(width: radius * 2 + 12, height: radius * 2 + 10)
        .overlay {
            RoundedRectangle(cornerRadius: 4)
                .strokeBorder(isHovered ? Color.black : Color.clear, lineWidth: 1)
                .allowsHitTesting(false)
        }
        .contentShape(Rectangle())
        .onHover { isHovered = $0 }
        .accessibilityHidden(true)
    }
}

private struct VideoViewer: NSViewRepresentable {
    let player: AVPlayer

    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .floating
        view.showsFullScreenToggleButton = true
        view.allowsPictureInPicturePlayback = true
        view.player = player
        return view
    }

    func updateNSView(_ view: AVPlayerView, context: Context) {
        if view.player !== player { view.player = player }
    }

    static func dismantleNSView(_ view: AVPlayerView, coordinator: ()) {
        view.player?.pause()
        view.player = nil
    }
}

private struct PDFViewer: NSViewRepresentable {
    let document: PDFDocument

    func makeNSView(context: Context) -> PinchPDFView {
        let view = PinchPDFView()
        view.minScaleFactor = 0.05
        view.maxScaleFactor = 20
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        view.load(document)
        return view
    }

    func updateNSView(_ view: PinchPDFView, context: Context) {
        if view.document !== document {
            view.load(document)
        }
    }
}

// Fit each newly selected document to the viewport width after layout.
// Manual pinch zoom remains in effect until another document is selected.
private final class PinchPDFView: PDFView {
    private var fitsWidth = true
    private var fittedWidth: CGFloat = 0
    private var fitting = false

    func load(_ newDocument: PDFDocument) {
        autoScales = false
        fitsWidth = true
        fittedWidth = 0
        document = newDocument
        needsLayout = true
        DispatchQueue.main.async { [weak self, weak newDocument] in
            guard let self, self.document === newDocument else { return }
            self.layoutSubtreeIfNeeded()
            self.fitWidthIfNeeded()
        }
    }

    override func layout() {
        super.layout()
        fitWidthIfNeeded()
    }

    private func fitWidthIfNeeded() {
        guard fitsWidth, !fitting, let page = document?.page(at: 0),
              bounds.width > 0, bounds.height > 0 else { return }
        let viewportWidth = documentView?.enclosingScrollView?.contentSize.width ?? bounds.width
        let margins = displaysPageBreaks ? pageBreakMargins.left + pageBreakMargins.right : 0
        let width = viewportWidth - margins
        guard width > 0, abs(width - fittedWidth) > 0.5 else { return }
        let pageBounds = page.bounds(for: displayBox)
        let pageWidth = page.rotation % 180 == 0 ? pageBounds.width : pageBounds.height
        guard pageWidth > 0 else { return }
        fitting = true
        fittedWidth = width
        scaleFactor = min(maxScaleFactor, max(minScaleFactor, width / pageWidth))
        fitting = false
    }

    override func magnify(with event: NSEvent) {
        fitsWidth = false
        super.magnify(with: event)
    }
}

private struct ImageViewer: NSViewRepresentable {
    let image: NSImage

    func makeNSView(context: Context) -> PinchImageView {
        let view = PinchImageView()
        view.hasHorizontalScroller = true
        view.hasVerticalScroller = true
        view.autohidesScrollers = true
        view.allowsMagnification = true
        view.minMagnification = 0.05
        view.maxMagnification = 20
        view.backgroundColor = .textBackgroundColor
        view.setImage(image)
        return view
    }

    func updateNSView(_ view: PinchImageView, context: Context) {
        view.setImage(image)
    }
}

private final class PinchImageView: NSScrollView {
    private let imageView = NSImageView()
    private var needsInitialFit = false
    private var fitsWindow = true
    private var lastViewportSize = NSSize.zero

    func setImage(_ image: NSImage) {
        guard imageView.image !== image else { return }
        imageView.image = image
        imageView.imageScaling = .scaleNone
        imageView.frame = NSRect(origin: .zero, size: image.size)
        documentView = imageView
        needsInitialFit = true
        fitsWindow = true
        needsLayout = true
    }

    override func layout() {
        super.layout()
        let viewport = contentSize
        guard let image = imageView.image, image.size.width > 0, image.size.height > 0,
              viewport.width > 0, viewport.height > 0 else { return }
        if needsInitialFit || (fitsWindow && viewport != lastViewportSize) {
            needsInitialFit = false
            lastViewportSize = viewport
            let scale = min(viewport.width / image.size.width, viewport.height / image.size.height)
            let fitted = max(minMagnification, min(maxMagnification, scale))
            if abs(magnification - fitted) > 0.0001 {
                setMagnification(fitted, centeredAt: NSPoint(x: image.size.width / 2, y: image.size.height / 2))
            }
        }
    }

    override func magnify(with event: NSEvent) {
        fitsWindow = false
        super.magnify(with: event)
    }
}
