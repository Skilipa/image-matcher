import pytest

from image_matcher import engine
from image_matcher.cli import main
from synthetic import make_avatar, make_scene


@pytest.fixture
def files(tmp_path):
    pictures = tmp_path / "pictures"
    pictures.mkdir()
    for seed in range(10):
        make_scene(seed, (300, 400)).save(pictures / f"p{seed}.png")
    target = tmp_path / "avatar.png"
    make_avatar(make_scene(4, (300, 400))).save(target)
    return target, pictures, tmp_path / "out"


def test_end_to_end(files, capsys):
    target, pictures, out = files
    (pictures / "broken.jpg").write_bytes(b"nope")
    code = main([str(target), str(pictures), "-o", str(out), "--keep", "10"])
    assert code == 0
    output = capsys.readouterr().out
    assert "1. p4" in output
    assert "10x fewer" in output
    (run_dir,) = out.iterdir()
    assert [p.name for p in (run_dir / "shortlist").iterdir()] == ["0001_p4.png"]
    log = (run_dir / "run.log").read_text(encoding="utf-8")
    assert "Run started" in log
    assert "broken.jpg failed" in log


def test_missing_target_stops_before_creating_output(files, capsys):
    _, pictures, out = files
    assert main(["missing.png", str(pictures), "-o", str(out)]) == 2
    assert "not found" in capsys.readouterr().err
    assert not out.exists()


def test_limit(files, capsys):
    target, pictures, out = files
    assert main([str(target), str(pictures), "-o", str(out), "--limit", "3"]) == 0
    assert "Checked 3 pictures" in capsys.readouterr().out


@pytest.mark.parametrize("keep", ["0", "101", "abc"])
def test_invalid_keep(files, keep):
    target, pictures, _ = files
    with pytest.raises(SystemExit):
        main([str(target), str(pictures), "--keep", keep])


def test_web_search(files, capsys, monkeypatch):
    target, pictures, out = files
    asked = []

    def collect(text, folder, cancel, limit, on_status):
        asked.append((text, limit))
        on_status("Searching")
        return engine.load_candidates(pictures)

    monkeypatch.setattr(engine, "collect_web_pictures", collect)
    assert main([str(target), "--web", "a tower", "-o", str(out), "--limit", "9"]) == 0
    assert asked == [("a tower", 9)]
    output = capsys.readouterr().out
    assert "Searching" in output
    assert "1. p4" in output


@pytest.mark.parametrize("extra", [[], ["pictures", "--web", "a tower"], ["--web", " "]])
def test_needs_exactly_one_source_of_pictures(files, extra):
    with pytest.raises(SystemExit):
        main([str(files[0]), *extra])
