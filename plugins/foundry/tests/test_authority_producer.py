import os
from dataclasses import replace

import pytest

from foundry.authority_producer import AuthorityProducer, RefreshingAuthoritySource, SENSOR_FIELDS
from foundry.command_runtime import FileAuthoritySource
from foundry.command_worker import CommandWorkerError
from test_devhub_command_runtime import authority_material


def setup_producer(tmp_path, *, enabled=True):
    command, document = authority_material()
    tmp_path.chmod(0o700)
    local = document.pop("local")
    clock = [10_000]
    head = ["a" * 40]

    source_ids = {name: "isolated-qa-" + name for name in (*SENSOR_FIELDS, "canonical")}
    def observation(name, value):
        return {"value": value, "provenance": source_ids[name],
                "observed_at": 9_000, "valid_until": 15_000}

    producer = AuthorityProducer(
        tmp_path, canonical=lambda _: observation("canonical", document),
        sensors={name: (lambda _, fields=fields, name=name: observation(name, {k: local[k] for k in fields}))
                 for name, fields in SENSOR_FIELDS.items()},
        current_head=lambda: head[0], now_ms=lambda: clock[0], source_ids=source_ids, enabled=enabled,
    )
    reader = FileAuthoritySource(tmp_path, now_ms=lambda: clock[0], current_head=lambda: head[0])
    return command, producer, reader, clock, head


def test_produce_read_restart_replay_and_expire(tmp_path):
    command, producer, reader, clock, head = setup_producer(tmp_path)
    target = producer.publish(command)
    assert target.stat().st_mode & 0o777 == 0o600
    first = reader.load(command)
    restarted = FileAuthoritySource(tmp_path, now_ms=lambda: clock[0], current_head=lambda: head[0])
    assert restarted.load(command) == first
    producer.publish(command)
    assert reader.load(command) == first
    clock[0] = 15_000
    with pytest.raises(CommandWorkerError, match="expired"):
        restarted.load(command)


@pytest.mark.parametrize("mutation", ["head", "lease", "scope", "permissions", "policy"])
def test_produced_authority_rejects_mismatch(tmp_path, mutation):
    command, producer, reader, clock, head = setup_producer(tmp_path)
    target = producer.publish(command)
    if mutation == "head":
        head[0] = "b" * 40
    elif mutation == "lease":
        command = replace(command, lease=replace(command.lease, id="other-lease"))
    elif mutation == "scope":
        command = replace(command, snapshot_digest="c" * 64)
    elif mutation == "permissions":
        target.chmod(0o644)
    else:
        command = replace(command, policy_digest="d" * 64)
    with pytest.raises(CommandWorkerError):
        reader.load(command)


def test_disabled_unknown_and_failed_update_invalidates_snapshot(tmp_path):
    command, producer, reader, clock, head = setup_producer(tmp_path, enabled=False)
    with pytest.raises(CommandWorkerError, match="disabled"):
        producer.publish(command)
    assert list(tmp_path.iterdir()) == []
    producer.enabled = True
    target = producer.publish(command)
    with pytest.raises(CommandWorkerError, match="HEAD mismatch"):
        FileAuthoritySource(tmp_path, now_ms=lambda: clock[0]).load(command)
    producer.sensors.pop("quota")
    with pytest.raises(CommandWorkerError, match="source absent"):
        producer.publish(command)
    assert not target.exists()
    with pytest.raises(CommandWorkerError):
        reader.load(command)


@pytest.mark.parametrize("mask", [0, 0o777])
def test_refresh_private_and_does_not_fall_back(tmp_path, mask):
    command, producer, reader, _, _ = setup_producer(tmp_path)
    source = RefreshingAuthoritySource(producer)
    old = os.umask(mask)
    try:
        assert source.load(command) == reader.load(command)
    finally:
        os.umask(old)
    assert (tmp_path / f"{command.id}.json").stat().st_mode & 0o777 == 0o600
    producer.sensors["quota"] = lambda _: {"value": {}, "provenance": "self-declared",
                                           "observed_at": 9000, "valid_until": 15000}
    with pytest.raises(CommandWorkerError):
        source.load(command)
    with pytest.raises(CommandWorkerError):
        reader.load(command)


def test_same_fd_reader_rejects_symlink_and_fifo(tmp_path):
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    moved = target.with_name("moved.json")
    target.rename(moved)
    target.symlink_to(moved)
    with pytest.raises(CommandWorkerError):
        reader.load(command)
    target.unlink()
    os.mkfifo(target, 0o600)
    with pytest.raises(CommandWorkerError):
        reader.load(command)


def test_worker_process_restart_refuses_stale_positive_then_scans_once(tmp_path):
    import multiprocessing

    from foundry.command_worker import EffectReceipt, ReceiptStore, RecipeResumeAuthority, _binding_digest
    from test_devhub_command_worker import FakeClient, WakeProvider, worker

    command, producer, reader, _, _ = setup_producer(tmp_path)
    command = replace(command, state="paused", next_event_sequence=4)
    previous = EffectReceipt(command.id, "paused", "f" * 64, 0, 0, "existing-attempt", 9_000)
    ReceiptStore(tmp_path / "receipts.sqlite3").record(
        command, _binding_digest(command), "effect-proven",
        lease_id=command.lease.id, effect=previous, now_ms=9_000,
    )
    source = RefreshingAuthoritySource(producer)
    ctx = multiprocessing.get_context("fork")

    class NoEffect(RuntimeError):
        pass

    class FixtureProvider(WakeProvider):
        recipe_resume_enabled = True

        def observe(self, item):
            return source.load(item).observation

        def read_recipe_resume_provenance(self, item, effect):
            from test_devhub_command_worker import fixture_deadline
            return RecipeResumeAuthority(item.id, effect.attempt_id, "DEVHUB-21",
                                         item.lease.id, item.next_event_sequence, fixture_deadline(12_000))

        def launch(self, *args, **kwargs):
            raise AssertionError("fixture must not invoke a provider")

        def resume(self, *args, **kwargs):
            raise NoEffect("fixture must stop at the recorded transition")

    def run(output, phase):
        client = FakeClient(command)
        controller = worker(tmp_path, client, FixtureProvider())
        if phase == "producer":
            source.load(command)
            output.send("positive")
            # Leave a once-valid positive on disk when this process dies.
            multiprocessing.Event().wait(30)
        elif phase == "missing":
            producer.sensors.pop("quota")
            outcomes = controller.run_once(command.project)
            assert len(outcomes) == 1 and outcomes[0].status == "refused"
            assert outcomes[0].detail == "revalidation_failed"
            assert not client.launch_events
            output.send("refused")
        else:
            assert controller.run_once(command.project)[0].status == "running"
            # Replay the wake at the already-running projection; it must not
            # produce another transition. No downstream provider is reachable.
            try:
                controller.resume_command(command.project, command.id)
            except NoEffect:
                pass
            output.send([event[2] for event in client.launch_events])

    for phase, expected in (("producer", "positive"), ("missing", "refused"), ("scan", ["running"])):
        receiver, sender = ctx.Pipe(duplex=False)
        process = ctx.Process(target=run, args=(sender, phase))
        process.start()
        sender.close()
        try:
            assert receiver.poll(10)
            assert receiver.recv() == expected
        finally:
            if phase != "producer":
                process.join(1)
            if process.is_alive():
                process.kill()
            process.join(5)
            receiver.close()
        assert process.exitcode == (-9 if phase == "producer" else 0)
        if phase == "missing":
            with pytest.raises(CommandWorkerError):
                reader.load(command)


@pytest.mark.timing_sensitive
def test_hung_adapter_is_bounded_and_other_command_progresses(tmp_path, monkeypatch):
    import multiprocessing
    import time

    from foundry import authority_producer

    monkeypatch.setattr(authority_producer, "ADAPTER_TIMEOUT_SECONDS", 0.4)
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    original = producer.canonical
    ctx = multiprocessing.get_context("fork")
    entered = tmp_path / "hung-entered"
    receive, send = ctx.Pipe(duplex=False)

    def hung(_):
        entered.touch()  # Open a local marker; no inherited adapter IPC.
        # Even a read ignoring SIGALRM cannot survive the parent deadline.
        import signal
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
        time.sleep(2)
        (tmp_path / "late-write").write_text("unsafe")
        return original(command)

    def refresh():
        producer.canonical = hung
        try:
            producer.publish(command)
        except CommandWorkerError as exc:
            send.send(str(exc))

    process = ctx.Process(target=refresh)
    process.start()
    send.close()
    try:
        deadline = time.monotonic() + 3
        while not entered.exists() and time.monotonic() < deadline:
            time.sleep(0.005)
        assert entered.exists()
        assert not target.exists()
        with pytest.raises(CommandWorkerError, match="in progress"):
            producer.publish(command)
        independent = replace(command, id="independent-command")
        def independent_canonical(item):
            result = original(item)
            result["value"]["command"]["id"] = item.id
            return result
        producer.canonical = independent_canonical
        producer.publish(independent)
        producer.canonical = original
        assert reader.load(independent)
        assert receive.poll(3)
        assert "timed out" in receive.recv()
        process.join(3)
        assert process.exitcode == 0
        with pytest.raises(CommandWorkerError):
            reader.load(command)
        time.sleep(2)
        assert not (tmp_path / "late-write").exists()
        assert not target.exists()
        assert producer.publish(command) == target
        assert reader.load(command)
    finally:
        if process.is_alive():
            process.kill()
        process.join(3)
        receive.close()


@pytest.mark.timing_sensitive
@pytest.mark.parametrize("callback", ["canonical", "quota", "current_head", "now_ms"])
def test_hung_callbacks_reap_children_and_reprobe(tmp_path, monkeypatch, callback):
    import time
    from foundry import authority_producer

    monkeypatch.setattr(authority_producer, "ADAPTER_TIMEOUT_SECONDS", 0.1)
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    def hang(*_):
        time.sleep(30)
    owner = producer.sensors if callback == "quota" else producer.__dict__
    previous = owner[callback]
    owner[callback] = hang
    for _ in range(3):
        start = time.monotonic()
        with pytest.raises(CommandWorkerError, match="timed out"):
            producer.publish(command)
        assert time.monotonic() - start < 2
        assert not target.exists()
        with pytest.raises(ChildProcessError):
            os.waitpid(-1, os.WNOHANG)
    owner[callback] = previous
    producer.publish(command)
    assert reader.load(command)


@pytest.mark.timing_sensitive
def test_killed_refresh_releases_lock_and_recovers_crash_debris(tmp_path, monkeypatch):
    import multiprocessing
    import signal
    import time
    from foundry import authority_producer

    monkeypatch.setattr(authority_producer, "ADAPTER_TIMEOUT_SECONDS", 0.3)
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    ctx = multiprocessing.get_context("fork")
    entered = tmp_path / "crash-adapter-pid"

    def hang(_):
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
        temporary = entered.with_suffix(".pending")
        temporary.write_text(str(os.getpid()))
        os.replace(temporary, entered)  # Atomic marker, no inherited IPC.
        time.sleep(30)

    def refresh():
        producer.canonical = hang
        producer.publish(command)

    process = ctx.Process(target=refresh)
    process.start()
    try:
        limit = time.monotonic() + 3
        while not entered.exists() and time.monotonic() < limit:
            time.sleep(0.005)
        assert entered.exists()
        child = int(entered.read_text())
        process.kill()
        process.join(3)
        assert process.exitcode == -signal.SIGKILL
        assert not target.exists()
        # The watchdog retains the exact command lock until its adapter
        # truly exits. This fences a surviving observer after worker death.
        from foundry.command_worker import CommandWorkerError
        deadline = time.monotonic() + 2
        while True:
            try:
                producer.publish(command)
                break
            except CommandWorkerError as exc:
                assert "in progress" in str(exc)
                assert time.monotonic() < deadline
                time.sleep(0.02)
        staging = tmp_path / f".{command.id}.json.staging"
        staging.mkdir(mode=0o700)
        (staging / f"{command.id}.json").write_bytes(b"crash debris")
        pending = tmp_path / f".{command.id}.json.pending"
        pending.write_bytes(b"crash debris")
        producer.publish(command)
        assert reader.load(command)
        assert not staging.exists() and not pending.exists()
        time.sleep(0.5)
        # macOS reaps orphaned children; Linux containers may retain zombies.
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            pass
        else:
            status = __import__("pathlib").Path(f"/proc/{child}/stat")
            assert status.exists() and status.read_text().split()[2] == "Z"
    finally:
        if process.is_alive():
            process.kill()
        process.join(3)


def test_reader_rejects_open_generation_revoked_while_parsing(tmp_path, monkeypatch):
    from foundry import authority_producer

    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    original = authority_producer.unwrap_snapshot

    def revalidate(*args):
        already_open = original(*args)
        target.unlink()
        return already_open

    monkeypatch.setattr(authority_producer, "unwrap_snapshot", revalidate)
    with pytest.raises(CommandWorkerError, match="generation disappeared"):
        reader.load(command)



@pytest.mark.parametrize("change", ["unlink", "replace"])
def test_reader_rejects_generation_revoked_during_final_clock(tmp_path, change):
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    calls = 0

    def clock():
        nonlocal calls
        calls += 1
        if calls == 3:
            if change == "unlink":
                target.unlink()
            else:
                producer.publish(command)
        return 10_000

    reader.now_ms = clock
    with pytest.raises(CommandWorkerError, match="generation (disappeared|changed)"):
        reader.load(command)
    assert calls == 3


def test_supervision_accepts_high_numbered_pipe_fds(monkeypatch):
    import fcntl

    from foundry import authority_producer

    original = os.pipe

    def high_pipe():
        low_read, low_write = original()
        high_read = high_write = None
        try:
            high_read = fcntl.fcntl(low_read, fcntl.F_DUPFD, 2048)
            high_write = fcntl.fcntl(low_write, fcntl.F_DUPFD, 2048)
            return high_read, high_write
        except BaseException:
            for fd in (high_read, high_write):
                if fd is not None:
                    os.close(fd)
            raise
        finally:
            os.close(low_read)
            os.close(low_write)

    monkeypatch.setattr(authority_producer.os, "pipe", high_pipe)
    assert authority_producer._bounded_read(lambda: {"ok": True}) == {"ok": True}


@pytest.mark.parametrize("error", [OSError, ValueError])
def test_supervision_failure_is_typed_refusal_and_other_command_can_continue(tmp_path, monkeypatch, error):
    from foundry import authority_producer
    from foundry.command_worker import CommandRevalidationError

    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    source = RefreshingAuthoritySource(producer)
    original = authority_producer.select.poll

    def failing_poll():
        raise error("simulated supervisor failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(authority_producer.select, "poll", failing_poll)
        with pytest.raises(CommandRevalidationError, match="supervision failed"):
            source.load(command)
    assert not target.exists()
    assert authority_producer.select.poll is original
    independent = replace(command, id="independent-command")
    canonical = producer.canonical

    def read_independent(item):
        result = canonical(item)
        result["value"]["command"]["id"] = item.id
        return result

    producer.canonical = read_independent
    producer.publish(independent)
    assert reader.load(independent)


def test_reader_rechecks_head_after_final_clock_callback(tmp_path):
    command, producer, reader, _, head = setup_producer(tmp_path)
    producer.publish(command)
    calls = 0

    def clock():
        nonlocal calls
        calls += 1
        if calls == 3:
            head[0] = "b" * 40
        return 10_000

    reader.now_ms = clock
    with pytest.raises(CommandWorkerError, match="HEAD mismatch"):
        reader.load(command)
    assert calls == 3


def test_reader_fences_elapsed_time_after_last_clock_sample(tmp_path, monkeypatch):
    from foundry import command_runtime

    command, producer, reader, _, _ = setup_producer(tmp_path)
    producer.publish(command)
    calls = 0
    monotonic = [1_000_000_000]

    def clock():
        nonlocal calls
        calls += 1
        if calls == 3:
            # The sampled clock was still valid but the callback / IPC took 5 ms.
            monotonic[0] += 5_000_000
            return 14_999
        return 10_000

    monkeypatch.setattr(command_runtime.time, "monotonic_ns", lambda: monotonic[0])
    reader.now_ms = clock
    with pytest.raises(CommandWorkerError, match="generation changed"):
        reader.load(command)
    assert calls == 3


@pytest.mark.parametrize("field,bad", [
    ("contract", []), ("contract", {}),
    ("required_gates", [{}]), ("approval.state", []),
])
def test_malformed_canonical_values_are_typed_refusals(tmp_path, field, bad):
    from foundry.command_worker import CommandRevalidationError

    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    original = producer.canonical

    def malformed(item):
        observation = original(item)
        value = observation["value"]
        if field == "required_gates":
            value["preview"]["plan"]["required_gates"] = bad
        elif field == "approval.state":
            value["approval"]["state"] = bad
        else:
            value[field] = bad
        return observation

    producer.canonical = malformed
    with pytest.raises(CommandRevalidationError):
        RefreshingAuthoritySource(producer).load(command)
    assert not target.exists()
    producer.canonical = original
    producer.publish(command)
    assert reader.load(command)


def test_partial_supervisor_pipe_allocation_releases_owned_descriptors(monkeypatch):
    from foundry import authority_producer

    original = os.pipe
    allocated = []

    def fail_second():
        if allocated:
            raise OSError("second pipe refused")
        pair = original()
        allocated.extend(pair)
        return pair

    with monkeypatch.context() as scoped:
        scoped.setattr(authority_producer.os, "pipe", fail_second)
        with pytest.raises(CommandWorkerError, match="supervision setup failed"):
            authority_producer._bounded_read(lambda: True)
    assert len(allocated) == 2
    for fd in allocated:
        with pytest.raises(OSError):
            os.fstat(fd)
    assert authority_producer._bounded_read(lambda: {"ok": True}) == {"ok": True}


def test_watchdog_wait_is_bounded_even_if_kernel_cannot_reap(monkeypatch):
    import time
    from foundry import authority_producer as module

    actual_waitpid = os.waitpid
    actual_fork = os.fork
    parent = os.getpid()
    watched = []
    pretend_stuck = [True]

    def track():
        pid = actual_fork()
        if os.getpid() == parent and pid > 0:
            watched.append(pid)
        return pid

    def nonreap(pid, flags):
        if os.getpid() == parent and watched and pid == watched[0] and pretend_stuck[0]:
            assert flags == os.WNOHANG
            return 0, 0
        return actual_waitpid(pid, flags)

    monkeypatch.setattr(os, "fork", track)
    monkeypatch.setattr(os, "waitpid", nonreap)
    monkeypatch.setattr(module, "WATCHDOG_REAP_GRACE_SECONDS", 0.02)
    start = time.monotonic()
    with pytest.raises(CommandWorkerError, match="quarantined"):
        module._bounded_read(lambda: {"ok": True}, scope="blocked-fixture")
    assert time.monotonic() - start < 1
    assert len(watched) == 1
    with pytest.raises(CommandWorkerError, match="quarantined"):
        module._bounded_read(lambda: True, scope="blocked-fixture")
    assert len(watched) == 1
    assert module._bounded_read(lambda: True, scope="independent-fixture") is True
    pretend_stuck[0] = False
    module._reap_quarantined_watchdogs()
    assert watched[0] not in module._quarantined_watchdogs
    assert module._bounded_read(lambda: True, scope="blocked-fixture") is True


def test_recover_owner_private_mode_zero_crash_debris(tmp_path):
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = tmp_path / f"{command.id}.json"
    lock = tmp_path / f".{command.id}.json.lock"
    staging = tmp_path / f".{command.id}.json.staging"
    lock.touch(mode=0o600)
    original_inode = lock.stat().st_ino
    lock.chmod(0)
    staging.mkdir(mode=0o700)
    (staging / target.name).write_bytes(b"partial private fixture")
    staging.chmod(0)
    assert producer.publish(command) == target
    assert lock.stat().st_ino == original_inode and lock.stat().st_mode & 0o777 == 0o600
    assert not staging.exists()
    assert reader.load(command)


def test_refuse_nonprivate_crash_debris_without_following_symlink(tmp_path):
    command, producer, _, _, _ = setup_producer(tmp_path)
    target = tmp_path / "unrelated-fixture"
    target.write_text("unchanged")
    target.chmod(0o644)
    link = tmp_path / f".{command.id}.json.lock"
    link.symlink_to(target)
    with pytest.raises(CommandWorkerError, match="not private"):
        producer.publish(command)
    assert target.read_text() == "unchanged" and target.stat().st_mode & 0o777 == 0o644


def test_publication_rechecks_head_after_final_clock_callback(tmp_path):
    command, producer, _, _, _ = setup_producer(tmp_path)
    head_file = tmp_path / "fixture-head"
    head_file.write_text("a" * 40)
    pending = tmp_path / f".{command.id}.json.pending"

    def clock():
        if pending.exists():
            head_file.write_text("b" * 40)
        return 10_000

    producer.now_ms = clock
    producer.current_head = head_file.read_text
    with pytest.raises(CommandWorkerError, match="HEAD mismatch"):
        producer.publish(command)
    assert not (tmp_path / f"{command.id}.json").exists()
    assert not pending.exists()

def test_claimed_composition_preserves_v1_and_requires_live_named_assignment(tmp_path):
    from unittest.mock import Mock

    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA

    command, producer, _, _, _ = setup_producer(tmp_path)
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    transport.mode.return_value = "local-v1"
    assert source.load(command).recipe_testers is None
    transport.plan.assert_not_called()
    tester = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_version": 1, "preview_digest": command.preview_digest,
        "snapshot_digest": command.snapshot_digest, "policy_digest": command.policy_digest,
        "plan_digest": _digest(producer.canonical(command)["value"]["preview"]["plan"]),
        "access_epoch": 1, "governance_version": 2, "approver": tester, "expires_at": 15_000,
        "recipe_testers": {"DEVHUB-21": tester, "DEVHUB-22": tester},
    }
    transport.mode.return_value = "named-v2"
    transport.plan.return_value = {"schema_version": PLAN_SCHEMA, "approved": {
        "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
        "approved_at": 9000, "binding": binding,
    }}
    assert source.load(command).recipe_plan_digest == _digest(binding)
    transport.plan.return_value = None
    with pytest.raises(CommandWorkerError, match="approuvé absent"):
        source.load(command)
    with pytest.raises(CommandWorkerError, match="leased command"):
        source.load(replace(command, lease=None))


@pytest.mark.parametrize("drift", ["head", "lease"])
def test_final_publication_revalidates_and_cleans_pending(tmp_path, drift):
    command, producer, reader, _, _ = setup_producer(tmp_path)
    target = producer.publish(command)
    pending = tmp_path / f".{command.id}.json.pending"
    if drift == "head":
        producer.current_head = lambda: ("b" if pending.exists() else "a") * 40
    else:
        producer.now_ms = lambda: 30_000 if pending.exists() else 10_000
    with pytest.raises(CommandWorkerError):
        producer.publish(command)
    assert not pending.exists() and not target.exists()
    with pytest.raises(CommandWorkerError):
        reader.load(command)


@pytest.mark.timing_sensitive
def test_failed_watchdog_handshake_reaps_started_adapter(tmp_path, monkeypatch):
    import time
    from foundry.authority_producer import _bounded_read

    identity = tmp_path / "adapter-pid"
    write = os.write

    def broken_handshake(fd, payload):
        if payload.isdigit():
            deadline = time.monotonic() + 1
            while not identity.exists() and time.monotonic() < deadline:
                time.sleep(0.005)
            raise BrokenPipeError("worker disappeared")
        return write(fd, payload)

    def hang():
        pending_identity = identity.with_suffix(".pending")
        pending_identity.write_text(str(os.getpid()))
        pending_identity.replace(identity)
        time.sleep(30)

    # A parallel test runner can own unrelated children. Check only the
    # watchdog created by this invocation, without reaping another test's PID.
    fork = os.fork
    parent = os.getpid()
    watchdogs = []

    def track_owned_watchdog():
        pid = fork()
        if os.getpid() == parent and pid > 0:
            watchdogs.append(pid)
        return pid

    monkeypatch.setattr(os, "fork", track_owned_watchdog)
    monkeypatch.setattr(os, "write", broken_handshake)
    with pytest.raises(CommandWorkerError, match="startup failed"):
        _bounded_read(hang)
    assert identity.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(identity.read_text()), 0)
    assert len(watchdogs) == 1
    with pytest.raises(ChildProcessError):
        os.waitpid(watchdogs[0], os.WNOHANG)


@pytest.mark.timing_sensitive
def test_publication_expiry_includes_final_read_and_reaping_time(tmp_path):
    import time

    command, producer, _, _, _ = setup_producer(tmp_path)
    pending = tmp_path / f".{command.id}.json.pending"

    def clock():
        if pending.exists():
            time.sleep(0.05)
            return 14_999
        return 10_000

    producer.now_ms = clock
    with pytest.raises(CommandWorkerError, match="expired"):
        producer.publish(command)
    assert not pending.exists()
    assert not (tmp_path / f"{command.id}.json").exists()


def test_failed_producer_does_not_abort_scan(tmp_path):
    from foundry.devhub_commands import CommandPage
    from test_devhub_command_worker import FakeClient, WakeProvider, worker

    command, producer, _, _, _ = setup_producer(tmp_path)
    second = replace(command, id="independent-command")
    producer.sensors.pop("quota")
    source = RefreshingAuthoritySource(producer)

    class TwoCommands(FakeClient):
        def list_commands(self, _project, *, cursor, limit):
            return CommandPage((command, second), None, False)

    class RefusedProvider(WakeProvider):
        def observe(self, item):
            return source.load(item).observation

        def launch(self, *args, **kwargs):
            raise AssertionError("no provider effect is authorized")

    client = TwoCommands(command)
    outcomes = worker(tmp_path, client, RefusedProvider()).run_once(command.project)
    assert [(item.command_id, item.status, item.detail) for item in outcomes] == [
        (command.id, "refused", "revalidation_failed"),
        (second.id, "refused", "revalidation_failed"),
    ]
    assert not client.launch_events


@pytest.mark.parametrize("mode", ["local-v1", "named-v2"])
@pytest.mark.parametrize("drift", ["head", "unlink", "replace", "expiry", "directory-mode"])
def test_claimed_composition_rechecks_same_generation_after_last_devhub_read(tmp_path, mode, drift):
    from unittest.mock import Mock

    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import CommandRevalidationError, _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA

    command, producer, _, clock, head = setup_producer(tmp_path)
    path = tmp_path / f"{command.id}.json"
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    publish = Mock(wraps=producer.publish)
    producer.publish = publish
    tester = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_version": 1, "preview_digest": command.preview_digest,
        "snapshot_digest": command.snapshot_digest, "policy_digest": command.policy_digest,
        "plan_digest": _digest(producer.canonical(command)["value"]["preview"]["plan"]),
        "access_epoch": 1, "governance_version": 2, "approver": tester, "expires_at": 15_000,
        "recipe_testers": {"DEVHUB-21": tester, "DEVHUB-22": tester},
    }
    live = {"schema_version": PLAN_SCHEMA, "approved": {
        "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
        "approved_at": 9000, "binding": binding,
    }}

    def invalidate():
        assert path.is_file()  # The original snapshot has already been published/read.
        if drift == "head":
            head[0] = "b" * 40
        elif drift == "unlink":
            path.unlink()
        elif drift == "replace":
            replacement_path = tmp_path / "other-generation"
            replacement_path.write_bytes(path.read_bytes())
            replacement_path.chmod(0o600)
            os.replace(replacement_path, path)  # Identical bytes, different generation.
        elif drift == "directory-mode":
            tmp_path.chmod(0o755)  # Same directory inode, no longer private.
        else:
            clock[0] = 15_000

    if mode == "local-v1":
        def mode_read(**_):
            invalidate()
            return mode
        transport.mode.side_effect = mode_read
    else:
        transport.mode.return_value = mode
        def plan_read(**_):
            invalidate()
            return live
        transport.plan.side_effect = plan_read

    try:
        with pytest.raises(CommandRevalidationError):
            source.load(command)
    finally:
        tmp_path.chmod(0o700)
    assert publish.call_count == 1  # Retrying with a new generation would hide the failure.
    if mode == "local-v1":
        transport.plan.assert_not_called()
    else:
        transport.plan.assert_called_once()


def test_named_plan_expiry_is_bounded_by_final_generation_witness(tmp_path):
    from unittest.mock import Mock

    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import CommandRevalidationError, _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA

    command, producer, _, _, _ = setup_producer(tmp_path)
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    tester = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_version": 1, "preview_digest": command.preview_digest,
        "snapshot_digest": command.snapshot_digest, "policy_digest": command.policy_digest,
        "plan_digest": _digest(producer.canonical(command)["value"]["preview"]["plan"]),
        "access_epoch": 1, "governance_version": 2, "approver": tester, "expires_at": 11_000,
        "recipe_testers": {"DEVHUB-21": tester, "DEVHUB-22": tester},
    }
    transport.mode.return_value = "named-v2"

    def plan_read(**_):
        # The local observation lives until 15000; the newly read plan expires
        # earlier, during the final witness, so the combined authority is stale.
        source.base.reader.now_ms = lambda: 12_000
        return {"schema_version": PLAN_SCHEMA, "approved": {
            "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
            "approved_at": 9000, "binding": binding,
        }}

    transport.plan.side_effect = plan_read
    with pytest.raises(CommandRevalidationError, match="generation changed"):
        source.load(command)


def test_produced_legacy_body_is_refused_without_breaking_standalone_legacy(tmp_path):
    import json

    from foundry.command_runtime import LEGACY_AUTHORITY_CONTRACT
    from foundry.command_worker import CommandRevalidationError

    command, producer, reader, _, _ = setup_producer(tmp_path)
    path = producer.publish(command)
    envelope = json.loads(path.read_text())
    body = envelope["document"]
    body["contract"] = LEGACY_AUTHORITY_CONTRACT
    body["local"].pop("provider_invocation_ceiling_cents")
    path.write_text(json.dumps(envelope))
    with pytest.raises(CommandRevalidationError, match="non-legacy contract"):
        reader.load(command)
    # The historic file-based compatibility path is intentionally not an
    # independently produced snapshot and remains readable as before.
    path.write_text(json.dumps(body))
    authority = reader.load(command)
    assert authority.observation.provider_invocation_ceiling_cents is None


def test_produced_reader_rejects_reused_source_identity(tmp_path):
    import json

    command, producer, reader, _, _ = setup_producer(tmp_path)
    path = producer.publish(command)
    envelope = json.loads(path.read_text())
    envelope["sources"]["quota"]["provenance"] = envelope["sources"]["budget"]["provenance"]
    path.write_text(json.dumps(envelope))
    with pytest.raises(CommandWorkerError, match="identities must be distinct"):
        reader.load(command)


def test_watchdog_closed_inherited_socket_finalizer_cannot_close_reused_fd():
    import errno
    import gc
    import socket

    from foundry.authority_producer import _bounded_read

    # An unreachable cyclic socket survives fork. The watchdog closes its
    # inherited descriptor directly, so the wrapper must not later finalize in
    # the adapter after that numerical descriptor is assigned a new socket.
    class StaleSocket:
        def __init__(self):
            self.sock = socket.socket()
            self.cycle = self

    enabled = gc.isenabled()
    gc.disable()
    stale = StaleSocket()
    inherited = stale.sock.fileno()
    del stale

    def callback():
        try:
            os.fstat(inherited)
        except OSError as exc:
            if exc.errno != errno.EBADF:
                raise
        else:
            raise AssertionError("inherited socket still open")
        new = socket.socket()
        if new.fileno() != inherited:
            os.dup2(new.fileno(), inherited)
            new.close()
            new = socket.socket(fileno=inherited)
        assert new.fileno() == inherited
        gc.collect()  # even explicit collection cannot finalize inherited cycles
        os.fstat(inherited)
        new.close()
        return True

    try:
        assert _bounded_read(callback) is True
    finally:
        gc.collect()
        if enabled:
            gc.enable()


@pytest.mark.timing_sensitive
def test_concurrent_watchdog_retains_only_own_lock_in_same_process(tmp_path, monkeypatch):
    import fcntl
    import threading
    import time

    from foundry import authority_producer as module

    monkeypatch.setattr(module, "ADAPTER_TIMEOUT_SECONDS", 1.0)
    other_path = tmp_path / "other-command.lock"
    own_path = tmp_path / "own-command.lock"
    other = os.open(other_path, os.O_CREAT | os.O_RDWR, 0o600)
    own = os.open(own_path, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
    entered = tmp_path / "adapter-started"
    outcomes = []

    def hung():
        entered.touch()
        time.sleep(20)
        return True

    def refresh():
        try:
            module._bounded_read(hung, close_fds=(own,), retain_fds=(own,), scope="own-command")
        except CommandWorkerError as exc:
            outcomes.append(str(exc))

    worker = threading.Thread(target=refresh)
    worker.start()
    try:
        limit = time.monotonic() + 3
        while not entered.exists() and time.monotonic() < limit:
            time.sleep(0.005)
        assert entered.exists() and worker.is_alive()
        # Closing the parent's OTHER lock releases it only if the watchdog
        # and adapter did not inherit ownership. Never use LOCK_UN here.
        os.close(other)
        other = None
        probe_other = os.open(other_path, os.O_RDWR)
        try:
            fcntl.flock(probe_other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(probe_other)
        # In contrast, the watchdog must retain its OWN lock until adapter exit.
        os.close(own)
        own = None
        probe_own = os.open(own_path, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(probe_own, fcntl.LOCK_EX | fcntl.LOCK_NB)
            worker.join(5)
            assert not worker.is_alive() and outcomes and "timed out" in outcomes[0]
            fcntl.flock(probe_own, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(probe_own)
    finally:
        for fd in (other, own):
            if fd is not None:
                os.close(fd)
        worker.join(5)


def test_child_descriptor_enumeration_unavailable_refuses_adapter(monkeypatch, tmp_path):
    from foundry import authority_producer as module

    real_listdir = os.listdir
    marker = tmp_path / "adapter-ran"

    def no_fd_directory(path):
        if path in ("/proc/self/fd", "/dev/fd"):
            raise PermissionError("fixture denied")
        return real_listdir(path)

    monkeypatch.setattr(module.os, "listdir", no_fd_directory)
    with pytest.raises(CommandWorkerError, match="startup failed"):
        module._bounded_read(lambda: marker.touch())
    assert not marker.exists()


@pytest.mark.timing_sensitive
@pytest.mark.parametrize("low_fd", [0, 1, 2])
def test_concurrent_watchdog_does_not_inherit_reused_standard_descriptor(tmp_path, low_fd):
    import subprocess
    import sys
    import textwrap

    # Do not close pytest's own standard streams: isolated child reproduces
    # the exact descriptor reuse, including an independently locked command.
    script = textwrap.dedent('''
        import fcntl, os, sys, threading, time
        from pathlib import Path
        from foundry import authority_producer as module
        from foundry.command_worker import CommandWorkerError
        root, low = Path(sys.argv[1]), int(sys.argv[2])
        module.ADAPTER_TIMEOUT_SECONDS = 0.6
        os.close(low)
        other = os.open(root / 'other.lock', os.O_CREAT | os.O_RDWR, 0o600)
        assert other == low
        own = os.open(root / 'own.lock', os.O_CREAT | os.O_RDWR, 0o600)
        for fd in (other, own):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        started = root / 'started'
        errors = []
        def callback():
            started.touch()
            time.sleep(20)
        def refresh():
            try:
                module._bounded_read(callback, close_fds=(own,), retain_fds=(own,))
            except CommandWorkerError as exc:
                errors.append(str(exc))
        thread = threading.Thread(target=refresh)
        thread.start()
        deadline = time.monotonic() + 3
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.005)
        assert started.exists() and thread.is_alive()
        os.close(other)
        probe = os.open(root / 'other.lock', os.O_RDWR)
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(probe)
        os.close(own)
        probe = os.open(root / 'own.lock', os.O_RDWR)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError('own lock released before adapter exit')
        thread.join(5)
        assert not thread.is_alive() and errors
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(probe)
        (root / 'passed').touch()
    ''')
    # pytest injects tooling into sys.path, not necessarily PYTHONPATH.
    from foundry import authority_producer as module
    tooling = os.path.dirname(os.path.dirname(os.path.realpath(module.__file__)))
    env = {**os.environ, "PYTHONPATH": tooling}
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path), str(low_fd)],
                            capture_output=True, timeout=10, env=env)
    assert result.returncode == 0 and (tmp_path / 'passed').exists(), result.stderr


@pytest.mark.timing_sensitive
def test_watchdog_capacity_includes_concurrent_live_and_quarantined(tmp_path, monkeypatch):
    import threading
    import time

    from foundry import authority_producer as module

    parent = os.getpid()
    real_fork, real_waitpid = os.fork, os.waitpid
    watched = set()
    lock = threading.Lock()
    allow_reap = threading.Event()
    outcomes = []
    monkeypatch.setattr(module, 'MAX_QUARANTINED_WATCHDOGS', 2)
    monkeypatch.setattr(module, 'ADAPTER_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(module, 'WATCHDOG_REAP_GRACE_SECONDS', 0.02)

    def track():
        pid = real_fork()
        if os.getpid() == parent and pid > 0:
            with lock:
                watched.add(pid)
        return pid

    def nonreap(pid, flags):
        if os.getpid() == parent and pid in watched and not allow_reap.is_set():
            assert flags == os.WNOHANG
            return 0, 0
        return real_waitpid(pid, flags)

    monkeypatch.setattr(os, 'fork', track)
    monkeypatch.setattr(os, 'waitpid', nonreap)

    def run(index):
        def callback():
            (tmp_path / str(index)).touch()
            time.sleep(20)
        try:
            module._bounded_read(callback, scope=index)
        except CommandWorkerError as exc:
            outcomes.append(str(exc))

    threads = [threading.Thread(target=run, args=(index,)) for index in range(2)]
    try:
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 3
        while not all((tmp_path / str(i)).exists() for i in range(2)) and time.monotonic() < deadline:
            time.sleep(0.005)
        assert all((tmp_path / str(i)).exists() for i in range(2))
        with pytest.raises(CommandWorkerError, match='capacity'):
            module._bounded_read(lambda: True, scope='third-live')
        for thread in threads:
            thread.join(5)
        assert not any(thread.is_alive() for thread in threads)
        assert len(outcomes) == 2 and all('quarantined' in error for error in outcomes)
        assert len(watched) == len(module._quarantined_watchdogs) == 2
        with pytest.raises(CommandWorkerError, match='capacity'):
            module._bounded_read(lambda: True, scope='third-quarantined')
    finally:
        allow_reap.set()
        for thread in threads:
            thread.join(5)
        deadline = time.monotonic() + 3
        while module._quarantined_watchdogs and time.monotonic() < deadline:
            module._reap_quarantined_watchdogs()
            time.sleep(0.005)
    assert not module._quarantined_watchdogs
    assert module._bounded_read(lambda: True, scope='third-after-reap') is True


def test_refresh_rejects_old_readable_snapshot_when_parent_alias_moves(tmp_path):
    from foundry.command_worker import CommandRevalidationError

    old_parent, new_parent = tmp_path / 'old', tmp_path / 'new'
    old_parent.mkdir()
    new_parent.mkdir()
    old, new = old_parent / 'authority', new_parent / 'authority'
    old.mkdir(mode=0o700)
    new.mkdir(mode=0o700)
    command, producer, standalone, clock, _ = setup_producer(old)
    old_file = producer.publish(command)
    initial = standalone.load(command)
    alias = tmp_path / 'alias'
    alias.symlink_to(old_parent, target_is_directory=True)
    producer.directory = alias / 'authority'
    source = RefreshingAuthoritySource(producer)
    assert source.reader.directory == old.resolve()
    alias.unlink()
    alias.symlink_to(new_parent, target_is_directory=True)
    clock[0] += 100
    # The producer can publish successfully via the new alias, but the cached
    # resolved reader still points to a different, valid old snapshot.
    with pytest.raises(CommandRevalidationError, match='published authority generation changed'):
        source.load(command)
    assert (new / old_file.name).is_file() and old_file.is_file()
    assert standalone.load(command) == initial


def test_refresh_rejects_published_file_replaced_with_identical_bytes(tmp_path, monkeypatch):
    from foundry.command_worker import CommandRevalidationError

    command, producer, _, _, _ = setup_producer(tmp_path)
    source = RefreshingAuthoritySource(producer)
    publish = producer.publish
    def replaced(*args, **kwargs):
        path, generation = publish(*args, **kwargs)
        fresh = path.with_name('replacement')
        fresh.write_bytes(path.read_bytes())
        fresh.chmod(0o600)
        os.replace(fresh, path)
        return path, generation
    monkeypatch.setattr(producer, 'publish', replaced)
    with pytest.raises(CommandRevalidationError, match='published authority generation changed'):
        source.load(command)


def test_refresh_checks_exact_publication_before_live_devhub_read(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import CommandRevalidationError

    command, producer, _, _, _ = setup_producer(tmp_path)
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    publish = producer.publish
    def replaced(*args, **kwargs):
        path, generation = publish(*args, **kwargs)
        path.unlink()
        path.write_text('{}')
        path.chmod(0o600)
        return path, generation
    monkeypatch.setattr(producer, 'publish', replaced)
    with pytest.raises(CommandRevalidationError, match='published authority generation changed'):
        source.load(command)
    transport.mode.assert_not_called()
    transport.plan.assert_not_called()


@pytest.mark.parametrize('validation_fails', [False, True])
def test_staging_is_anchored_when_parent_alias_moves_during_validation(tmp_path, monkeypatch, validation_fails):
    import fcntl
    from foundry.command_worker import CommandRevalidationError

    old_parent, new_parent = tmp_path / 'old', tmp_path / 'new'
    old_parent.mkdir()
    new_parent.mkdir()
    a, b = old_parent / 'authority', new_parent / 'authority'
    a.mkdir(mode=0o700)
    b.mkdir(mode=0o700)
    command, producer, _, _, _ = setup_producer(a)
    alias = tmp_path / 'alias'
    alias.symlink_to(old_parent, target_is_directory=True)
    producer.directory = alias / 'authority'
    source = RefreshingAuthoritySource(producer)
    name = f'{command.id}.json'
    # A legitimate independent refresh in B already owns the same per-command
    # lock and its private stage. A's directory switch must never touch it.
    b_lock = os.open(b / f'.{name}.lock', os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(b_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stage_b = b / f'.{name}.staging'
    stage_b.mkdir(mode=0o700)
    sentinel = stage_b / name
    sentinel.write_bytes(b'other active publisher')
    sentinel.chmod(0o600)
    initial_inode = sentinel.stat().st_ino
    validate = FileAuthoritySource._validate_staging

    def switched(cls, directory_fd, *args, **kwargs):
        assert os.fstat(directory_fd).st_ino == (a / f'.{name}.staging').stat().st_ino
        alias.unlink()
        alias.symlink_to(new_parent, target_is_directory=True)
        if validation_fails:
            raise CommandRevalidationError('fixture staging validation failed')
        return validate(directory_fd, *args, **kwargs)

    monkeypatch.setattr(FileAuthoritySource, '_validate_staging', classmethod(switched))
    try:
        if validation_fails:
            with pytest.raises(CommandRevalidationError, match='fixture staging validation failed'):
                source.load(command)
            assert not (a / name).exists()
        else:
            with pytest.raises(CommandRevalidationError, match='published authority generation changed'):
                source.load(command)
            assert not (a / name).exists()
        assert not (a / f'.{name}.staging').exists()
        assert sentinel.stat().st_ino == initial_inode and sentinel.read_bytes() == b'other active publisher'
        assert not (b / name).exists()
    finally:
        os.close(b_lock)

@pytest.mark.parametrize("when", ["after_publish", "after_read"])
def test_refresh_rechecks_configured_alias_after_exact_publication(tmp_path, monkeypatch, when):
    from foundry.command_worker import CommandRevalidationError

    old_parent, new_parent = tmp_path / "old", tmp_path / "new"
    old_parent.mkdir()
    new_parent.mkdir()
    a, b = old_parent / "authority", new_parent / "authority"
    a.mkdir(mode=0o700)
    b.mkdir(mode=0o700)
    command, producer, _, _, _ = setup_producer(a)
    alias = tmp_path / "alias"
    alias.symlink_to(old_parent, target_is_directory=True)
    producer.directory = alias / "authority"
    source = RefreshingAuthoritySource(producer)
    def switch():
        alias.unlink()
        alias.symlink_to(new_parent, target_is_directory=True)

    if when == "after_publish":
        publish = producer.publish
        def moved(*args, **kwargs):
            result = publish(*args, **kwargs)
            switch()
            return result
        monkeypatch.setattr(producer, "publish", moved)
        with pytest.raises(CommandRevalidationError, match="published authority generation changed"):
            source.load(command)
    else:
        authority = source.load(command)
        switch()
        with pytest.raises(CommandRevalidationError, match="published authority generation changed"):
            authority.verify_generation()
    assert (a / f"{command.id}.json").is_file()
    assert not list(b.iterdir())

def test_publish_revokes_only_its_owned_snapshot_if_alias_moves_at_rename(tmp_path, monkeypatch):
    from foundry.command_worker import CommandRevalidationError

    old_parent, new_parent = tmp_path / "old", tmp_path / "new"
    old_parent.mkdir()
    new_parent.mkdir()
    a, b = old_parent / "authority", new_parent / "authority"
    a.mkdir(mode=0o700)
    b.mkdir(mode=0o700)
    command, producer, _, _, _ = setup_producer(a)
    alias = tmp_path / "alias"
    alias.symlink_to(old_parent, target_is_directory=True)
    producer.directory = alias / "authority"
    source = RefreshingAuthoritySource(producer)
    name = f"{command.id}.json"
    sentinel = b / name
    sentinel.write_bytes(b"other generation")
    sentinel.chmod(0o600)
    replace_file = os.replace
    def moved(src, dst, **kwargs):
        result = replace_file(src, dst, **kwargs)
        if dst == name and kwargs.get("dst_dir_fd") is not None:
            alias.unlink()
            alias.symlink_to(new_parent, target_is_directory=True)
        return result
    monkeypatch.setattr(os, "replace", moved)
    with pytest.raises(CommandRevalidationError, match="published authority generation changed"):
        source.load(command)
    assert not (a / name).exists()
    assert sentinel.read_bytes() == b"other generation"

def test_final_file_witness_follows_configured_name_after_directory_check(tmp_path, monkeypatch):
    from foundry.command_worker import CommandRevalidationError

    old_parent, new_parent = tmp_path / "old", tmp_path / "new"
    old_parent.mkdir()
    new_parent.mkdir()
    a, b = old_parent / "authority", new_parent / "authority"
    a.mkdir(mode=0o700)
    b.mkdir(mode=0o700)
    command, producer, _, _, _ = setup_producer(a)
    alias = tmp_path / "alias"
    alias.symlink_to(old_parent, target_is_directory=True)
    producer.directory = alias / "authority"
    source = RefreshingAuthoritySource(producer)
    authority = source.load(command)
    name = f"{command.id}.json"
    sentinel = b / name
    sentinel.write_bytes((a / name).read_bytes())
    sentinel.chmod(0o600)
    open_dir = source.reader._open_directory
    def moved():
        fd = open_dir()
        alias.unlink()
        alias.symlink_to(new_parent, target_is_directory=True)
        return fd
    monkeypatch.setattr(source.reader, "_open_directory", moved)
    with pytest.raises(CommandRevalidationError, match="generation changed"):
        authority.verify_generation()
    assert sentinel.read_bytes() == (a / name).read_bytes()


@pytest.mark.parametrize("failure", ["stat", "mode"])
def test_failed_post_rename_metadata_revokes_owned_snapshot(tmp_path, monkeypatch, failure):
    from foundry.command_worker import CommandRevalidationError

    command, producer, _, _, _ = setup_producer(tmp_path)
    source = RefreshingAuthoritySource(producer)
    name = f"{command.id}.json"
    replaced = False
    actual_replace, actual_stat = os.replace, os.stat
    def replace(src, dst, **kwargs):
        nonlocal replaced
        result = actual_replace(src, dst, **kwargs)
        if dst == name and kwargs.get("dst_dir_fd") is not None:
            replaced = True
        return result
    def check(path, **kwargs):
        if replaced and path == name and kwargs.get("dir_fd") is not None:
            if failure == "stat":
                raise OSError("fixture stat refusal")
            os.chmod(path, 0o644, dir_fd=kwargs["dir_fd"])
        return actual_stat(path, **kwargs)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "stat", check)
    with pytest.raises(CommandRevalidationError):
        source.load(command)
    assert not (tmp_path / name).exists()

@pytest.mark.parametrize("stage", ["rename_expiry", "rename_head", "fsync_expiry", "fsync_head", "last_stat"])
def test_slow_or_changed_publication_is_revoked_before_success(tmp_path, monkeypatch, stage):
    import time

    command, producer, _, clock, head = setup_producer(tmp_path)
    name = f"{command.id}.json"
    target = tmp_path / name
    actual_replace, actual_fsync, actual_stat = os.replace, os.fsync, os.stat
    renamed = False
    def drift():
        if stage.endswith("head"):
            head[0] = "b" * 40
        else:
            clock[0] = 15_000
    def replace(src, dst, **kwargs):
        nonlocal renamed
        result = actual_replace(src, dst, **kwargs)
        if dst == name and kwargs.get("dst_dir_fd") is not None:
            renamed = True
            if stage.startswith("rename"):
                drift()
        return result
    def fsync(fd):
        result = actual_fsync(fd)
        if renamed and stage.startswith("fsync"):
            drift()
        return result
    def stat_file(path, **kwargs):
        if renamed and stage == "last_stat" and path == target:
            time.sleep(0.06)
        return actual_stat(path, **kwargs)
    if stage == "last_stat":
        producer.now_ms = lambda: 14_970 if target.exists() else clock[0]
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "stat", stat_file)
    with pytest.raises(CommandWorkerError, match="expired|HEAD mismatch"):
        producer.publish(command)
    assert renamed and not target.exists()

def test_publication_clock_rollback_cannot_extend_monotonic_expiry(tmp_path, monkeypatch):
    import time

    command, producer, _, clock, _ = setup_producer(tmp_path)
    name = f"{command.id}.json"
    target, pending = tmp_path / name, tmp_path / f".{name}.pending"
    actual_fsync = os.fsync
    def clock_read():
        if pending.exists():
            return 14_900
        return clock[0]
    producer.now_ms = clock_read
    def delayed_fsync(fd):
        result = actual_fsync(fd)
        if target.exists():
            time.sleep(0.13)
            clock[0] = 10_500  # still above initial sample, but rolls back past rename
        return result
    monkeypatch.setattr(os, "fsync", delayed_fsync)
    with pytest.raises(CommandWorkerError, match="expired"):
        producer.publish(command)
    assert not target.exists() and not pending.exists()


def test_rollback_during_pending_file_fsync_cannot_reset_pre_fsync_deadline(tmp_path, monkeypatch):
    import time

    command, producer, _, clock, _ = setup_producer(tmp_path)
    name = f"{command.id}.json"
    target, pending = tmp_path / name, tmp_path / f".{name}.pending"
    monotonic = [1_000_000_000]
    monkeypatch.setattr(time, "monotonic_ns", lambda: monotonic[0])
    validate = FileAuthoritySource._validate_staging
    actual_fsync = os.fsync
    expired_pending = False

    def near_deadline(cls, *args, **kwargs):
        validate(*args, **kwargs)
        clock[0] = 14_950  # final pre-pending sample is still fresh

    def delayed_fsync(fd):
        nonlocal expired_pending
        result = actual_fsync(fd)
        if pending.exists() and not expired_pending and not target.exists():
            expired_pending = True
            monotonic[0] += 60_000_000
            clock[0] = 10_500  # wall rolls back; HEAD and generation are unchanged
        return result

    monkeypatch.setattr(FileAuthoritySource, "_validate_staging", classmethod(near_deadline))
    monkeypatch.setattr(os, "fsync", delayed_fsync)
    with pytest.raises(CommandWorkerError, match="expired"):
        producer.publish(command)
    assert expired_pending
    assert not pending.exists() and not target.exists()


def test_refresh_keeps_producer_deadline_across_exact_file_read(tmp_path, monkeypatch):
    import time

    command, producer, _, clock, _ = setup_producer(tmp_path)
    source = RefreshingAuthoritySource(producer)
    path = tmp_path / f"{command.id}.json"
    pending = tmp_path / f".{command.id}.json.pending"
    monotonic = [1_000_000_000]
    monkeypatch.setattr(time, "monotonic_ns", lambda: monotonic[0])
    producer.now_ms = lambda: 14_950 if pending.exists() or path.exists() else clock[0]
    publish = producer.publish

    def delayed_publish(*args, **kwargs):
        result = publish(*args, **kwargs)
        assert path.is_file()
        monotonic[0] += 60_000_000
        producer.now_ms = lambda: 10_500
        return result

    monkeypatch.setattr(producer, "publish", delayed_publish)
    with pytest.raises(CommandWorkerError, match="generation changed"):
        source.load(command)


@pytest.mark.parametrize("stage", ["mode", "plan"])
def test_named_plan_rollback_preserves_deadline_from_before_live_read(tmp_path, monkeypatch, stage):
    import time
    from unittest.mock import Mock

    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import CommandRevalidationError, _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA

    command, producer, _, clock, _ = setup_producer(tmp_path)
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    publish = Mock(wraps=producer.publish)
    producer.publish = publish
    monotonic = [1_000_000_000]
    monkeypatch.setattr(time, "monotonic_ns", lambda: monotonic[0])
    tester = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_version": 1, "preview_digest": command.preview_digest,
        "snapshot_digest": command.snapshot_digest, "policy_digest": command.policy_digest,
        "plan_digest": _digest(producer.canonical(command)["value"]["preview"]["plan"]),
        "access_epoch": 1, "governance_version": 2, "approver": tester, "expires_at": 11_000,
        "recipe_testers": {"DEVHUB-21": tester, "DEVHUB-22": tester},
    }
    live = {"schema_version": PLAN_SCHEMA, "approved": {
        "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
        "approved_at": 9000, "binding": binding,
    }}

    def mode_read(**_):
        if stage == "mode":
            # Lower plan deadline becomes known only after the mode call.
            monotonic[0] += 1_100_000_000
            clock[0] = 10_400
        else:
            clock[0] = 10_900
        return "named-v2"

    def plan_read(**_):
        if stage == "plan":
            # Local snapshot is fresh until 15000; plan expires at 11000.
            monotonic[0] += 200_000_000
            clock[0] = 10_400
        return live

    transport.mode.side_effect = mode_read
    transport.plan.side_effect = plan_read
    with pytest.raises(CommandRevalidationError, match="plan de recette DevHub expiré"):
        source.load(command)
    assert publish.call_count == 1
    transport.plan.assert_called_once()


@pytest.mark.parametrize("rollback", [False, True])
def test_native_campaign_second_sidecar_read_keeps_original_deadline(tmp_path, monkeypatch, rollback):
    import time
    from unittest.mock import Mock

    from foundry.campaign_runtime import CampaignCommandEffectProvider
    from foundry.command_runtime import LiveRecipeAuthoritySource
    from foundry.command_worker import _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA

    command, producer, _, clock, _ = setup_producer(tmp_path)
    transport = Mock()
    source = LiveRecipeAuthoritySource.for_claimed_producer(producer, lambda: transport)
    monotonic = [1_000_000_000]
    monkeypatch.setattr(time, "monotonic_ns", lambda: monotonic[0])
    tester = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_version": 1, "preview_digest": command.preview_digest,
        "snapshot_digest": command.snapshot_digest, "policy_digest": command.policy_digest,
        "plan_digest": _digest(producer.canonical(command)["value"]["preview"]["plan"]),
        "access_epoch": 1, "governance_version": 2, "approver": tester, "expires_at": 11_000,
        "recipe_testers": {"DEVHUB-21": tester, "DEVHUB-22": tester},
    }
    live = {"schema_version": PLAN_SCHEMA, "approved": {
        "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
        "approved_at": 9000, "binding": binding,
    }}
    transport.mode.return_value = "named-v2"
    transport.plan.return_value = live
    authority = source.load(command)
    assert authority.recipe_plan_digest == _digest(binding)
    # This is the actual provider whose pending/resume path independently
    # reads the same sidecar after the first validated live composition.
    provider = CampaignCommandEffectProvider(source, root=tmp_path, state_directory=tmp_path / "state", owner_id="worker-1")
    clock[0] = 10_900

    def second_read(**_):
        if rollback:
            monotonic[0] += 200_000_000
            clock[0] = 10_400
        return live

    transport.plan.side_effect = second_read
    verified = provider._verified_recipe_plan(command, authority, transport)
    if rollback:
        assert verified is None
    else:
        assert verified is not None and verified[0] == binding and verified[2] == 11_000
    assert transport.plan.call_count == 2
