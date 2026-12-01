import threading
import time

import pytest
from ScrewceusBridge.bridge.dispatcher import MainThreadDispatcher
from ScrewceusBridge.bridge.errors import BridgeError, MainThreadBusy, not_found


def _fake_main_thread(dispatcher_ref, delay=0.0):
    """A ``fire`` that runs the request on another thread, like Fusion's main thread would."""

    def fire(request_id):
        def run():
            if delay:
                time.sleep(delay)
            dispatcher_ref[0].run_pending(request_id)

        threading.Thread(target=run, daemon=True).start()
        return True

    return fire


def _make(ops, delay=0.0, timeout=1.0):
    ref = []
    dispatcher = MainThreadDispatcher(_fake_main_thread(ref, delay), ops, timeout=timeout)
    ref.append(dispatcher)
    return dispatcher


def test_result_comes_back_from_the_main_thread():
    seen = {}

    def op(payload):
        seen["thread"] = threading.current_thread().name
        return {"echo": payload["x"]}

    dispatcher = _make({"echo": op})
    assert dispatcher.call("echo", {"x": 1}) == {"echo": 1}
    assert seen["thread"] != threading.current_thread().name


def test_errors_are_re_raised_on_the_http_thread():
    def op(_payload):
        raise not_found()

    with pytest.raises(BridgeError) as info:
        _make({"tag": op}).call("tag", {})
    assert info.value.status == 404


def test_timeout_raises_busy_and_drops_the_late_result():
    ran = threading.Event()

    def op(_payload):
        ran.set()
        return {"late": True}

    dispatcher = _make({"slow": op}, delay=0.3, timeout=0.05)
    with pytest.raises(MainThreadBusy):
        dispatcher.call("slow")
    time.sleep(0.4)
    assert not ran.is_set()  # timed out before the main thread picked it up: never runs
    assert dispatcher._pending == {}


def test_op_finishing_after_timeout_is_dropped():
    def op(_payload):
        time.sleep(0.2)
        return {"late": True}

    dispatcher = _make({"slow": op}, timeout=0.05)
    with pytest.raises(MainThreadBusy):
        dispatcher.call("slow")
    time.sleep(0.3)
    assert dispatcher._pending == {}


def test_fire_failure_is_busy():
    dispatcher = MainThreadDispatcher(lambda _rid: False, {"op": lambda p: {}}, timeout=1.0)
    with pytest.raises(MainThreadBusy):
        dispatcher.call("op")


def test_close_releases_waiters():
    dispatcher = MainThreadDispatcher(lambda _rid: True, {"op": lambda p: {}}, timeout=5.0)
    errors = []

    def call():
        try:
            dispatcher.call("op")
        except MainThreadBusy as exc:
            errors.append(exc)

    thread = threading.Thread(target=call)
    started = time.monotonic()
    thread.start()
    time.sleep(0.05)
    dispatcher.close()
    thread.join(2.0)
    assert errors and time.monotonic() - started < 2.0
    with pytest.raises(MainThreadBusy):
        dispatcher.call("op")



def test_per_op_timeout_overrides_default():
    holder = {}

    def fire(request_id):
        holder["id"] = request_id
        return True

    dispatcher = MainThreadDispatcher(
        fire, {"scan": lambda p: {"ok": True}, "selection": lambda p: {}}, timeout=0.05, op_timeouts={"scan": 1.0}
    )
    timer = threading.Timer(0.2, lambda: dispatcher.run_pending(holder["id"]))
    timer.start()
    assert dispatcher.call("scan") == {"ok": True}  # answered after 0.2 s, inside the scan timeout
    with pytest.raises(MainThreadBusy):
        dispatcher.call("selection")  # nobody answers; the 0.05 s default applies
