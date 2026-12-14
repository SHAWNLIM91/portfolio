import Foundation
import UserNotifications

final class NotificationService: UNNotificationServiceExtension {
    private let lock = NSLock()
    private var displayNotification: (() -> Void)?

    override func didReceive(_ notification: UNNotificationRequest,
                             withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        guard let receipt = PushReceipt.request(for: notification.content.userInfo) else {
            contentHandler(notification.content)
            return
        }

        let configuration = URLSessionConfiguration.ephemeral
        configuration.waitsForConnectivity = false
        configuration.httpShouldSetCookies = false
        configuration.timeoutIntervalForRequest = receipt.timeoutInterval
        configuration.timeoutIntervalForResource = receipt.timeoutInterval
        let session = URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
        let task = session.dataTask(with: receipt) { [weak self] _, _, _ in
            self?.showNotification()
        }
        lock.withLock {
            displayNotification = {
                session.invalidateAndCancel()
                contentHandler(notification.content)
            }
            task.resume()
        }
    }

    override func serviceExtensionTimeWillExpire() {
        showNotification()
    }

    private func showNotification() {
        let display = lock.withLock {
            let display = displayNotification
            displayNotification = nil
            return display
        }
        display?()
    }
}
