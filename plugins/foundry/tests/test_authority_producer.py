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
            return RecipeResumeAuthority(item.id, effect.attempt_id, "DEVHUB-21",
                                         item.lease.id, item.next_event_sequence, 12_000)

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
            try:
                controller.run_once(command.project)
            except CommandWorkerError:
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


def test_unknown_refresh_is_not_readable_while_adapter_is_waiting(tmp_path):
    import threading

    command, producer, reader, _, _ = setup_producer(tmp_path)
    producer.publish(command)
    entered, finish = threading.Event(), threading.Event()

    def revoked(_):
        entered.set()
        assert finish.wait(5)
        return None

    producer.canonical = revoked
    failures = []

    def refresh():
        try:
            producer.publish(command)
        except CommandWorkerError as exc:
            failures.append(exc)

    thread = threading.Thread(target=refresh)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(CommandWorkerError, match="absente"):
            reader.load(command)
    finally:
        finish.set()
        thread.join(5)
    assert len(failures) == 1 and not thread.is_alive()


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
