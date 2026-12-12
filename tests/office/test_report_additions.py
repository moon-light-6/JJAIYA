"""코드가 보고서에 덧붙이는 설비투자 표·차입금 주석과 결론 검사 (모델·DB 호출 없음)."""
import asyncio
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from fin_research.research.nodes.writer import READER_CONCLUSION_MAX_SENTENCES, write_checked
from fin_research.verify.accounts import AccountStore
from sai_research_office.backends import LiveBackend, narrative_only
from sai_research_office.report_additions import (add_borrowing_notes, add_capex_section, add_profit_changes, asks_capex,
                                                  borrowing_notes, capex_rows, capex_section)

CONTEXT = SimpleNamespace(corp_code='00872984', scope='consolidated', year=2025, rcept_no='20260318001024')


def row(name, current, prior, account_id='-표준계정코드 미사용-', sj_div='CF'):
    return {'sj_div': sj_div, 'account_id': account_id, 'account_nm': name, 'account_detail': '-',
            'thstrm_amount': current, 'frmtrm_amount': prior, 'rcept_no': CONTEXT.rcept_no}


def Store(rows):
    """실행 중에 쓰는 것과 같은 계정 저장소. 가짜 객체를 쓰면 없는 기능을 불러도 테스트가 통과한다."""
    return AccountStore(fetch=lambda *args: rows)


def test_capex_rows_are_read_from_the_cash_flow_statement():
    store = Store([
        row('유형자산의 취득', '722674163941', '650720594766',
            'ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities'),
        row('무형자산의 취득', '-41775788743', '-39883668921'),
        row('유형자산의 처분', '167223903080', '24462320765'),
        row('사용권자산의 취득', '100', '90', sj_div='BS'),
    ])
    rows = capex_rows(store, CONTEXT)
    assert [(r['label'], int(r['current'])) for r in rows] == [
        ('유형자산 취득', 722674163941), ('무형자산 취득', 41775788743)]


def test_conflicting_capex_values_are_left_out():
    store = Store([row('유형자산의 취득', '100', '90'), row('유형자산의 취득', '200', '90')])
    assert capex_rows(store, CONTEXT) == []


def test_capex_section_goes_before_the_summary_and_skips_claim_checking():
    rows = [{'label': '유형자산 취득', 'account_name': '유형자산의 취득', 'current': 722674163941, 'prior': None}]
    report = add_capex_section('# 보고서\n\n## 요약\n\n본문입니다.', capex_section(rows, CONTEXT))
    assert report.index('## 설비투자 지출') < report.index('## 요약')
    assert '722,674,163,941' in report
    assert '722,674,163,941' not in narrative_only(report)
    assert '본문입니다.' in narrative_only(report)


def test_the_writing_step_builds_the_capex_table_from_the_run_account_store():
    async def prepare(target):
        return SimpleNamespace(account_store=Store([row('유형자산의 취득', '100', '90')]))

    target = SimpleNamespace(key='T', company='이마트', corp_code=CONTEXT.corp_code, fiscal_year=CONTEXT.year,
                             scope=CONTEXT.scope, rcept_no=CONTEXT.rcept_no)
    run = SimpleNamespace(request=SimpleNamespace(request='설비투자 규모를 알려줘'))
    table = asyncio.run(LiveBackend._capex_table(SimpleNamespace(prepare=prepare), run, target))
    assert '| 유형자산 취득 | 100 | 90 |' in table


def test_capex_is_added_only_when_asked():
    assert asks_capex('영업활동현금흐름, 설비투자 규모를 조사해줘')
    assert asks_capex('CAPEX 추이')
    assert not asks_capex('수익성을 조사해줘')


NOTE = [{'evidence_id': 'S84', 'text': (
    '단기차입금 1,112,446 961,452 1,158,716 유동성장기부채 1,998,943 2,204,378 1,975,256 소 계 3,111,389 3,165,830 '
    '3,133,972 비유동성차입금 장기차입금 2,739,692 2,397,347 1,895,085 사채 2,745,866 3,352,341 2,845,379 '
    '소 계 5,485,558 5,749,687 4,740,464 합 계 8,596,947')}]


def fact(label, value):
    return {'label': label, 'value': value, 'verification': 'verified', 'context': {'year': 2025}}


def test_borrowing_totals_are_explained_with_their_parts():
    notes = borrowing_notes([fact('단기차입금', '3111389126654'), fact('장기차입금', '5485558368112')], NOTE, 2025)
    assert notes == [
        "※ 표의 '단기차입금'은 단기차입금 1,112,446백만원, 유동성장기부채 1,998,943백만원을 합한 금액입니다 [S84].",
        "※ 표의 '장기차입금'은 장기차입금 2,739,692백만원, 사채 2,745,866백만원을 합한 금액입니다 [S84].",
    ]


def test_no_note_when_the_parts_do_not_add_up():
    wrong = [{'evidence_id': 'S1', 'text': '단기차입금 1,000,000 유동성장기부채 1,000,000 소 계 3,111,389'}]
    assert borrowing_notes([fact('단기차입금', '3111389126654')], wrong, 2025) == []


def test_borrowing_note_sits_under_the_balance_sheet():
    report = '## 재무제표 원문\n\n### 재무상태표\n\n| 계정 |\n|---|\n| 단기차입금 |\n\n### 손익계산서\n\n| 계정 |'
    added = add_borrowing_notes(report, ['※ 주석'])
    assert added.index('| 단기차입금 |') < added.index('※ 주석') < added.index('### 손익계산서')


class Writer:
    def __init__(self, reply):
        self.reply = reply

    async def ainvoke(self, messages):
        return AIMessage(self.reply)


def test_conclusion_with_fact_tags_after_sentences_is_kept():
    reply = ('상환 부담이 있습니다 [[FACT:F1]][[FACT:F2]]. 영업활동에서 현금이 유입되었습니다. '
             '재무활동에서는 현금이 유출되었습니다. 소송이 있습니다. 원인은 확인하지 못했습니다.')
    facts = [{'id': i, 'verification': 'verified', 'value': '3111389126654', 'unit': '원', 'source_ids': ['S1']}
             for i in ('F1', 'F2')]
    text, warning = asyncio.run(write_checked(
        Writer(reply), 'system', '결론', '입력', {'S1'}, '대체 문장', '이마트', '2025년', allow_numbers=False,
        max_sentences=READER_CONCLUSION_MAX_SENTENCES, fact_ledger=facts))
    assert warning is None
    assert text.startswith('상환 부담이 있습니다.')
    assert '3,111' not in text


def _rate(label, value, *sources):
    return {'label': label, 'value': value, 'unit': '%', 'source_ids': list(sources), 'verification': 'verified',
            'context': {'year': 2025}}


RATES = [_rate('매출액 증감률', '36.5700', 'S16'), _rate('영업이익 증감률', '-4.6900', 'S17'),
         _rate('영업이익률', '18.89', 'S14')]


def test_missing_growth_rates_are_written_at_the_top_of_the_profit_section():
    report = '## 수익성\n\n부분 확인된 결과입니다.\n\n매출액은 100원입니다.\n\n## 리스크\n\n없음\n'
    assert add_profit_changes(report, RATES, 2025) == (
        '## 수익성\n\n부분 확인된 결과입니다.\n\n전년 대비 매출액은 36.57% 증가했습니다 [S16]. '
        '전년 대비 영업이익은 4.69% 감소했습니다 [S17]. 2025년 영업이익률은 18.89%입니다 [S14].\n\n'
        '매출액은 100원입니다.\n\n## 리스크\n\n없음\n')


def test_rates_the_writer_already_gave_are_not_repeated():
    report = '## 수익성\n\n매출은 36.57% 늘고 영업이익은 4.69% 줄었으며 영업이익률은 18.89%입니다.\n'
    assert add_profit_changes(report, RATES, 2025) == report
    assert add_profit_changes('## 리스크\n\n없음\n', RATES, 2025) == '## 리스크\n\n없음\n'


def _amount_fact(label, value, *sources):
    return {'label': label, 'value': value, 'unit': '원', 'source_ids': list(sources), 'verification': 'verified',
            'context': {'year': 2025}}


def test_the_change_in_operating_margin_is_written_with_sales_and_cost_growth():
    ledger = [_amount_fact('매출액', '820', 'S1'), _amount_fact('매출액 증감액', '220', 'S2'),
              _amount_fact('영업이익', '155', 'S3'), _amount_fact('영업이익 증감액', '27', 'S4'),
              _rate('영업이익률', '18.9024', 'S5'), _rate('매출액 증감률', '36.6667', 'S6'),
              _rate('매출원가 증감률', '50.0900', 'S7'), _rate('영업이익 증감률', '21.0938', 'S8')]
    report = '## 수익성\n\n영업이익 증감률은 21.09%이고 영업이익률은 18.90%입니다.\n'
    assert add_profit_changes(report, ledger, 2025) == (
        '## 수익성\n\n영업이익률은 전년 21.33%에서 2025년 18.90%로 낮아졌습니다 [S1] [S3] [S2] [S4] [S5]. '
        '같은 기간 매출액은 36.67% 증가했고 매출원가는 50.09% 증가했습니다 [S6] [S7].\n\n'
        '영업이익 증감률은 21.09%이고 영업이익률은 18.90%입니다.\n')


def test_revenue_growth_is_worked_out_when_research_did_not_look_it_up():
    ledger = [_amount_fact('매출액', '953', 'S1'), _amount_fact('매출액 증감액', '-47', 'S1', 'S2')]
    assert add_profit_changes('## 수익성\n\n매출이 줄었습니다.\n', ledger, 2025) == (
        '## 수익성\n\n전년 대비 매출액은 4.70% 감소했습니다 [S1] [S2].\n\n매출이 줄었습니다.\n')
