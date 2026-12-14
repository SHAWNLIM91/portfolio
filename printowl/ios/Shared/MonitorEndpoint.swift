import Foundation

struct MonitorEndpoint {
    private let base: URLComponents
    let isPrivateHTTPS: Bool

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
        if scheme == "https", components.port == 443 { components.port = nil }
        components.path = ""
        base = components
        isPrivateHTTPS = privateHTTPS
    }

    var address: String { base.string ?? "" }

    var host: String { base.host ?? "" }

    func url(path: String, query: [URLQueryItem]? = nil) throws -> URL {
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

final class NoRedirects: NSObject, URLSessionTaskDelegate {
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
