from pathlib import Path
from types import SimpleNamespace

from dragontools.worker.media_contract_types import ExpectedMediaContract
from dragontools.worker.workflow_engine import ConversionWorkflowRunner
from dragontools.worker.workflow_recovery import ConversionRecovery


def test_verified_candidate_is_reused_after_install_failure(tmp_path):
    source = tmp_path / "source.mkv"
    source.write_bytes(b"original")
    old = tmp_path / "source_H265.mkv"
    unused = tmp_path / "source_H265_1.mkv"
    calls = []

    def build_plan(ctx, _override):
        ctx.base_dir = tmp_path
        ctx.output_path = str(unused if old.exists() else old)
        ctx.expected_media_contract = ExpectedMediaContract("mkv", "hevc", 1, (), ())

    def process(ctx, _override):
        calls.append("encode")
        Path(ctx.output_path).write_bytes(b"verified output")

    def publish(ctx):
        calls.append("publish")
        assert Path(ctx.output_path) == old
        if calls.count("publish") == 1:
            raise PermissionError("locked destination")

    services = SimpleNamespace(
        analyze=lambda _ctx: None, build_plan=build_plan, process=process, replace=publish,
        verify=lambda _ctx: calls.append("verify"),
        verify_recovered_candidate=lambda _ctx: calls.append("verify-recovered"),
        recovery_settings=lambda: {},
        cleanup=lambda _ctx: None, fail=lambda *_args: None, finalize=lambda _ctx: None,
    )
    recovery_dir = tmp_path / "recovery"
    runner = ConversionWorkflowRunner(
        services, replace_original=False,
        recovery_factory=lambda path: ConversionRecovery(path, log=lambda _msg: None, directory=recovery_dir),
    )

    assert not runner.run(str(source), {})
    assert runner.run(str(source), {})
    assert calls == ["encode", "verify", "publish", "verify-recovered", "publish"]
    assert list(recovery_dir.iterdir()) == []
