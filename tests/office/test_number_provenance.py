"""숫자 출처 대조. 2026-12-10~11 SK텔레콤 실제 실행에서 나온 문장과 근거를 줄여 쓴다. 모델·DB 호출 없음."""
from decimal import Decimal

import pytest

from sai_research_office.number_provenance import ProvenanceChecker, cited_ids, read_numbers

# S64: 장기차입금 주석 표 (단위 표시가 조각에 없다)
BORROWING_TABLE = ("Mizuho Bank, Ltd. | 2.75 | 2027. 9.22 | 200,000 | -\n합 계 | 503,125 | 515,625\n"
                   "차감잔액 | 503,125 | 515,600\n차감: 유동성대체 | (203,125) | (312,475)\n장기차입금 | 300,000 | 203,125")
# S38: 사업부문별 매출 표
SEGMENT_TABLE = "| 부문 | 2025년 | 비중 | 2024년 |\n| 이동통신 | 12조 5,000억 원 | 73% | 12조 9,000억 원 |\n| 기타 | 3,556억 원 | 2% | 5,470억 원 |"
# S1·S3: C가 DB에서 가져온 근거
DB_REVENUE = "2025년 매출액: 17099213000000원"
DB_OPERATING = "2025년 영업이익: 1073215000000원"
LEDGER = [
    {"label": "영업이익", "value": "1073215000000", "unit": "원"},
    {"label": "매출액 증감률", "value": "-4.689896535842233672223724401", "unit": "%"},
    {"label": "영업이익 증감률", "value": "-41.14238769250343724309795553", "unit": "%"},
]


def checker():
    return ProvenanceChecker({"S64": BORROWING_TABLE, "S38": SEGMENT_TABLE, "S1": DB_REVENUE, "S3": DB_OPERATING}, LEDGER)


def statuses(text):
    return [(r.mention.raw, r.status) for r in checker().check_paragraph(text)]


# ---------- 숫자 읽기 ----------

@pytest.mark.parametrize("text, kind, value", [
    ("영업이익은 1조 732억원입니다", "won", Decimal("1073200000000")),
    ("매출은 17조 992억 원", "won", Decimal("17099200000000")),
    ("기타 3,556억 원", "won", Decimal("355600000000")),
    ("차감잔액 503,125백만원", "won", Decimal("503125000000")),
    ("매출액: 17,099,213,000,000원", "won", Decimal("17099213000000")),
    ("전년 대비 4.7% 감소", "pct", Decimal("4.7")),
    ("부채비율 132.4%p 상승", "pct", Decimal("132.4")),
    ("△1,234억원", "won", Decimal("123400000000")),
])
def test_reads_amounts_and_ratios_without_sign(text, kind, value):
    [mention] = read_numbers(text)
    assert (mention.kind, mention.value) == (kind, value)


def test_tolerance_is_half_of_last_shown_digit():
    [amount] = read_numbers("5,031억원")
    [rate] = read_numbers("4.7%")
    assert (amount.tolerance, rate.tolerance) == (Decimal("5E+7"), Decimal("0.05"))


@pytest.mark.parametrize("text", [
    "2025년 연결 기준", "만기 2027. 9.13", "2025.11.28 상환", "2025년 3월 31일 현재",
    "근거 [S38] [00159023_2025_consolidated_20260318000532.S36]",
    "소송 3건, 3개월 CD", "Bank of China 130,000", "(*1) 주석",
])
def test_skips_dates_citations_counts_and_unitless_numbers(text):
    assert read_numbers(text) == []


def test_reads_citation_ids_with_and_without_target_key():
    text = "매출 [S1] [S2], 현금 [00159023_2025_consolidated_20260318000532.S36]"
    assert cited_ids(text) == ("S1", "S2", "S36")


# ---------- 지난 실패 네 건: 원문이 맞았으므로 통과 ----------

def test_gross_borrowing_from_note_table_passes():
    """42cb0b63: 차감잔액 503,125를 '장기차입금'으로 뽑아 막혔다."""
    text = "총 장기차입금 차감잔액은 약 503,125백만원이며, 순장기차입금은 300,000백만원입니다.[S64]"
    assert statuses(text) == [("503,125백만원", "cited"), ("300,000백만원", "cited")]


def test_rounded_amount_matches_unitless_table_in_million_won():
    assert statuses("차감잔액은 5,031억원입니다.[S64]") == [("5,031억원", "cited")]


def test_current_year_amount_passes_without_period_label():
    """71f4196c: 2025년 값에 '전기' 표시를 붙여 막혔다. 이제 기간 표시가 없다."""
    text = "SK텔레콤의 2025년 연결 영업이익은 1조 732억원입니다.[S3]"
    assert statuses(text) == [("1조 732억원", "cited")]


def test_decrease_rate_passes_against_signed_ledger_value():
    """abab6fbf: '4.7% 감소'를 +4.7로 뽑아 막혔다. 근거에 없고 장부(-4.69%)에 있다."""
    text = "매출은 전년 대비 4.7% 감소했고, 영업이익은 41.1% 감소했습니다.[S1]"
    assert statuses(text) == [("4.7%", "ledger"), ("41.1%", "ledger")]


def test_segment_row_passes_with_paragraph_citation():
    """fcde8b44: '기타' 부문 매출을 '매출액'으로 뽑아 막혔다. 문장 인용이 없어도 문단 인용으로 찾는다."""
    text = "사업부문별 매출은 다음과 같습니다.[S38]\n| 기타 | 3,556억 원 | 2% | 5,470억 원 |"
    result = statuses(text)
    assert ("3,556억 원", "paragraph") in result and ("5,470억 원", "paragraph") in result


# ---------- 막아야 하는 숫자 ----------

def test_fabricated_amount_is_missing():
    assert statuses("영업이익은 1조 9,000억원입니다.[S3]") == [("1조 9,000억원", "missing")]


def test_feedback_difference_copied_into_summary_is_missing():
    """42cb0b63: D가 Guard 피드백의 '67.7% 차이'를 옮겨 썼다. 출처에 없는 계산 숫자다."""
    text = "DB 3,000억원과 비교 시 약 67.7% 차이가 있습니다.[S64]"
    assert ("67.7%", "missing") in statuses(text)


def test_seven_percent_change_is_not_accepted_from_cited_source():
    assert statuses("영업이익은 1조 1,483억원입니다.[S3]") == [("1조 1,483억원", "missing")]


# ---------- 인용이 없거나 다른 근거에 있는 숫자 ----------

def test_number_in_uncited_other_source_passes_with_other_source_status():
    [result] = checker().check_paragraph("매출액은 17조 992억원입니다.")
    assert (result.status, result.source_ids) == ("other_source", ("S1",))


def test_wrong_citation_falls_back_to_other_source():
    [result] = checker().check_paragraph("매출액은 17조 992억원입니다.[S64]")
    assert (result.status, result.cited_ids, result.source_ids) == ("other_source", ("S64",), ("S1",))


def test_check_keeps_paragraph_boundaries():
    results = checker().check(["사업부문 표입니다.[S38]", "| 기타 | 3,556억 원 |"])
    assert [r.status for r in results] == ["other_source"]


def test_a_unit_written_with_a_space_and_a_number_after_a_year_are_read_whole():
    from sai_research_office.number_provenance import read_numbers
    text = '기타부문 영업손실은 2025년 238,068백만 원, 2024년 367,119백만원입니다. 2025년 5.3% 늘었습니다.'
    assert sorted(m.value for m in read_numbers(text)) == [Decimal('5.3'), 238_068 * 10**6, 367_119 * 10**6]


def test_dates_are_still_not_read_as_numbers():
    from sai_research_office.number_provenance import read_numbers
    assert read_numbers('2025.11.28, 2027. 9.13, 2025년 3월 31일, 2025. 12. 31. 현재') == []
