// Native macOS shell for Rebasilisk: starts server.py and shows the UI in a WKWebView window.
import Cocoa
import WebKit

let firstPort = 8780

func portOpen(_ port: Int) -> Bool {
    let s = socket(AF_INET, SOCK_STREAM, 0)
    if s < 0 { return false }
    defer { close(s) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = in_port_t(port).bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    return withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            connect(s, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
        }
    }
}

func isRebasilisk(_ port: Int) -> Bool {
    var ok = false
    let sem = DispatchSemaphore(value: 0)
    var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/repos")!)
    req.timeoutInterval = 2
    URLSession.shared.dataTask(with: req) { data, resp, _ in
        if let h = resp as? HTTPURLResponse, h.statusCode == 200, let d = data,
           String(data: d, encoding: .utf8)?.contains("\"workspaces\"") == true { ok = true }
        sem.signal()
    }.resume()
    sem.wait()
    return ok
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var port = firstPort

    func applicationDidFinishLaunching(_ n: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        if #available(macOS 13.3, *) { web.isInspectable = true }
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Rebasilisk"
        window.backgroundColor = NSColor(red: 0.082, green: 0.086, blue: 0.102, alpha: 1)
        window.contentView = web
        window.setFrameAutosaveName("RebasiliskMain")
        if !window.setFrameUsingName("RebasiliskMain") { window.center() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.global().async { self.startServer() }
    }

    func startServer() {
        var chosen: Int? = nil
        var reuse = false
        for p in firstPort..<(firstPort + 10) {
            if portOpen(p) { if isRebasilisk(p) { chosen = p; reuse = true; break } }
            else { chosen = p; break }
        }
        guard let port = chosen else { return fail("No free port between \(firstPort) and \(firstPort + 9).") }
        self.port = port
        if !reuse {
            let res = Bundle.main.resourcePath ?? "."
            let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("Rebasilisk").path
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            p.arguments = ["python3", res + "/server.py"]
            p.currentDirectoryURL = URL(fileURLWithPath: res)
            var env = ProcessInfo.processInfo.environment
            env["PORT"] = String(port)
            env["NO_BROWSER"] = "1"
            env["REBASILISK_CONFIG"] = support + "/config.json"
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + (env["PATH"] ?? "")
            p.environment = env
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            do { try p.run() } catch { return fail("Could not start python3: \(error.localizedDescription)") }
            server = p
        }
        for _ in 0..<80 {
            if portOpen(port) { break }
            if let s = server, !s.isRunning { return fail("The server stopped right after starting. Is python3 installed? (xcode-select --install)") }
            Thread.sleep(forTimeInterval: 0.1)
        }
        DispatchQueue.main.async { self.web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/")!)) }
    }

    func fail(_ msg: String) {
        DispatchQueue.main.async {
            let a = NSAlert()
            a.messageText = "Rebasilisk could not start"
            a.informativeText = msg
            a.runModal()
            NSApp.terminate(nil)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ n: Notification) { server?.terminate() }

    // links that leave the app open in the default browser
    func webView(_ w: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, host != "127.0.0.1", url.scheme?.hasPrefix("http") == true {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }
    func webView(_ w: WKWebView, createWebViewWith c: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // alert / confirm / prompt used by the page
    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.runModal(); completionHandler()
    }
    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }
    func webView(_ w: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.window.initialFirstResponder = field
        completionHandler(a.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    @objc func reload(_ s: Any?) { web.reload() }

    func buildMenu() {
        let main = NSMenu()
        func add(_ title: String, _ items: [(String, Selector?, String)]) {
            let host = NSMenuItem(); main.addItem(host)
            let m = NSMenu(title: title); host.submenu = m
            for (t, sel, key) in items {
                if t == "-" { m.addItem(.separator()); continue }
                let it = NSMenuItem(title: t, action: sel, keyEquivalent: key)
                if sel == #selector(AppDelegate.reload(_:)) { it.target = self }
                m.addItem(it)
            }
        }
        add("Rebasilisk", [
            ("About Rebasilisk", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""),
            ("-", nil, ""),
            ("Hide Rebasilisk", #selector(NSApplication.hide(_:)), "h"),
            ("-", nil, ""),
            ("Quit Rebasilisk", #selector(NSApplication.terminate(_:)), "q")])
        add("Edit", [
            ("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"), ("-", nil, ""),
            ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
            ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        add("View", [("Reload", #selector(AppDelegate.reload(_:)), "r")])
        add("Window", [
            ("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            ("Zoom", #selector(NSWindow.performZoom(_:)), ""),
            ("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
