import Cocoa
import Foundation

struct BatteryInfo: Decodable {
    let present: Bool
    let name: String?
    let pct: Int?
    let status: String?
    let ac_online: Bool?
    let health_pct: Int?
    let charge_limit: Int?
    let power_watts: Double?
}

struct ThermalInfo: Decodable {
    let fan_rpm: Int?
    let profile: String?
    let choices: [String]?
}

struct BrightnessInfo: Decodable {
    let present: Bool
    let device: String?
    let pct: Int?
}

struct BatteryResponse: Decodable {
    let battery: BatteryInfo
    let thermal: ThermalInfo?
    let brightness: BrightnessInfo?
    let host_model: String?
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem?
    private var timer: Timer?
    private var baseURL: String = "http://10.0.2.2:8088"
    private var lastResponse: BatteryResponse?
    private var brightnessLabel: NSTextField?
    private var brightnessTimer: Timer?
    private var pendingBrightness: Int?
    private var isMenuOpen = false
    private let postQueue = DispatchQueue(label: "local.reimsbox.battery.post")
    private var sendingBrightness = false
    private var queuedBrightness: Int?
    private let stateLock = NSLock()
    private var showWattsInBar: Bool {
        get { UserDefaults.standard.bool(forKey: "showWattsInBar") }
        set { UserDefaults.standard.set(newValue, forKey: "showWattsInBar") }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        baseURL = resolveBaseURL()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 15.0, repeats: true) { [weak self] _ in
            self?.refresh()
        }
    }

    private func resolveBaseURL() -> String {
        let args = CommandLine.arguments
        if let idx = args.firstIndex(of: "--host"), idx + 1 < args.count {
            return normalizeURL(args[idx + 1])
        }
        let cfgPath = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/reimsbox-host")
        if let raw = try? String(contentsOf: cfgPath, encoding: .utf8) {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                return normalizeURL(trimmed)
            }
        }
        // Fallback: gateway padrao da VM (em QEMU NAT costuma ser 10.0.2.2)
        if let gw = defaultGatewayIP() {
            return "http://\(gw):8088"
        }
        return "http://10.0.2.2:8088"
    }

    private func normalizeURL(_ raw: String) -> String {
        var s = raw.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if !s.hasPrefix("http://") && !s.hasPrefix("https://") {
            s = "http://\(s)"
        }
        if URL(string: s)?.port == nil {
            s += ":8088"
        }
        return s
    }

    private func defaultGatewayIP() -> String? {
        let task = Process()
        let pipe = Pipe()
        task.executableURL = URL(fileURLWithPath: "/sbin/route")
        task.arguments = ["-n", "get", "default"]
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        guard (try? task.run()) != nil else { return nil }
        task.waitUntilExit()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        guard let out = String(data: data, encoding: .utf8) else { return nil }
        for line in out.components(separatedBy: .newlines) {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("gateway:") {
                let ip = trimmed.replacingOccurrences(of: "gateway:", with: "")
                    .trimmingCharacters(in: .whitespaces)
                if !ip.isEmpty { return ip }
            }
        }
        return nil
    }

    private func ensureStatusItem() -> NSStatusItem {
        if let item = statusItem { return item }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        return item
    }

    private func hideStatusItem() {
        if let item = statusItem {
            NSStatusBar.system.removeStatusItem(item)
            statusItem = nil
        }
    }

    @objc private func refresh() {
        let targetURL = "\(baseURL)/api/battery"
        guard let url = URL(string: targetURL) else { return }
        var req = URLRequest(url: url, timeoutInterval: 4.0)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { [weak self] data, resp, err in
            guard let self = self else { return }
            if err == nil,
               let data = data,
               let http = resp as? HTTPURLResponse,
               http.statusCode == 200,
               let decoded = try? JSONDecoder().decode(BatteryResponse.self, from: data) {
                DispatchQueue.main.async {
                    self.handleDecoded(decoded)
                }
                return
            }
            // Fallback via /usr/bin/curl (evita bloqueio de Local Network / ATS do macOS 15+ em LaunchAgent)
            DispatchQueue.global(qos: .utility).async {
                if let curlData = self.fetchViaCurl(targetURL),
                   let decoded = try? JSONDecoder().decode(BatteryResponse.self, from: curlData) {
                    DispatchQueue.main.async {
                        self.handleDecoded(decoded)
                    }
                    return
                }
                DispatchQueue.main.async {
                    if let prev = self.lastResponse, !prev.battery.present {
                        return
                    }
                    let msg = err?.localizedDescription ?? "Sem resposta de \(self.baseURL)"
                    self.renderOffline(msg)
                }
            }
        }.resume()
    }

    private func handleDecoded(_ decoded: BatteryResponse) {
        self.lastResponse = decoded
        if !decoded.battery.present {
            self.hideStatusItem()
            return
        }
        if self.isMenuOpen {
            if let btn = self.statusItem?.button {
                btn.title = self.formatBarTitle(decoded.battery)
            }
            return
        }
        self.renderBattery(decoded)
    }

    private func formatBarTitle(_ bat: BatteryInfo) -> String {
        let pct = bat.pct ?? 0
        if showWattsInBar, let w = bat.power_watts {
            return String(format: " %d%% · %.1fW", pct, w)
        }
        return " \(pct)%"
    }

    func menuWillOpen(_ menu: NSMenu) {
        isMenuOpen = true
    }

    func menuDidClose(_ menu: NSMenu) {
        isMenuOpen = false
    }

    private func fetchViaCurl(_ urlStr: String) -> Data? {
        let task = Process()
        let pipe = Pipe()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/curl")
        task.arguments = ["-fsS", "-m", "4", urlStr]
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        guard (try? task.run()) != nil else { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        task.waitUntilExit()
        return task.terminationStatus == 0 && !data.isEmpty ? data : nil
    }

    private func renderOffline(_ reason: String) {
        let item = ensureStatusItem()
        if let btn = item.button {
            btn.image = NSImage(systemSymbolName: "battery.0", accessibilityDescription: "ReimsBox")
            btn.image?.isTemplate = true
            btn.title = " --%"
        }
        let menu = NSMenu()
        menu.addItem(disabledItem("Host inacessível"))
        menu.addItem(disabledItem(reason))
        menu.addItem(disabledItem("URL: \(baseURL)"))
        menu.addItem(.separator())
        menu.addItem(actionItem("Tentar novamente", #selector(refresh)))
        menu.addItem(actionItem("Abrir Painel Web", #selector(openPanel)))
        menu.addItem(.separator())
        menu.addItem(actionItem("Sair", #selector(quitApp)))
        item.menu = menu
    }

    private func renderBattery(_ res: BatteryResponse) {
        let bat = res.battery
        let pct = bat.pct ?? 0
        let charging = (bat.status?.lowercased() == "charging")
        let acOnline = bat.ac_online ?? false
        let symbolName: String
        if charging || acOnline {
            symbolName = "battery.100.bolt"
        } else if pct >= 85 {
            symbolName = "battery.100"
        } else if pct >= 60 {
            symbolName = "battery.75"
        } else if pct >= 35 {
            symbolName = "battery.50"
        } else if pct >= 15 {
            symbolName = "battery.25"
        } else {
            symbolName = "battery.0"
        }

        let item = ensureStatusItem()
        if let btn = item.button {
            let img = NSImage(systemSymbolName: symbolName, accessibilityDescription: "Bateria")
            img?.isTemplate = true
            btn.image = img
            btn.imagePosition = .imageLeading
            btn.title = formatBarTitle(bat)
        }

        let statusPT: String
        switch (bat.status ?? "").lowercased() {
        case "charging": statusPT = "Carregando"
        case "discharging": statusPT = "Na bateria"
        case "full": statusPT = "Carga completa"
        case "not charging": statusPT = acOnline ? "Na tomada (limite atingido)" : "Em espera"
        default: statusPT = acOnline ? "Na tomada" : "Desconhecido"
        }

        let menu = NSMenu()
        menu.delegate = self
        let title = (res.host_model?.isEmpty == false) ? "Bateria · \(res.host_model!)" : "Bateria do Host"
        menu.addItem(disabledItem(title))
        menu.addItem(disabledItem("Nível: \(pct)% (\(statusPT))"))
        if let w = bat.power_watts {
            let wStr = String(format: "%.1f W", w)
            let label = charging ? "Carregando: \(wStr)" : (bat.status?.lowercased() == "discharging" ? "Consumo: \(wStr)" : "Potência: \(wStr)")
            menu.addItem(disabledItem(label))
        }
        if let h = bat.health_pct {
            menu.addItem(disabledItem("Saúde: \(h)%"))
        }
        if let rpm = res.thermal?.fan_rpm {
            menu.addItem(disabledItem("Ventoinha: \(rpm) RPM"))
        }

        if let br = res.brightness, br.present {
            menu.addItem(.separator())
            menu.addItem(makeBrightnessItem(pct: br.pct ?? 50))
        }

        if bat.charge_limit != nil {
            menu.addItem(.separator())
            menu.addItem(disabledItem("Limite de carga"))
            for lim in [80, 85, 100] {
                let m = NSMenuItem(title: "\(lim)%", action: #selector(setChargeLimit(_:)), keyEquivalent: "")
                m.target = self
                m.tag = lim
                if bat.charge_limit == lim { m.state = .on }
                menu.addItem(m)
            }
        }

        if let choices = res.thermal?.choices, !choices.isEmpty {
            menu.addItem(.separator())
            menu.addItem(disabledItem("Perfil térmico"))
            for ch in choices {
                let label: String
                switch ch {
                case "quiet": label = "Silencioso"
                case "balanced": label = "Balanceado"
                case "performance": label = "Performance"
                default: label = ch.capitalized
                }
                let m = NSMenuItem(title: label, action: #selector(setThermalProfile(_:)), keyEquivalent: "")
                m.target = self
                m.representedObject = ch
                if res.thermal?.profile == ch { m.state = .on }
                menu.addItem(m)
            }
        }

        menu.addItem(.separator())
        if bat.power_watts != nil {
            let wItem = actionItem("Mostrar W na barra", #selector(toggleWattsInBar))
            wItem.state = showWattsInBar ? .on : .off
            menu.addItem(wItem)
        }
        menu.addItem(actionItem("Atualizar agora", #selector(refresh)))
        menu.addItem(actionItem("Abrir Painel Web", #selector(openPanel)))
        menu.addItem(.separator())
        menu.addItem(actionItem("Sair", #selector(quitApp)))
        item.menu = menu
    }

    private func disabledItem(_ text: String) -> NSMenuItem {
        let m = NSMenuItem(title: text, action: nil, keyEquivalent: "")
        m.isEnabled = false
        return m
    }

    private func actionItem(_ text: String, _ sel: Selector) -> NSMenuItem {
        let m = NSMenuItem(title: text, action: sel, keyEquivalent: "")
        m.target = self
        return m
    }

    private func makeBrightnessItem(pct: Int) -> NSMenuItem {
        let clamped = max(5, min(100, pct))
        let view = NSView(frame: NSRect(x: 0, y: 0, width: 236, height: 50))

        let iconView = NSImageView(frame: NSRect(x: 14, y: 27, width: 14, height: 14))
        if let sym = NSImage(systemSymbolName: "sun.max.fill", accessibilityDescription: "Brilho") {
            sym.isTemplate = true
            iconView.image = sym
        }
        iconView.contentTintColor = .secondaryLabelColor
        view.addSubview(iconView)

        let titleLbl = NSTextField(labelWithString: "Brilho")
        titleLbl.frame = NSRect(x: 32, y: 26, width: 120, height: 16)
        titleLbl.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        titleLbl.textColor = .labelColor
        view.addSubview(titleLbl)

        let valLbl = NSTextField(labelWithString: "\(clamped)%")
        valLbl.frame = NSRect(x: 170, y: 26, width: 52, height: 16)
        valLbl.alignment = .right
        valLbl.font = NSFont.monospacedDigitSystemFont(ofSize: 11.5, weight: .medium)
        valLbl.textColor = .secondaryLabelColor
        view.addSubview(valLbl)
        self.brightnessLabel = valLbl

        let slider = NSSlider(value: Double(clamped), minValue: 5.0, maxValue: 100.0, target: self, action: #selector(brightnessChanged(_:)))
        slider.frame = NSRect(x: 14, y: 6, width: 208, height: 18)
        slider.isContinuous = true
        view.addSubview(slider)

        let item = NSMenuItem()
        item.view = view
        return item
    }

    @objc private func brightnessChanged(_ sender: NSSlider) {
        let pct = max(5, min(100, Int(sender.doubleValue.rounded())))
        brightnessLabel?.stringValue = "\(pct)%"
        pendingBrightness = pct
        brightnessTimer?.invalidate()
        // RunLoop.Mode.common garante disparo mesmo durante arraste com NSMenu aberto (.eventTracking)
        let t = Timer(timeInterval: 0.08, repeats: false) { [weak self] _ in
            guard let self = self, let val = self.pendingBrightness else { return }
            self.pendingBrightness = nil
            self.enqueueBrightness(val)
        }
        brightnessTimer = t
        RunLoop.main.add(t, forMode: .common)
    }

    private func enqueueBrightness(_ pct: Int) {
        stateLock.lock()
        queuedBrightness = pct
        let shouldStart = !sendingBrightness
        if shouldStart { sendingBrightness = true }
        stateLock.unlock()
        guard shouldStart else { return }
        postQueue.async { [weak self] in
            guard let self = self else { return }
            while true {
                self.stateLock.lock()
                let nextVal = self.queuedBrightness
                self.queuedBrightness = nil
                if nextVal == nil {
                    self.sendingBrightness = false
                    self.stateLock.unlock()
                    return
                }
                self.stateLock.unlock()
                if let val = nextVal {
                    self.postViaCurl("/api/brightness", payload: ["pct": val], timeout: "2")
                }
            }
        }
    }

    @discardableResult
    private func postViaCurl(_ path: String, payload: [String: Any], timeout: String = "4") -> Bool {
        let targetURL = "\(baseURL)\(path)"
        guard let body = try? JSONSerialization.data(withJSONObject: payload),
              let jsonStr = String(data: body, encoding: .utf8) else { return false }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/curl")
        task.arguments = ["-fsS", "-m", timeout, "-X", "POST", "-H", "Content-Type: application/json", "-d", jsonStr, targetURL]
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        guard (try? task.run()) != nil else { return false }
        task.waitUntilExit()
        return task.terminationStatus == 0
    }

    private func postJSON(_ path: String, payload: [String: Any], refreshAfter: Bool = true) {
        postQueue.async { [weak self] in
            guard let self = self else { return }
            _ = self.postViaCurl(path, payload: payload)
            if refreshAfter {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    self.refresh()
                }
            }
        }
    }

    @objc private func setChargeLimit(_ sender: NSMenuItem) {
        postJSON("/api/battery/limit", payload: ["limit": sender.tag])
    }

    @objc private func setThermalProfile(_ sender: NSMenuItem) {
        guard let prof = sender.representedObject as? String else { return }
        postJSON("/api/power/profile", payload: ["profile": prof])
    }

    @objc private func toggleWattsInBar() {
        showWattsInBar.toggle()
        if let last = lastResponse, last.battery.present {
            renderBattery(last)
        }
    }

    @objc private func openPanel() {
        if let url = URL(string: baseURL) {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
