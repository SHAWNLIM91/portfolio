import CryptoKit
import Foundation
import SwiftUI
import UIKit

enum PrintowlSection: String, CaseIterable, Identifiable {
    case print
    case dashboard
    case preflight
    case jobs
    case materials
    case maintenance
    case settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .print: return "출력"
        case .dashboard: return "대시보드"
        case .preflight: return "출력 전 점검"
        case .jobs: return "작업 기록"
        case .materials: return "필라멘트"
        case .maintenance: return "정비"
        case .settings: return "설정"
        }
    }

    var symbol: String {
        switch self {
        case .print: return "printer"
        case .dashboard: return "square.grid.2x2"
        case .preflight: return "checkmark.circle"
        case .jobs: return "clock"
        case .materials: return "circle.circle"
        case .maintenance: return "wrench.and.screwdriver"
        case .settings: return "gearshape"
        }
    }
}

struct ReadOnlySection: Decodable {
    let version: Int
    let section: String
    let cards: [Card]

    struct Card: Decodable {
        let title: String
        let status: String?
        let tone: String?
        let rows: [Row]
        let notes: [String]
    }

    struct Row: Decodable {
        let label: String
        let value: String
    }
}

struct MonitorResponse: Decodable {
    let version: Int
    let print: PrinterSnapshot
    let vision: VisionSnapshot
}

struct PrinterSnapshot: Decodable {
    let jobName: String?
    let jobState: String?
    let statusFresh: Bool
    let statusReceivedAt: String?
    let progressPct: Double?
    let layer: Double?
    let totalLayers: Double?
    let remainingMin: Double?
    let nozzleC: Double?
    let nozzleTargetC: Double?
    let bedC: Double?
    let bedTargetC: Double?
    let camera: CameraSnapshot

    var jobLabel: String {
        switch jobState {
        case "PRINTING": return "출력 중"
        case "PAUSED": return "일시정지"
        case "COMPLETED": return "출력 완료"
        case "IDLE": return "대기 중"
        case "FAILED": return "출력 실패"
        case "CANCELED", "CANCELLED": return "출력 취소"
        default: return "출력 상태 확인 중"
        }
    }
}

struct CameraSnapshot: Decodable {
    let fresh: Bool
    let state: String?
    let statusLabel: String?
    let receivedAt: String?
    let frameId: String?

    var currentFrame: String? {
        guard fresh, state == "receiving", let frameId, let receivedAt, !receivedAt.isEmpty,
              frameId.utf8.count == 64,
              frameId.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            return nil
        }
        return frameId
    }
}

struct VisionSnapshot: Decodable {
    let state: String?
    let alert: VisionAlert?

    var stateLabel: String {
        switch state {
        case "monitoring": return "자동 감시 중"
        case "analyzing": return "카메라 프레임 판독 중"
        case "unavailable": return "자동 감시 상태 확인 필요"
        case "disabled": return "자동 감시 꺼짐"
        default: return "자동 감시 대기 중"
        }
    }
}

struct VisionAlert: Decodable {
    let id: String
    let title: String
    let detail: String
}

struct MonitorEndpoint {
    private let base: URLComponents

    init?(_ value: String) {
        let address = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard var components = URLComponents(string: address),
              let host = components.host?.lowercased(),
              let scheme = components.scheme?.lowercased(),
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              components.percentEncodedPath.isEmpty || components.percentEncodedPath == "/",
              components.port.map({ (1...65_535).contains($0) }) != false,
              components.url != nil else { return nil }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        let privateHTTPS = scheme == "https" && host.hasSuffix(".ts.net") && labels.count == 4
            && components.port.map({ $0 == 443 || $0 == 8443 }) != false
            && labels.allSatisfy { label in
                (1...63).contains(label.utf8.count) && label.first != "-" && label.last != "-"
                    && label.utf8.allSatisfy {
                        (97...122).contains($0) || (48...57).contains($0) || $0 == 45
                    }
            }
#if DEBUG && targetEnvironment(simulator)
        let simulatorLoopback = scheme == "http" && (host == "127.0.0.1" || host == "localhost")
#else
        let simulatorLoopback = false
#endif
        guard privateHTTPS || simulatorLoopback else { return nil }
        components.scheme = scheme
        components.host = host
        components.path = ""
        base = components
    }

    var address: String { base.string ?? "" }

    func statusURL() throws -> URL {
        try url(path: "/api/v1/print")
    }

    func frameURL(_ frameID: String) throws -> URL {
        try url(path: "/api/v1/frame.jpg", query: [URLQueryItem(name: "frame", value: frameID)])
    }

    func sectionURL(_ section: PrintowlSection) throws -> URL {
        guard section != .print, section != .settings else { throw MonitorError.invalidResponse }
        return try url(path: "/api/v1/views/\(section.rawValue)")
    }

    private func url(path: String, query: [URLQueryItem]? = nil) throws -> URL {
        var components = base
        components.path = path
        components.queryItems = query
        guard let url = components.url else { throw MonitorError.invalidResponse }
        return url
    }
}

enum MonitorError: Error {
    case invalidResponse
    case httpStatus(Int)
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

@MainActor
final class PrinterMonitor: ObservableObject {
    @Published private(set) var response: MonitorResponse?
    @Published private var displayedFrame: DisplayedFrame?
    @Published private(set) var frameLoadingFailed = false
    @Published private(set) var connection = Connection.unconfigured

    private struct DisplayedFrame {
        let id: String
        let image: UIImage
        let receivedAt: String?
    }

    var image: UIImage? { displayedFrame?.image }
    var frameReceivedAt: String? { displayedFrame?.receivedAt }

    enum Connection: Equatable {
        case unconfigured, connecting, connected, unavailable

        var label: String {
            switch self {
            case .unconfigured: return "접속 주소 필요"
            case .connecting: return "연결 중"
            case .connected: return "원격 연결됨"
            case .unavailable: return "연결 끊김"
            }
        }
    }

    private let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = 5
        configuration.timeoutIntervalForResource = 6
        return URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
    }()
    private var frameTask: Task<Void, Never>?
    private var frameExpiryTask: Task<Void, Never>?
    private var requestedFrame: String?
    private var monitorID = UUID()

    var statusIsCurrent: Bool {
        connection == .connected && response?.print.statusFresh == true
    }

    var visionAlert: VisionAlert? {
        guard connection == .connected else { return nil }
        return response?.vision.alert
    }

    func readSection(_ section: PrintowlSection, endpoint: MonitorEndpoint) async throws -> ReadOnlySection {
        let data = try await fetch(
            endpoint.sectionURL(section), mimeType: "application/json", sizeLimit: 256 * 1024
        )
        let result = try JSONDecoder().decode(ReadOnlySection.self, from: data)
        guard result.version == 1, result.section == section.rawValue else { throw MonitorError.invalidResponse }
        return result
    }

    func run(address: String, active: Bool) async {
        let id = UUID()
        monitorID = id
        clearCamera()
        response = nil
        guard active, let endpoint = MonitorEndpoint(address) else {
            connection = .unconfigured
            return
        }
        connection = .connecting
        defer {
            if monitorID == id {
                clearCamera()
                response = nil
                connection = .unconfigured
            }
        }
        while !Task.isCancelled {
            do {
                let data = try await fetch(
                    endpoint.statusURL(), mimeType: "application/json", sizeLimit: 64 * 1024
                )
                guard !Task.isCancelled, monitorID == id else { return }
                let decoder = JSONDecoder()
                decoder.keyDecodingStrategy = .convertFromSnakeCase
                let snapshot = try decoder.decode(MonitorResponse.self, from: data)
                guard snapshot.version == 1 else { throw MonitorError.invalidResponse }
                response = snapshot
                connection = .connected
                updateCamera(snapshot.print.camera, endpoint: endpoint, monitorID: id)
            } catch {
                guard !Task.isCancelled, monitorID == id else { return }
                connection = .unavailable
                clearCamera()
            }
            try? await Task.sleep(for: .seconds(3))
        }
    }

    private func updateCamera(_ camera: CameraSnapshot, endpoint: MonitorEndpoint, monitorID id: UUID) {
        guard let frame = camera.currentFrame else {
            clearCamera()
            return
        }
        guard displayedFrame?.id != frame, frameTask == nil else { return }
        requestedFrame = frame
        frameTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if !Task.isCancelled, monitorID == id, requestedFrame == frame {
                    requestedFrame = nil
                    frameTask = nil
                }
            }
            do {
                let data = try await fetch(
                    endpoint.frameURL(frame), mimeType: "image/jpeg", sizeLimit: 2 * 1024 * 1024
                )
                guard !Task.isCancelled, monitorID == id, requestedFrame == frame else { return }
                let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
                guard digest == frame, let jpeg = UIImage(data: data) else { throw MonitorError.invalidResponse }
                displayedFrame = DisplayedFrame(id: frame, image: jpeg, receivedAt: camera.receivedAt)
                frameLoadingFailed = false
                frameExpiryTask?.cancel()
                frameExpiryTask = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(12))
                    guard !Task.isCancelled, self?.monitorID == id, self?.displayedFrame?.id == frame else { return }
                    self?.displayedFrame = nil
                }
            } catch {
                guard !Task.isCancelled, monitorID == id, requestedFrame == frame else { return }
                frameLoadingFailed = true
            }
        }
    }

    private func clearCamera() {
        frameTask?.cancel()
        frameTask = nil
        frameExpiryTask?.cancel()
        frameExpiryTask = nil
        requestedFrame = nil
        displayedFrame = nil
        frameLoadingFailed = false
    }

    private func fetch(_ url: URL, mimeType: String, sizeLimit: Int) async throws -> Data {
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue(mimeType, forHTTPHeaderField: "Accept")
        request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        let (data, result) = try await session.data(for: request)
        guard let http = result as? HTTPURLResponse else { throw MonitorError.invalidResponse }
        guard http.statusCode == 200 else { throw MonitorError.httpStatus(http.statusCode) }
        guard http.mimeType == mimeType, data.count <= sizeLimit else { throw MonitorError.invalidResponse }
        return data
    }
}
