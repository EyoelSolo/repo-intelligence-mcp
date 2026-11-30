from app.web.app import NOTICE_NUMBER


def test_notice_number_is_found_in_a_question():
    match = NOTICE_NUMBER.search("What about permit 50000436647 and its acts?")
    assert match and match.group(1) == "50000436647"


def test_plain_numbers_and_dates_are_not_notice_numbers():
    assert NOTICE_NUMBER.search("Tell me about 2020-11-03") is None
    assert NOTICE_NUMBER.search("I have 3 questions") is None
