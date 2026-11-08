import pytest
from dragontools.subtitle.extraction_selection import select_extraction_streams


@pytest.mark.parametrize("wanted,indices,fallback", [
    ((), [1,2,3,4], False),
    (("en",), [2,3], False),
    (("eng",), [2,3], False),
    (("deu", "en"), [1,2,3], False),
    (("ja",), [1,2,3,4], True),
    (("ja", "en"), [2,3], False),
])
def test_language_selection(wanted, indices, fallback):
    streams = [{"index": i, "tags": {"language": lang}} for i, lang in
        [(1,"ger"), (2,"eng"), (3,"en"), (4,"und")]]
    selected, used_fallback = select_extraction_streams(streams, wanted)
    assert [s["index"] for s in selected] == indices
    assert used_fallback == fallback


def test_empty_video_and_missing_tags():
    assert select_extraction_streams([], ("en",)) == ([], False)
    assert select_extraction_streams([{"index": 1}], ("en",)) == ([{"index": 1}], True)
