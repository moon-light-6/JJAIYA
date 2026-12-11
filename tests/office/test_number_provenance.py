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


# ---------- 보고서 작성 입력 정리 ----------

from sai_research_office.number_provenance import drop_flagged_sentences, reader_limitations


def test_reader_limitations_drop_internal_stop_reason_and_feedback_suffix():
    notes = ['조사 종료 이유: max_rounds', '미해결 질문: 소송 건수는? 추가 검토: 계획 승인, 진행',
             '미해결 질문: 소송 건수는?', '감사의견 근거를 찾지 못했습니다.']
    assert reader_limitations(notes) == ['공시에서 확인하지 못함: 소송 건수는?', '감사의견 근거를 찾지 못했습니다.']


def test_reader_limitations_strip_citations_and_question_endings():
    """83dc8310: 한계 문장의 엉뚱한 [S2]는 F가 고칠 수 없어 Guard ③이 두 번 막았다."""
    notes = ['공시에는 재무제표가 주주총회 승인 전이라고 기재되어 있습니다[S2]. 검증은 완료되지 않았습니다.',
             '차입금 만기는 일부만 확인했습니다 [S1, S3].',
             '미해결 질문: 당기순이익 변동의 주요 요인은 무엇인가? 추가 검토: 계획 승인, 진행',
             '미해결 질문: 소송사건의 건수와 소송가액은 얼마인가?',
             '미해결 질문: 투자활동 변동 배경은 공시에서 어떻게 설명되어 있는가?']
    assert reader_limitations(notes) == [
        '공시에는 재무제표가 주주총회 승인 전이라고 기재되어 있습니다. 검증은 완료되지 않았습니다.',
        '차입금 만기는 일부만 확인했습니다.',
        '공시에서 확인하지 못함: 당기순이익 변동의 주요 요인',
        '공시에서 확인하지 못함: 소송사건의 건수와 소송가액',
        '공시에서 확인하지 못함: 투자활동 변동 배경']


def test_report_review_notes_keep_blocking_non_number_issues_for_target():
    from sai_research_office.models import Issue
    from sai_research_office.number_provenance import report_review_notes
    issues = [Issue(code='citation_mismatch', severity='blocking', target_key='t', subtopic_ids=['profitability'],
                    subject='인용', location='수익성 / 확인하지 못한 내용', detail='S2가 아니라 S48'),
              Issue(code='number_not_in_source', severity='blocking', target_key='t', subject='178백만원', location='문장', detail='x'),
              Issue(code='ratio_basis_omitted', severity='warning', target_key='t', detail='경고'),
              Issue(code='citation_mismatch', severity='blocking', target_key='other', detail='다른 대상')]
    assert report_review_notes(issues, 't') == [{'subtopic_ids': ['profitability'], 'subject': '인용',
                                                'location': '수익성 / 확인하지 못한 내용', 'detail': 'S2가 아니라 S48'}]


def test_drop_flagged_sentences_matches_value_not_text():
    text = "차이는 1억 7,800만원입니다. 매출은 17조 992억원입니다.\n178백만원 차이가 납니다."
    cleaned, removed = drop_flagged_sentences(text, [{'number': '178백만원', 'sentence': '…'}])
    assert cleaned == "매출은 17조 992억원입니다." and len(removed) == 2


def test_drop_flagged_sentences_keeps_text_without_corrections():
    assert drop_flagged_sentences("매출은 1조원입니다.", []) == ("매출은 1조원입니다.", [])


# ---------- 근거 원문의 표 단위 표기 ----------

from sai_research_office.number_provenance import header_scale, source_pool


def _found(source: str, claim: str) -> bool:
    return source_pool([source]).contains(read_numbers(claim)[0])


def test_header_scale_reads_first_won_unit():
    assert header_scale('십억원') == header_scale('십억 원') == 10**9
    assert header_scale('백만원, 외화단위: 천USD') == 10**6
    assert header_scale('KAU, 천원') == 10**3 and header_scale('조 원') == 10**12
    assert all(header_scale(h) is None for h in ('%', '주', '천USD, 천EUR', 'tCO2-eQ', '천 명'))


def test_billion_won_table_matches_converted_amount():
    """1b1e15df: '(단위: 십억원) … 계 2,985'를 읽지 못해 Guard ②가 두 번 막았다."""
    source = '사채 및 차입금의 만기별 상환계획 (단위: 십억원) 만기 단기차입금 장기차입금 사채 계 계 132 874 1,979 2,985'
    assert _found(source, '2,985십억원') and _found(source, '2조 9,850억원')
    assert _found('영업실적 분석 (단위: 십억원) 서치플랫폼 4,168.9 3,946.2', '4조 1,689억원')


def test_unit_header_limits_scales_and_blocks_coincidental_match():
    source = '(단위: 천원) 차입금 및 사채 | 2,985,695,375'
    assert _found(source, '2조 9,857억원')
    assert not _found(source, '2,985억원')  # 표기가 없을 때처럼 원·백만원으로 펼치지 않는다


def test_unit_header_changes_within_one_source():
    source = '(단위: 십억원) 영업수익 12,035.0 / (단위: 천원) 법인세비용 728,507,240'
    assert _found(source, '12조 350억원') and _found(source, '7,285억원')
    assert not _found(source, '12,035원')


def test_non_won_header_is_not_expanded_as_amount():
    source = '(단위: 주) 발행주식수 158,309,000 / 비율 34.6'
    assert not _found(source, '158,309,000원') and _found(source, '34.6%')


def test_numbers_without_header_still_expand_to_all_scales():
    assert _found('서치플랫폼 4,168.9', '4조 1,689억원') and _found('매출 17,099,213', '17조 992억원')


# ---------- 연도 바로 뒤 금액 ----------

def test_year_does_not_swallow_following_trillion_amount():
    """d07b8672: '2024년 2조 5,899억 원'의 '2'를 날짜로 지워 '5,899억 원'으로 읽고 막았다."""
    assert [m.raw for m in read_numbers('2024년 2조 5,899억 원보다 증가')] == ['2조 5,899억 원']
    assert [m.raw for m in read_numbers('2024년 3조 872억 원에서 2025년 3조 6,424억 원으로')] == ['3조 872억 원', '3조 6,424억 원']
    assert [m.raw for m in read_numbers('2025년 12조 350억원')] == ['12조 350억원']


def test_full_dates_are_still_removed():
    assert [m.raw for m in read_numbers('2025년 3월 31일 1,000억원')] == ['1,000억원']
    assert [m.raw for m in read_numbers('2027. 9.13 만기 300억원')] == ['300억원']
    assert [m.raw for m in read_numbers('2025.11.28 기준 5%')] == ['5%']
    assert [m.raw for m in read_numbers('2025년 3월 차입 200억원')] == ['200억원']


# ---------- 조 뒤에 십억·백만이 오는 공시 표기 ----------

def test_trillion_with_billion_or_million_suffix_is_one_amount():
    """6801deb0: KB금융 '4조 872십억원'을 '4조'와 '872십억원'으로 나눠 읽어 '4조 8,720억원'을 막았다."""
    read = lambda t: [(m.raw, int(m.value)) for m in read_numbers(t)]
    assert read('비이자이익 4조 872십억원') == [('4조 872십억원', 4_872_000_000_000)]
    assert read('총영업이익 17조 945십억원') == [('17조 945십억원', 17_945_000_000_000)]
    assert read('이자이익 13조 73십억원') == [('13조 73십억원', 13_073_000_000_000)]
    assert read('5조 78십억원') == [('5조 78십억원', 5_078_000_000_000)]
    assert read('1조 234,567백만원') == [('1조 234,567백만원', 1_234_567_000_000)]
    assert read('4조 8,720억원 / 1조 732억원 / 671십억원') == [
        ('4조 8,720억원', 4_872_000_000_000), ('1조 732억원', 1_073_200_000_000), ('671십억원', 671_000_000_000)]


def test_converted_amount_matches_mixed_notation_source():
    source = '비이자이익은 전년 대비 671십억원 증가한 4조 872십억원을 달성하였습니다.'
    assert source_pool([source]).contains(read_numbers('4조 8,720억원')[0])
    assert not source_pool([source]).contains(read_numbers('4조 9,720억원')[0])
