import CoreVideo
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Public #1307: on a quiet 1x external display ScreenCaptureKit sent no
/// callbacks for 8.9 s, and the heartbeat ran only inside a callback. A
/// watchdog now asks for one fresh screenshot when the stream is silent for
/// a whole heartbeat, and handles it like a stream frame.
@Suite struct QuietStreamTests {
    final class Box: @unchecked Sendable {
        var frames: [CapturedFrame] = []
        var asked = 0
        var pending: ((CVPixelBuffer?) -> Void)?
    }

    /// A capturer on SecureFieldMaskTests' 80x60 pt area, nothing to mask,
    /// whose stream and last frame are both `quiet` seconds old.
    func capturer(quiet: Double, answer: Bool = true) throws -> (ScreenCapturer, Box) {
        let box = Box()
        let c = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { box.frames.append($0) }
        c.display = SecureFieldMaskTests.area
        c.fullDisplay = SecureFieldMaskTests.area
        c.secureFields = { _ in .mask([]) }
        let now = c.clock.now()
        c.lastCallback = now - quiet
        c.lastSent = now - quiet
        let pb = try SecureFieldMaskTests.white()
        c.snapshot = { cfg, done in
            box.asked += 1
            #expect(cfg.width == 160 && cfg.height == 120)  // the stream's own configuration
            if answer { done(pb) } else { box.pending = done }
        }
        return (c, box)
    }

    /// Wait until what the capture queue was given has run.
    func drain(_ c: ScreenCapturer) { c.queue.sync {} }

    @Test func aSilentStreamGetsAFreshPictureAsAHeartbeat() throws {
        let (c, box) = try capturer(quiet: 1.5)
        let before = c.clock.now()
        c.quietTick()
        drain(c)
        #expect(box.asked == 1)
        let frame = try #require(box.frames.first)
        // Dated no earlier than the request: new pixels, not an old frame re-stamped.
        let captured = try #require(frame.captured)
        #expect(captured >= before && captured <= frame.ts)
        #expect(c.framesSeen == 1 && c.framesSent == 1)
        // Sent just now: no second request until another heartbeat passes.
        c.quietTick()
        drain(c)
        #expect(box.asked == 1 && box.frames.count == 1)
    }

    @Test func aStreamThatCallsBackOrJustSentNeedsNoSnapshot() throws {
        let (c, box) = try capturer(quiet: 1.5)
        c.lastCallback = c.clock.now()  // idle callbacks keep coming
        c.quietTick()
        let (d, dbox) = try capturer(quiet: 1.5)
        d.lastSent = d.clock.now()  // a frame just went out
        d.quietTick()
        let (e, ebox) = try capturer(quiet: 0.2)  // under a heartbeat
        e.quietTick()
        drain(c); drain(d); drain(e)
        #expect(box.asked == 0 && dbox.asked == 0 && ebox.asked == 0)
    }

    @Test func oneRequestAtATimeAndACallbackMeanwhileWins() throws {
        let (c, box) = try capturer(quiet: 1.5, answer: false)
        c.quietTick()
        c.quietTick()  // still waiting for the first
        #expect(box.asked == 1)
        let pb = try SecureFieldMaskTests.white()
        c.lastCallback = c.clock.now()  // the stream spoke while the snapshot was taken
        box.pending?(pb)
        drain(c)
        #expect(box.frames.isEmpty && !c.snapshotPending)
    }

    @Test func theSnapshotGoesThroughTheSameMaskAndHolds() throws {
        let (c, box) = try capturer(quiet: 1.5)
        c.secureFields = { _ in .hold(.focusedUnknown) }
        c.quietTick()
        drain(c)
        #expect(box.asked == 1 && box.frames.isEmpty)  // held like any frame
        let (s, sbox) = try capturer(quiet: 1.5)
        s.stop()
        s.quietTick()
        drain(s)
        #expect(sbox.asked == 0 && sbox.frames.isEmpty)
        // A snapshot that failed sends nothing and allows the next try.
        let (f, fbox) = try capturer(quiet: 1.5)
        f.snapshot = { _, done in fbox.asked += 1; done(nil) }
        f.quietTick()
        drain(f)
        #expect(fbox.asked == 1 && fbox.frames.isEmpty && !f.snapshotPending)
    }
}

extension QuietStreamTests {
    func waitForSnapshot(_ c: ScreenCapturer, _ box: Box) async throws {
        for _ in 0..<200 {
            if c.queue.sync(execute: { box.asked > 0 }) { break }
            try await Task.sleep(nanoseconds: 5_000_000)
        }
        drain(c)
        #expect(box.asked == 1)
    }

    @Test func resumeUsesNewPixelsEvenWhenTheStreamIsStill() async throws {
        let (c, box) = try capturer(quiet: 0.01)
        let pb = try SecureFieldMaskTests.white()
        c.process(pb, status: nil, displayTime: nil, captured: c.clock.now())
        let before = box.frames.count
        let asked = c.clock.now()
        c.requestRefresh(after: asked, resume: true)
        try await waitForSnapshot(c, box)
        let fresh = try #require(box.frames.last)
        #expect(box.frames.count == before + 1)
        #expect(fresh.changedRect == [])
        #expect((fresh.captured ?? -1) >= asked)
        let count = c.framesSeen
        c.process(pb, status: .complete, displayTime: nil, captured: asked - 0.1)
        #expect(c.framesSeen == count)
    }

    @Test func actionBurstTakesOnePictureButAStreamResponseNeedsNone() async throws {
        let (c, box) = try capturer(quiet: 0.2)
        let posted = c.clock.now()
        for _ in 0..<8 { c.requestRefresh(after: posted) }
        try await waitForSnapshot(c, box)
        let response = try #require(box.frames.first?.captured)
        #expect(response >= posted + 0.07)
        c.requestRefresh(after: posted)
        try await Task.sleep(nanoseconds: 100_000_000)
        drain(c)
        #expect(box.asked == 1)
    }

    @Test func heldOrCancelledOrRetargetedRefreshCannotPublish() async throws {
        for reason in ["hold", "cancel", "move", "stop"] {
            let (c, box) = try capturer(quiet: 0.2, answer: false)
            c.requestRefresh(after: c.clock.now(), resume: true)
            try await waitForSnapshot(c, box)
            switch reason {
            case "hold": c.secureFields = { _ in .hold(.focusedUnknown) }
            case "cancel": c.cancelRefresh()
            case "move": c.filterGeneration += 1
            default: c.stop()
            }
            let pb = try SecureFieldMaskTests.white()
            box.pending?(pb)
            drain(c)
            #expect(box.frames.isEmpty && !c.snapshotPending)
        }
    }

    @MainActor @Test func onlySuccessfulActingInputSchedulesARefresh() async throws {
        let (c, box) = try capturer(quiet: 0.01)
        var config = SessionConfig()
        config.captureEnabled = false
        config.inputTap = false
        let session = ClientSession(config: config)
        session.capturer = c
        func finish(_ line: String, _ mode: String, _ ok: Bool) {
            let cmd = WireCommand(cmdID: UUID().uuidString, line: line, mode: mode)
            session.inFlight = cmd
            session.finish(cmd, ExecOutcome(ok: ok, via: "fixture", postedAt: c.clock.now()))
        }
        finish("press cmd+f", "dry-run", true)
        finish("click 4 6", "background", false)
        finish("point 4 6", "background", true)
        try await Task.sleep(nanoseconds: 120_000_000)
        drain(c)
        #expect(box.asked == 0)
        finish("press cmd+f", "background", true)
        try await waitForSnapshot(c, box)
        #expect(box.frames.count == 1)
    }
}

extension QuietStreamTests {
    @MainActor @Test func correctionAfterPauseDoesNotWaitForIdleHeartbeat() async throws {
        let (c, box) = try capturer(quiet: 0.01)
        let session = ClientSession(config: SessionConfig())
        session.capturer = c
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        drain(c)
        #expect(box.asked == 0)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Thinking"]))
        try await waitForSnapshot(c, box)
        #expect(box.frames.count == 1)
    }

    @Test func aRefreshDuringAnOlderSnapshotUsesTheNewerPicture() async throws {
        let (c, box) = try capturer(quiet: 0.1, answer: false)
        c.requestRefresh(after: c.clock.now(), resume: true)
        try await waitForSnapshot(c, box)
        let earlier = try #require(box.pending)
        let newer = c.clock.now()
        c.requestRefresh(after: newer, resume: true)
        try await Task.sleep(nanoseconds: 30_000_000)
        drain(c)
        #expect(box.asked == 1)
        earlier(try SecureFieldMaskTests.white())
        drain(c)
        #expect(box.frames.isEmpty && box.asked == 2)
        box.pending?(try SecureFieldMaskTests.white())
        drain(c)
        #expect(box.frames.count == 1 && (box.frames.first?.captured ?? -1) >= newer)
    }
}
