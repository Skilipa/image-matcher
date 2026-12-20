import json

from image_matcher.models import ComparisonResult, ComparisonStatus


def test_result_serialises_to_json():
    result = ComparisonResult(
        candidate_id="example_001",
        status=ComparisonStatus.COMPLETED,
        phash_distance=3,
        orb_good_matches=28,
        orb_match_ratio=0.42,
        is_potential_match=True,
    )
    assert json.loads(json.dumps(result.to_dict())) == {
        "candidate_id": "example_001",
        "status": "completed",
        "alignment_score": None,
        "phash_distance": 3,
        "orb_good_matches": 28,
        "orb_match_ratio": 0.42,
        "is_potential_match": True,
        "error": None,
    }


def test_failed_result_makes_no_match_decision():
    result = ComparisonResult("bad", ComparisonStatus.FAILED, error="corrupt")
    assert result.is_potential_match is None
    assert result.phash_distance is None
