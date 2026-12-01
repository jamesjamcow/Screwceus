import Foundation

/// Runs an async operation for the latest input only.
///
/// `submit` cancels the pending delay and any in-flight operation (URLSession
/// honours task cancellation), then waits `delay` before running. A result is
/// delivered only if no newer `submit` or `cancel` happened meanwhile, so a slow
/// response for "add 3" can never overwrite the preview for "add 3 m3x12".
@MainActor
public final class Debouncer<Input: Sendable, Output: Sendable> {
    public typealias Operation = @Sendable (Input) async throws -> Output
    public typealias Sleeper = @Sendable (Duration) async throws -> Void

    public let delay: Duration
    private let operation: Operation
    private let sleeper: Sleeper
    private var task: Task<Void, Never>?
    private var generation: UInt64 = 0

    /// Called on the main actor with the input and its result (cancellations are
    /// never delivered).
    public var onResult: (@MainActor (Input, Result<Output, any Error>) -> Void)?

    public init(delay: Duration,
                sleeper: @escaping Sleeper = { try await Task.sleep(for: $0) },
                operation: @escaping Operation) {
        self.delay = delay
        self.sleeper = sleeper
        self.operation = operation
    }

    public func submit(_ input: Input) {
        start(input, delay: delay)
    }

    /// Runs immediately, skipping the delay, and returns the result (nil when
    /// superseded or cancelled). The result is also delivered to `onResult`.
    @discardableResult
    public func flush(_ input: Input) async -> Result<Output, any Error>? {
        let task = start(input, delay: nil)
        let generation = self.generation
        await task.value
        return generation == self.generation ? lastDelivered : nil
    }

    public func cancel() {
        task?.cancel()
        task = nil
        generation &+= 1
    }

    private var lastDelivered: Result<Output, any Error>?

    @discardableResult
    private func start(_ input: Input, delay: Duration?) -> Task<Void, Never> {
        task?.cancel()
        generation &+= 1
        let generation = self.generation
        lastDelivered = nil
        let sleeper = self.sleeper
        let operation = self.operation
        let task = Task { [weak self] in
            if let delay {
                do { try await sleeper(delay) } catch { return }
            }
            if Task.isCancelled { return }
            let result: Result<Output, any Error>
            do {
                result = .success(try await operation(input))
            } catch {
                result = .failure(error)
            }
            guard let self, !Task.isCancelled, generation == self.generation else { return }
            self.task = nil
            if case .failure(let error) = result, error is CancellationError { return }
            self.lastDelivered = result
            self.onResult?(input, result)
        }
        self.task = task
        return task
    }
}
