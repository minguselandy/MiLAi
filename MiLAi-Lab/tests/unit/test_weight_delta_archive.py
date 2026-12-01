"""Closed weight storage preserves exact bytes and refuses incomplete or overwritten restores."""

import os

import pytest

from milai_lab.harness.weight_delta_archive import archive_weight, restore_weight


def test_delta_roundtrip_preserves_bytes_metadata_and_retained_base(tmp_path):
    base, target = tmp_path / "base", tmp_path / "target"
    anchor = bytes(range(256)) * 600
    expected = b"different header" + anchor[16:-5] + b"tail!"
    base.write_bytes(anchor)
    target.write_bytes(expected)
    target.chmod(0o640)
    os.utime(target, ns=(1234567890000000000, 1234567890000000000))
    report = archive_weight(target, base, tmp_path / "checkpoint.xor.gz")
    assert not target.exists() and base.read_bytes() == anchor
    metadata = tmp_path / "checkpoint.xor.json"
    assert restore_weight(metadata) == target
    assert target.read_bytes() == expected and target.stat().st_mode & 0o777 == 0o640
    assert target.stat().st_mtime_ns == report["mtime_ns"]
    with pytest.raises(FileExistsError):
        restore_weight(metadata)
    assert target.read_bytes() == expected


def test_truncated_delta_cannot_publish_a_partial_checkpoint(tmp_path):
    base, target = tmp_path / "base", tmp_path / "target"
    base.write_bytes(b"a" * 10000)
    target.write_bytes(b"b" * 10000)
    delta = tmp_path / "checkpoint.xor.gz"
    archive_weight(target, base, delta)
    delta.write_bytes(delta.read_bytes()[:-8])
    with pytest.raises((EOFError, ValueError)):
        restore_weight(tmp_path / "checkpoint.xor.json")
    assert not target.exists() and not list(tmp_path.glob("*.restore-tmp"))


def test_wrong_size_or_shared_target_is_not_removed(tmp_path):
    base, target = tmp_path / "base", tmp_path / "target"
    base.write_bytes(b"base")
    target.write_bytes(b"different size")
    with pytest.raises(ValueError):
        archive_weight(target, base, tmp_path / "first.gz")
    target.write_bytes(b"same")
    os.link(target, tmp_path / "alias")
    with pytest.raises(ValueError):
        archive_weight(target, base, tmp_path / "second.gz")
    assert target.read_bytes() == b"same"


def test_four_lane_archive_handles_partial_words_and_multiple_blocks(tmp_path, monkeypatch):
    from milai_lab.harness import weight_delta_archive as codec

    monkeypatch.setattr(codec, "CHUNK", 28)
    base = tmp_path / "base"
    actual = tmp_path / "actual"
    first = bytes(range(81))
    original = bytes((i * 19) % 256 for i in range(81))
    base.write_bytes(first)
    actual.write_bytes(original)
    metadata = archive_weight(
        actual,
        base,
        tmp_path / "control.xor.gz",
        byte_planes=True,
        compression_level=2,
        restore_workspace=tmp_path,
    )
    assert not actual.exists() and metadata["no_sha_validation"]
    assert (
        restore_weight(tmp_path / "control.xor.json", tmp_path / "unpacked").read_bytes()
        == original
    )
    assert base.read_bytes() == first


def test_closed_archive_native_loader_and_once_per_dispatch(tmp_path):
    from milai_lab.methods.pretrained_control import deployment_weights, native_weight_file

    directory = tmp_path / "epoch-2"
    directory.mkdir()
    base = tmp_path / "parent.pt"
    base.write_bytes(bytes(range(167)))
    weight = directory / "control.pt"
    payload = bytes(reversed(range(167)))
    weight.write_bytes(payload)
    archive_weight(
        weight, base, directory / "control.xor.gz", byte_planes=True, restore_workspace=tmp_path
    )
    with deployment_weights([directory, directory]) as sources:
        assert sources == {str(directory.resolve()): len(payload)}
        with native_weight_file(directory) as first, native_weight_file(directory) as second:
            assert first == second and first.read_bytes() == payload
    assert not first.exists() and not weight.exists()
    with native_weight_file(directory) as restored:
        assert restored.read_bytes() == payload


def test_published_epoch_reloads_after_atomic_directory_move(tmp_path):
    import json

    import torch

    from milai_lab.methods.pretrained_control import native_weight_file
    from milai_lab.runners.control_r2_storage import save_epoch

    class Tiny:
        def __init__(self, value):
            self.value = value

        def save(self, path):
            path.mkdir(parents=True)
            torch.save({"weight": self.value}, path / "control.pt")
            (path / "controller.json").write_text(
                json.dumps({"quality_semantics": "signed_advantage"})
            )

    base = tmp_path / "base"
    Tiny(torch.zeros(16)).save(base)
    values = torch.arange(16, dtype=torch.float32)
    dest = tmp_path / "fit" / "epoch-2"
    dest.parent.mkdir()
    save_epoch(Tiny(values), dest, base / "control.pt", tmp_path, compact=True)
    metadata = json.loads((dest / "control.xor.json").read_text())
    assert metadata["delta"] == str(dest / "control.xor.gz")
    assert not (dest / "control.pt").exists()
    with native_weight_file(dest) as path:
        assert torch.equal(torch.load(path, weights_only=True)["weight"], values)
    assert not path.exists()
