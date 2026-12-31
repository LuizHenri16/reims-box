import Cocoa
import Foundation

struct AudioSink: Decodable {
    let name: String
    let label: String
    let `default`: Bool
}

struct EqState: Decodable {
    let enabled: Bool
    let gains: [Int]
}

struct AudioQuickInfo: Decodable {
    let available: Bool
    let volume: Int?
    let muted: Bool?
    let sinks: [AudioSink]?
    let eq: EqState?
    let custom_presets: [String: [Int]]?
}

struct ThermalQuickInfo: Decodable {
    let fan_rpm: Int?
    let profile: String?
    let choices: [String]?
}

struct BrightnessQuickInfo: Decodable {
    let present: Bool
    let pct: Int?
}

struct QuickControlResponse: Decodable {
    let audio: AudioQuickInfo
    let thermal: ThermalQuickInfo?
    let brightness: BrightnessQuickInfo?
    let host_model: String?
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem?
    private var timer: Timer?
    private var baseURL: String = "http://10.0.2.2:8088"
    private var lastResponse: QuickControlResponse?
    private var volumeLabel: NSTextField?
    private var brightnessLabel: NSTextField?
    private var volumeTimer: Timer?
    private var brightnessTimer: Timer?
    private var pendingVolume: Int?
    private var pendingBrightness: Int?
    private var isMenuOpen = false
    private let postQueue = DispatchQueue(label: "local.reimsbox.quickcontrol.post")

    private var showPctInBar: Bool {
        get { UserDefaults.standard.bool(forKey: "showVolumePctInBar") }
        set { UserDefaults.standard.set(newValue, forKey: "showVolumePctInBar") }
    }

    private let builtinPresets: [(key: String, label: String, gains: [Int])] = [
        ("flat", "Flat (0 dB)", [0, 0, 0, 0, 0]),
        ("notebook", "Notebook", [5, 3, 1, 3, 4]),
        ("bass", "Graves (Bass)", [7, 4, 0, 1, 2]),
        ("voice", "Voz", [-2, 1, 5, 4, 0]),
        ("cinema", "Cinema", [6, 2, -1, 3, 5]),
    ]

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        baseURL = resolveBaseURL()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 10.0, repeats: true) { [weak self] _ in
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

    func menuWillOpen(_ menu: NSMenu) { isMenuOpen = true }
    func menuDidClose(_ menu: NSMenu) { isMenuOpen = false }

    @objc private func refresh() {
        let targetURL = "\(baseURL)/api/quickcontrol"
        guard let url = URL(string: targetURL) else { return }
        var req = URLRequest(url: url, timeoutInterval: 4.0)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { [weak self] data, resp, err in
            guard let self = self else { return }
            if err == nil,
               let data = data,
               let http = resp as? HTTPURLResponse,
               http.statusCode == 200,
               let decoded = try? JSONDecoder().decode(QuickControlResponse.self, from: data) {
                DispatchQueue.main.async { self.handleDecoded(decoded) }
                return
            }
            DispatchQueue.global(qos: .utility).async {
                if let curlData = self.fetchViaCurl(targetURL),
                   let decoded = try? JSONDecoder().decode(QuickControlResponse.self, from: curlData) {
                    DispatchQueue.main.async { self.handleDecoded(decoded) }
                    return
                }
                DispatchQueue.main.async {
                    let msg = err?.localizedDescription ?? "Sem resposta de \(self.baseURL)"
                    self.renderOffline(msg)
                }
            }
        }.resume()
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

    private func handleDecoded(_ decoded: QuickControlResponse) {
        self.lastResponse = decoded
        if self.isMenuOpen {
            updateBarButton(decoded.audio)
            return
        }
        renderMenu(decoded)
    }

    private func symbolForAudio(_ aud: AudioQuickInfo) -> String {
        if aud.muted == true || (aud.volume ?? 0) == 0 {
            return "speaker.slash.fill"
        }
        let v = aud.volume ?? 100
        if v < 35 { return "speaker.wave.1.fill" }
        if v < 80 { return "speaker.wave.2.fill" }
        return "speaker.wave.3.fill"
    }

    private func updateBarButton(_ aud: AudioQuickInfo) {
        let item = ensureStatusItem()
        guard let btn = item.button else { return }
        let img = NSImage(systemSymbolName: symbolForAudio(aud), accessibilityDescription: "ReimsBox Quick Control")
        img?.isTemplate = true
        btn.image = img
        btn.imagePosition = .imageLeading
        if showPctInBar {
            btn.title = aud.muted == true ? " Mudo" : " \(aud.volume ?? 100)%"
        } else {
            btn.title = ""
        }
    }

    private func renderOffline(_ reason: String) {
        let item = ensureStatusItem()
        if let btn = item.button {
            let img = NSImage(systemSymbolName: "slider.horizontal.3", accessibilityDescription: "ReimsBox")
            img?.isTemplate = true
            btn.image = img
            btn.title = ""
        }
        let menu = NSMenu()
        menu.addItem(disabledItem("ReimsBox inacessível"))
        menu.addItem(disabledItem(reason))
        menu.addItem(.separator())
        menu.addItem(actionItem("Tentar novamente", #selector(refresh)))
        menu.addItem(actionItem("Abrir Painel Web", #selector(openPanel)))
        menu.addItem(.separator())
        menu.addItem(actionItem("Sair", #selector(quitApp)))
        item.menu = menu
    }

    private func renderMenu(_ res: QuickControlResponse) {
        updateBarButton(res.audio)
        let item = ensureStatusItem()
        let menu = NSMenu()
        menu.delegate = self

        let header = (res.host_model?.isEmpty == false) ? "ReimsBox · \(res.host_model!)" : "ReimsBox Quick Control"
        menu.addItem(disabledItem(header))

        let aud = res.audio
        let vol = max(0, min(150, aud.volume ?? 100))
        menu.addItem(.separator())
        menu.addItem(makeSliderItem(
            title: aud.muted == true ? "Volume (Mudo)" : "Volume PipeWire",
            symbol: symbolForAudio(aud),
            value: vol,
            minVal: 0,
            maxVal: 150,
            action: #selector(volumeChanged(_:)),
            isBrightness: false
        ))

        let muteTitle = aud.muted == true ? "Desativar Mudo" : "Silenciar (Mudo)"
        let muteItem = actionItem(muteTitle, #selector(toggleMute))
        if aud.muted == true { muteItem.state = .on }
        menu.addItem(muteItem)

        if let sinks = aud.sinks, !sinks.isEmpty {
            menu.addItem(.separator())
            menu.addItem(disabledItem("Saída de Áudio"))
            for sk in sinks {
                let m = NSMenuItem(title: sk.label, action: #selector(selectSink(_:)), keyEquivalent: "")
                m.target = self
                m.representedObject = sk.name
                if sk.default { m.state = .on }
                menu.addItem(m)
            }
        }

        menu.addItem(.separator())
        let eqOn = aud.eq?.enabled ?? false
        let curGains = aud.eq?.gains ?? [0, 0, 0, 0, 0]
        menu.addItem(disabledItem(eqOn ? "Equalizador (Ativo · ao vivo)" : "Equalizador (Desativado)"))

        let eqOffItem = actionItem("Desativar EQ", #selector(disableEq))
        if !eqOn { eqOffItem.state = .on }
        menu.addItem(eqOffItem)

        for p in builtinPresets {
            let m = NSMenuItem(title: p.label, action: #selector(applyPresetItem(_:)), keyEquivalent: "")
            m.target = self
            m.representedObject = p.gains
            if eqOn && curGains == p.gains { m.state = .on }
            menu.addItem(m)
        }
        if let customs = aud.custom_presets, !customs.isEmpty {
            for key in customs.keys.sorted() {
                if let g = customs[key], g.count == 5 {
                    let m = NSMenuItem(title: "★ \(key)", action: #selector(applyPresetItem(_:)), keyEquivalent: "")
                    m.target = self
                    m.representedObject = g
                    if eqOn && curGains == g { m.state = .on }
                    menu.addItem(m)
                }
            }
        }

        if let br = res.brightness, br.present {
            menu.addItem(.separator())
            menu.addItem(makeSliderItem(
                title: "Brilho da Tela",
                symbol: "sun.max.fill",
                value: max(5, min(100, br.pct ?? 50)),
                minVal: 5,
                maxVal: 100,
                action: #selector(brightnessChanged(_:)),
                isBrightness: true
            ))
        }

        if let choices = res.thermal?.choices, !choices.isEmpty {
            menu.addItem(.separator())
            menu.addItem(disabledItem("Perfil Térmico"))
            for ch in choices {
                let label: String
                switch ch {
                case "quiet", "low-power": label = "Silencioso"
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
        let pctToggle = actionItem("Mostrar % de volume na barra", #selector(toggleShowPct))
        pctToggle.state = showPctInBar ? .on : .off
        menu.addItem(pctToggle)
        menu.addItem(actionItem("Atualizar agora", #selector(refresh)))
        menu.addItem(actionItem("Abrir Painel Web", #selector(openPanel)))
        menu.addItem(.separator())
        menu.addItem(actionItem("Sair", #selector(quitApp)))
        item.menu = menu
    }

    private func makeSliderItem(
        title: String,
        symbol: String,
        value: Int,
        minVal: Int,
        maxVal: Int,
        action: Selector,
        isBrightness: Bool
    ) -> NSMenuItem {
        let view = NSView(frame: NSRect(x: 0, y: 0, width: 244, height: 50))
        let iconView = NSImageView(frame: NSRect(x: 14, y: 27, width: 14, height: 14))
        if let sym = NSImage(systemSymbolName: symbol, accessibilityDescription: title) {
            sym.isTemplate = true
            iconView.image = sym
        }
        iconView.contentTintColor = .secondaryLabelColor
        view.addSubview(iconView)

        let titleLbl = NSTextField(labelWithString: title)
        titleLbl.frame = NSRect(x: 32, y: 26, width: 140, height: 16)
        titleLbl.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        titleLbl.textColor = .labelColor
        view.addSubview(titleLbl)

        let valLbl = NSTextField(labelWithString: "\(value)%")
        valLbl.frame = NSRect(x: 176, y: 26, width: 54, height: 16)
        valLbl.alignment = .right
        valLbl.font = NSFont.monospacedDigitSystemFont(ofSize: 11.5, weight: .medium)
        valLbl.textColor = .secondaryLabelColor
        view.addSubview(valLbl)
        if isBrightness {
            self.brightnessLabel = valLbl
        } else {
            self.volumeLabel = valLbl
        }

        let slider = NSSlider(value: Double(value), minValue: Double(minVal), maxValue: Double(maxVal), target: self, action: action)
        slider.frame = NSRect(x: 14, y: 6, width: 216, height: 18)
        slider.isContinuous = true
        view.addSubview(slider)

        let item = NSMenuItem()
        item.view = view
        return item
    }

    @objc private func volumeChanged(_ sender: NSSlider) {
        let vol = max(0, min(150, Int(sender.doubleValue.rounded())))
        volumeLabel?.stringValue = "\(vol)%"
        pendingVolume = vol
        volumeTimer?.invalidate()
        let t = Timer(timeInterval: 0.08, repeats: false) { [weak self] _ in
            guard let self = self, let val = self.pendingVolume else { return }
            self.pendingVolume = nil
            self.postJSON("/api/audio/volume", payload: ["volume": val], refreshAfter: false)
        }
        volumeTimer = t
        RunLoop.main.add(t, forMode: .common)
    }

    @objc private func brightnessChanged(_ sender: NSSlider) {
        let pct = max(5, min(100, Int(sender.doubleValue.rounded())))
        brightnessLabel?.stringValue = "\(pct)%"
        pendingBrightness = pct
        brightnessTimer?.invalidate()
        let t = Timer(timeInterval: 0.08, repeats: false) { [weak self] _ in
            guard let self = self, let val = self.pendingBrightness else { return }
            self.pendingBrightness = nil
            self.postJSON("/api/brightness", payload: ["pct": val], refreshAfter: false)
        }
        brightnessTimer = t
        RunLoop.main.add(t, forMode: .common)
    }

    @objc private func toggleMute() {
        postJSON("/api/audio/volume", payload: ["toggle_mute": true])
    }

    @objc private func selectSink(_ sender: NSMenuItem) {
        guard let sink = sender.representedObject as? String else { return }
        postJSON("/api/audio/sink", payload: ["sink": sink])
    }

    @objc private func disableEq() {
        let cur = lastResponse?.audio.eq?.gains ?? [0, 0, 0, 0, 0]
        postJSON("/api/audio/eq", payload: ["enabled": false, "gains": cur])
    }

    @objc private func applyPresetItem(_ sender: NSMenuItem) {
        guard let gains = sender.representedObject as? [Int], gains.count == 5 else { return }
        let enable = gains != [0, 0, 0, 0, 0]
        postJSON("/api/audio/eq", payload: ["enabled": enable, "gains": gains])
    }

    @objc private func setThermalProfile(_ sender: NSMenuItem) {
        guard let prof = sender.representedObject as? String else { return }
        postJSON("/api/power/profile", payload: ["profile": prof])
    }

    @objc private func toggleShowPct() {
        showPctInBar.toggle()
        if let last = lastResponse {
            renderMenu(last)
        }
    }

    private func postJSON(_ path: String, payload: [String: Any], refreshAfter: Bool = true) {
        postQueue.async { [weak self] in
            guard let self = self else { return }
            let targetURL = "\(self.baseURL)\(path)"
            guard let body = try? JSONSerialization.data(withJSONObject: payload),
                  let jsonStr = String(data: body, encoding: .utf8) else { return }
            let task = Process()
            task.executableURL = URL(fileURLWithPath: "/usr/bin/curl")
            task.arguments = ["-fsS", "-m", "5", "-X", "POST", "-H", "Content-Type: application/json", "-d", jsonStr, targetURL]
            task.standardOutput = FileHandle.nullDevice
            task.standardError = FileHandle.nullDevice
            if (try? task.run()) != nil {
                task.waitUntilExit()
            }
            if refreshAfter {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    self.refresh()
                }
            }
        }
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
