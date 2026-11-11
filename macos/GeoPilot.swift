import AppKit

final class Launcher: NSObject, NSApplicationDelegate {
    private let url = URL(string: "http://127.0.0.1:8876/")!
    private var server: Process?
    private var quitting = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "退出 GeoPilot", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        menu.addItem(appItem)
        NSApp.mainMenu = menu

        guard let path = Bundle.main.object(forInfoDictionaryKey: "GeoPilotProject") as? String else {
            fail("找不到 GeoPilot 项目路径。")
            return
        }
        let project = URL(fileURLWithPath: path, isDirectory: true)
        let python = project.appendingPathComponent(".venv/bin/python3")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            fail("请先在项目目录安装 Python 虚拟环境及依赖。")
            return
        }

        let process = Process()
        process.executableURL = python
        process.currentDirectoryURL = project
        process.arguments = ["main.py", "--web", "--port", "8876"]
        process.standardInput = FileHandle.nullDevice
        process.terminationHandler = { [weak self] child in
            DispatchQueue.main.async {
                guard let self else { return }
                self.server = nil
                if self.quitting {
                    NSApp.reply(toApplicationShouldTerminate: true)
                } else if child.terminationStatus != 0 {
                    self.fail("本地服务退出。请检查项目依赖及 8876 端口是否被占用。")
                } else {
                    NSApp.terminate(nil)
                }
            }
        }
        do {
            try process.run()
            server = process
        } catch {
            fail(error.localizedDescription)
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if server?.isRunning == true {
            NSWorkspace.shared.open(url)
        }
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let server, server.isRunning else { return .terminateNow }
        quitting = true
        server.terminate()
        return .terminateLater
    }

    private func fail(_ detail: String) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = "无法启动 GeoPilot"
        alert.informativeText = detail
        alert.runModal()
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let launcher = Launcher()
app.setActivationPolicy(.regular)
app.delegate = launcher
app.run()
