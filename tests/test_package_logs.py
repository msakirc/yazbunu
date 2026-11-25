"""init_logging(package_logs=...) routes chosen logger prefixes to their own JSONL."""
import json
import logging

from yazbunu import init_logging, safe_rotator


def _docs(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_package_logs_route_to_own_file_and_not_root(tmp_path):
    init_logging(log_dir=str(tmp_path), project="pl", console=False,
                 package_logs={"pkg_a": "a.jsonl", "pkg_b": "shared.jsonl", "pkg_c": "shared.jsonl"})
    logging.getLogger("pkg_a.sub").info("from a")
    logging.getLogger("pkg_b").info("from b")
    logging.getLogger("pkg_c").info("from c")
    logging.getLogger("elsewhere").info("from root")
    for h in logging.getLogger().handlers + logging.getLogger("pkg_a").handlers:
        h.flush()

    assert [d["msg"] for d in _docs(tmp_path / "a.jsonl")] == ["from a"]
    assert sorted(d["msg"] for d in _docs(tmp_path / "shared.jsonl")) == ["from b", "from c"]
    root_msgs = [d["msg"] for d in _docs(tmp_path / "pl.jsonl")]
    assert "from root" in root_msgs
    assert not {"from a", "from b", "from c"} & set(root_msgs)


def test_safe_rotator_replaces_existing_dest(tmp_path):
    src, dest = tmp_path / "x.jsonl", tmp_path / "x.jsonl.1"
    src.write_text("new")
    dest.write_text("old")
    safe_rotator(str(src), str(dest))
    assert dest.read_text() == "new"
    assert not src.exists()
