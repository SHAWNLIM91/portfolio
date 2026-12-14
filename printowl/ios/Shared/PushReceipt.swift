import Foundation

enum PushReceipt {
    private static let serverKey = "PushReceiptServerAddress"
    private static let timeout: TimeInterval = 4

    private static var defaults: UserDefaults? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "PrintowlAppGroup") as? String,
              group.hasPrefix("group.") else { return nil }
        return UserDefaults(suiteName: group)
    }

    static func matchingAddress(selected: String, registered: String?) -> String? {
        guard let endpoint = MonitorEndpoint(selected), endpoint.isPrivateHTTPS,
              endpoint.address == registered else { return nil }
        return endpoint.address
    }

    static func setServerAddress(_ address: String?) {
        defaults?.set(address, forKey: serverKey)
    }

    static func request(for userInfo: [AnyHashable: Any]) -> URLRequest? {
        guard let address = defaults?.string(forKey: serverKey) else { return nil }
        return request(for: userInfo, address: address)
    }

    static func request(for userInfo: [AnyHashable: Any], address: String) -> URLRequest? {
        struct Receipt: Encodable { let receipt: String }
        guard let token = userInfo["printowl_receipt"] as? String, token.utf8.count == 64,
              token.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
              let endpoint = MonitorEndpoint(address), endpoint.isPrivateHTTPS,
              let url = try? endpoint.url(path: "/api/v1/apns/receipt"),
              let body = try? JSONEncoder().encode(Receipt(receipt: token)) else { return nil }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = "POST"
        request.setValue(endpoint.address, forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = body
        return request
    }
}
