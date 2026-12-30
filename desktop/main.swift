// GigLedger for the Mac: a window onto the same local web UI your phone uses.
// If the background service (gigledger/service.py) is installed, it uses that,
// and quitting leaves it running. Otherwise it starts the server itself, and
// Quit stops it. It also checks that your phone can get in.
import Cocoa
import WebKit

let home = URL(string: "http://127.0.0.1:8020/")!
let project = URL(fileURLWithPath: Bundle.main.object(forInfoDictionaryKey: "GigLedgerProject") as! String)
let dataDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/GigLedger")
let hasService = FileManager.default.fileExists(atPath: FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/LaunchAgents/local.gigledger.web.plist").path)
let logFile = dataDir.appendingPathComponent(hasService ? "service.log" : "app.log")

final class App: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?   // only if this app started it
    var quitting = false
    var saved: URL?        // the download in progress

    func applicationDidFinishLaunching(_: Notification) {
        buildMenu()
        web = WKWebView(frame: .zero)
        web.uiDelegate = self
        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "GigLedger"
        window.subtitle = "Starting…"
        window.contentMinSize = NSSize(width: 360, height: 480)
        window.contentView = web
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("wide")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        connect()
    }

    // MARK: server

    func connect() {
        ask(home) { status in
            if status != 200 && !hasService { self.startServer() }
            self.waitForServer(tries: 40)
        }
    }

    func startServer() {
        let p = Process()
        p.executableURL = project.appendingPathComponent(".venv/bin/python")
        p.arguments = ["-m", "gigledger.web", "--no-browser"]
        p.currentDirectoryURL = project
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        FileManager.default.createFile(atPath: logFile.path, contents: nil, attributes: [.posixPermissions: 0o600])
        if let log = try? FileHandle(forWritingTo: logFile) {
            p.standardOutput = log
            p.standardError = log
        }
        p.terminationHandler = { _ in
            DispatchQueue.main.async {
                guard self.server != nil, !self.quitting else { return }
                self.server = nil
                self.failed("GigLedger's server stopped.")
            }
        }
        do {
            try p.run()
            server = p
        } catch {
            failed("Couldn't start the server: \(error.localizedDescription)")
        }
    }

    func waitForServer(tries: Int) {
        ask(home) { status in
            if status == 200 {
                self.web.load(URLRequest(url: home))
                self.checkPhone()
            } else if self.server == nil && !hasService {
                return  // already reported
            } else if tries > 0 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForServer(tries: tries - 1) }
            } else {
                self.failed("GigLedger's server isn't answering.")
            }
        }
    }

    func failed(_ message: String) {
        window.subtitle = "Not running"
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = message
        let log = (try? String(contentsOf: logFile, encoding: .utf8)) ?? ""
        alert.informativeText = log.isEmpty ? "Project folder: \(project.path)" : String(log.suffix(600))
        alert.addButton(withTitle: "Try Again")
        alert.addButton(withTitle: "Quit")
        if alert.runModal() == .alertFirstButtonReturn { connect() } else { NSApp.terminate(nil) }
    }

    /// Load the page the way the phone does, through Tailscale's private address.
    @objc func checkPhone() {
        guard let data = try? Data(contentsOf: dataDir.appendingPathComponent("phone.json")),
              let settings = try? JSONSerialization.jsonObject(with: data) as? [String: String],
              let host = settings["host"], let url = URL(string: "https://\(host):8443/") else {
            window.subtitle = "Phone access is off"
            return
        }
        window.subtitle = "Checking phone access…"
        ask(url, timeout: 30) { status in
            switch status {
            case 200: self.window.subtitle = "Phone access is working"
            case 0: self.window.subtitle = "Phone can't connect: is Tailscale on?"
            default: self.window.subtitle = "Phone can't connect (HTTP \(status))"
            }
        }
    }

    /// The HTTP status, or 0 if nothing answered. Always calls back on the main thread.
    func ask(_ url: URL, timeout: TimeInterval = 3, _ done: @escaping (Int) -> Void) {
        let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        URLSession.shared.dataTask(with: request) { _, response, _ in
            DispatchQueue.main.async { done((response as? HTTPURLResponse)?.statusCode ?? 0) }
        }.resume()
    }

    // MARK: web view

    /// The Delete button's "are you sure?". Without this, WebKit answers no.
    func webView(_: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame _: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Delete").hasDestructiveAction = true
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertSecondButtonReturn) }
    }

    /// Only GigLedger's own pages open here. Links to other sites, like a gas
    /// station's, open in your browser.
    func webView(_: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        if action.shouldPerformDownload, url?.host == home.host, url?.port == home.port { return decisionHandler(.download) }
        if let url, url.scheme == "https", action.navigationType == .linkActivated {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(url?.scheme == home.scheme && url?.host == home.host && url?.port == home.port ? .allow : .cancel)
    }

    // MARK: window and menus

    @objc func reload() {
        web.load(URLRequest(url: web.url ?? home))
        checkPhone()
    }

    @objc func showWindow() { window.makeKeyAndOrderFront(nil) }

    func applicationShouldHandleReopen(_: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { showWindow() }
        return true
    }

    func applicationWillTerminate(_: Notification) {
        quitting = true
        if let server, server.isRunning {
            server.terminate()
            server.waitUntilExit()
        }
    }

    func buildMenu() {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) {
            let item = NSMenuItem()
            item.submenu = NSMenu(title: title)
            items.forEach { item.submenu!.addItem($0) }
            bar.addItem(item)
        }
        func item(_ title: String, _ action: Selector, _ key: String) -> NSMenuItem {
            NSMenuItem(title: title, action: action, keyEquivalent: key)
        }
        menu("GigLedger", [item("Hide GigLedger", #selector(NSApplication.hide(_:)), "h"),
                           item("Quit GigLedger", #selector(NSApplication.terminate(_:)), "q")])
        menu("Edit", [item("Undo", Selector(("undo:")), "z"), item("Cut", #selector(NSText.cut(_:)), "x"),
                      item("Copy", #selector(NSText.copy(_:)), "c"), item("Paste", #selector(NSText.paste(_:)), "v"),
                      item("Select All", #selector(NSText.selectAll(_:)), "a")])
        menu("Window", [item("Reload", #selector(reload), "r"), item("Check Phone Access", #selector(checkPhone), ""),
                        item("Show GigLedger", #selector(showWindow), "0"),
                        item("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = bar
    }
}

/// Exports go to Downloads, and are then shown in Finder.
extension App: WKDownloadDelegate {
    func webView(_: WKWebView, navigationAction _: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }

    func download(_: WKDownload, decideDestinationUsing _: URLResponse, suggestedFilename name: String, completionHandler: @escaping (URL?) -> Void) {
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        let base = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
        var file = folder.appendingPathComponent(name), n = 2
        while FileManager.default.fileExists(atPath: file.path) {  // never replace one
            file = folder.appendingPathComponent("\(base) \(n).\(ext)")
            n += 1
        }
        saved = file
        completionHandler(file)
    }

    func downloadDidFinish(_: WKDownload) {
        if let saved { NSWorkspace.shared.activateFileViewerSelecting([saved]) }
    }

    func download(_: WKDownload, didFailWithError error: Error, resumeData _: Data?) {
        let alert = NSAlert()
        alert.messageText = "The download didn't finish"
        alert.informativeText = error.localizedDescription
        alert.beginSheetModal(for: window)
    }
}

let delegate = App()
NSApplication.shared.delegate = delegate
NSApplication.shared.setActivationPolicy(.regular)
NSApplication.shared.run()
