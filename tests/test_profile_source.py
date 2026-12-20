import pytest

from image_matcher.data_collection.profile_source import load_candidates
from image_matcher.errors import CandidateSourceError


def test_folder_is_searched_recursively_for_images(tmp_path):
    (tmp_path / "sub").mkdir()
    for name in ("b.jpg", "a.PNG", "notes.txt", "sub/b.jpg"):
        (tmp_path / name).touch()
    batch = load_candidates(tmp_path)
    assert {c.candidate_id for c in batch.candidates} == {"a.PNG", "b.jpg", "sub/b.jpg"}
    assert batch.problems == []


def test_csv_paths_are_relative_to_the_csv(tmp_path):
    manifest = tmp_path / "people.csv"
    manifest.write_text("username,image_path\nana,pics/ana.jpg\n", encoding="utf-8-sig")
    (candidate,) = load_candidates(manifest).candidates
    assert candidate.candidate_id == "ana"
    assert candidate.image_path == tmp_path / "pics" / "ana.jpg"


def test_bad_csv_rows_are_reported_and_skipped(tmp_path):
    manifest = tmp_path / "people.csv"
    manifest.write_text(
        "username,image_path\nana,a.jpg\n,b.jpg\nben\nana,c.jpg\ncleo,d.jpg\n"
    )
    batch = load_candidates(manifest)
    assert [c.label for c in batch.candidates] == ["ana", "cleo"]
    assert [p.split(":")[0] for p in batch.problems] == [
        "people.csv line 3",
        "people.csv line 4",
        "people.csv line 5",
    ]


@pytest.mark.parametrize("content", [b"", b"name,file\na,b\n", b"\xff\xfe\x00bad"])
def test_unusable_csv_is_rejected(tmp_path, content):
    manifest = tmp_path / "people.csv"
    manifest.write_bytes(content)
    with pytest.raises(CandidateSourceError):
        load_candidates(manifest)


def test_missing_source_is_rejected(tmp_path):
    with pytest.raises(CandidateSourceError):
        load_candidates(tmp_path / "nowhere")
