"""verify_claim 노드: 판정 순서 ①~⑦과 노드 동작(캐시 공유·DB 장애)을 검증합니다.

DB 대신 가짜 fetch를 넣은 AccountStore를 config로 넘긴다. 값은 NAVER 2025 연결 실제 값을 줄여 옮겼다.
"""

import asyncio
import os
import sys
import unittest
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("OPENAI_API_KEY", "sk-test-dummy")

from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import (
    format_won,
    judge,
    resolve_period,
    signed_value,
    verify_claim_node,
)
from fin_research.verify.state import Claim

CORP, YEAR, RCEPT = "00266961", 2025, "20260313001021"


def row(sj_div, account_id, account_nm, current, prior=None, ord_=1):
    return {"rcept_no": RCEPT, "fs_div": "CFS", "sj_div": sj_div, "account_id": account_id,
            "account_nm": account_nm, "account_detail": "-", "thstrm_amount": current,
            "frmtrm_amount": prior, "ord": ord_}


ROWS = [
    row("CIS", "ifrs-full_Revenue", "영업수익", 12_035_007_218_975.0, 10_737_700_000_000.0, 1),
    row("CIS", "dart_OperatingIncomeLoss", "영업이익", 2_208_138_388_720.0, 1_979_263_438_827.0, 5),
    row("CIS", "ifrs-full_ProfitLoss", "당기순이익", 1_818_746_310_015.0, None, 12),
    row("BS", "ifrs-full_Assets", "자산총계", 41_084_496_327_318.0, None, 20),
    row("BS", "ifrs-full_Liabilities", "부채총계", 12_131_482_961_723.0, None, 30),
    row("BS", "ifrs-full_Equity", "자본총계", 28_953_013_365_595.0, None, 40),
    row("CF", "-표준계정코드 미사용-", "이자의 지급", -123_400_000_000.0, None, 9),
]


def claim(item, value, unit="조원", year=2025, **kw):
    return Claim(id=kw.pop("id", "C1"), text=f"{item} {value}{unit or ''}", item=item, value=value,
                 unit=unit, year=year, page=kw.pop("page", 2), **kw)


class FakeFetch:
    def __init__(self, rows=ROWS, error=None):
        self.rows, self.error, self.calls = rows, error, []

    def __call__(self, corp_code, fiscal_year, fs_div):
        self.calls.append((corp_code, fiscal_year, fs_div))
        if self.error:
            raise self.error
        return self.rows if fs_div == "CFS" else []


class TestCashOutflowSign(unittest.TestCase):
    """현금흐름표의 지출은 원문이 (100), DB가 100으로 적는다."""

    def label(self, account_id, account_nm, db_amount, value, prior=None, item=None):
        store = AccountStore(fetch=FakeFetch([row("CF", account_id, account_nm, db_amount, prior)]))
        target = claim(item or account_nm, value, unit="억원", statement_type="CF")
        return judge(target, store, CORP, YEAR).label

    def test_parenthesized_outflow_matches_positive_db_value(self):
        ppe = "ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"
        self.assertEqual(self.label(ppe, "유형자산의 취득", 292_700_000_000.0, -2927), "match")
        self.assertEqual(self.label(ppe, "유형자산의 취득", 292_700_000_000.0, 2927), "match")
        self.assertEqual(self.label(ppe, "유형자산의 취득", -292_700_000_000.0, 2927), "match")
        self.assertEqual(self.label(ppe, "유형자산의 취득", 292_700_000_000.0, -1000), "mismatch")
        self.assertEqual(self.label("-표준계정코드 미사용-", "리스부채의 상환", 500_000_000.0, -5), "match")

    def test_inflow_and_net_accounts_keep_their_sign(self):
        disposal = "ifrs-full_ProceedsFromSalesOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"
        self.assertEqual(self.label(disposal, "유형자산의 처분", 5_000_000_000.0, -50), "mismatch")
        borrowing = "ifrs-full_ProceedsFromBorrowingsClassifiedAsFinancingActivities"
        self.assertEqual(self.label(borrowing, "차입금의 차입", 500_000_000.0, -5), "mismatch")
        tax = "ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities"
        self.assertEqual(self.label(tax, "법인세납부", 500_000_000.0, -5), "match")
        self.assertEqual(self.label(tax, "법인세납부", -500_000_000.0, 5), "mismatch")

    def test_change_amount_keeps_its_direction(self):
        ppe = "ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"
        for value, expected in ((100, "match"), (-100, "mismatch")):
            self.assertEqual(self.label(ppe, "유형자산의 취득", 30_000_000_000.0, value,
                                        prior=20_000_000_000.0, item="유형자산의 취득 증감액"), expected)


class TestHelpers(unittest.TestCase):
    def test_format_won(self):
        self.assertEqual(format_won(2_208_138_388_720), "2.21조원")
        self.assertEqual(format_won(58_400_000_000), "584억원")
        self.assertEqual(format_won(50_000_000), "5,000만원")  # '41조 845억'의 허용 오차 ±0.5억
        self.assertEqual(format_won(-1234), "-1,234원")

    def test_resolve_period(self):
        self.assertEqual(resolve_period(claim("영업이익", 2.2, year=2025), YEAR), ("current", []))
        self.assertEqual(resolve_period(claim("영업이익", 2.2, year=2024, period="current"), YEAR)[0], "prior")
        self.assertIsNone(resolve_period(claim("영업이익", 2.2, year=2023), YEAR)[0])
        self.assertEqual(resolve_period(claim("영업이익", 2.2, year=None), YEAR), ("current", ["2025년으로 가정"]))
        self.assertEqual(resolve_period(claim("영업이익", 2.2, year=None, period="prior"), YEAR)[0], "prior")

    def test_signed_value(self):
        self.assertEqual(signed_value(claim("영업손실", 1234, "억원")), -1234)
        self.assertEqual(signed_value(claim("영업이익(손실)", 1234, "억원")), 1234)
        self.assertEqual(signed_value(claim("영업손실", -1234, "억원")), -1234)


class TestJudge(unittest.TestCase):
    """판정 순서 ①~⑦을 표처럼 하나씩."""

    def setUp(self):
        self.fetch = FakeFetch()
        self.store = AccountStore(fetch=self.fetch)

    def judge(self, c, rcept_no=RCEPT):
        return judge(c, self.store, CORP, YEAR, rcept_no)

    def test_match_rounded_amount(self):
        v = self.judge(claim("영업이익", 2.2, scope="consolidated"))
        self.assertEqual(v.label, "match")
        self.assertEqual(v.db_value_won, 2_208_138_388_720)
        self.assertEqual((v.account_id, v.rcept_no), ("dart_OperatingIncomeLoss", RCEPT))
        self.assertIn("DB 2.21조원과 일치", v.explanation)
        self.assertEqual([e.kind for e in v.evidence], ["pdf", "db"])

    def test_mismatch_with_diff(self):
        v = self.judge(claim("당기순이익", 2.1))
        self.assertEqual(v.label, "mismatch")
        self.assertAlmostEqual(v.diff_ratio, 0.1546, places=3)
        self.assertIn("+15.5%", v.explanation)
        self.assertIn("연결 기준으로 가정", v.explanation)

    def test_prior_year_uses_prior_amount(self):
        v = self.judge(claim("영업이익", 1.98, year=2024))
        self.assertEqual((v.label, v.db_value_won), ("match", 1_979_263_438_827))

    def test_missing_year_assumes_report_year(self):
        v = self.judge(claim("영업이익", 2.2, year=None))
        self.assertEqual(v.label, "match")
        self.assertIn("2025년으로 가정", v.explanation)

    def test_mixed_amount_in_eok(self):
        # claim_extract가 '41조 845억'을 410845억원으로 넘긴다 → ±0.5억 → 실제 41조 844.96억과 일치
        self.assertEqual(self.judge(claim("자산총계", 410845, "억원")).label, "match")

    def test_loss_claim_matches_negative_db(self):
        rows = ROWS + [row("IS", "dart_OperatingIncomeLoss", "영업이익(손실)", -123_400_000_000.0, None, 1)]
        store = AccountStore(fetch=FakeFetch(rows))
        self.assertEqual(judge(claim("영업손실", 1234, "억원"), store, CORP, YEAR).label, "match")

    def test_ratio_computed_from_db(self):
        v = self.judge(claim("부채비율", 41.9, "%"))  # 12.13 / 28.95 = 41.90%
        self.assertEqual(v.label, "match")
        self.assertEqual(v.account_nm, "부채총계/자본총계")
        self.assertIn("±0.05%p", v.explanation)
        wrong = self.judge(claim("부채 비율", 45, None))  # 단위가 없어도 비율로 본다
        self.assertEqual(wrong.label, "mismatch")
        self.assertIn("+3.1%p", wrong.explanation)

    def test_no_number(self):  # ①
        self.assertEqual(self.judge(claim("영업이익", None)).label, "unverifiable")

    def test_unsupported_item_does_not_query(self):  # ②
        v = self.judge(claim("직원 수", 4000, "명"))
        self.assertEqual(v.label, "unverifiable")
        self.assertEqual(self.fetch.calls, [])

    def test_out_of_range_year(self):  # ③
        v = self.judge(claim("영업이익", 1.3, year=2023))
        self.assertEqual(v.label, "unverifiable")
        self.assertIn("2023년 자료", v.explanation)

    def test_separate_without_data_is_not_found(self):  # ④
        v = self.judge(claim("영업이익", 1.5, scope="separate"))
        self.assertEqual(v.label, "not_found")
        self.assertIn("별도 기준", v.explanation)

    def test_item_missing_for_company_is_unverifiable(self):  # ⑤ (금융지주의 매출액)
        store = AccountStore(fetch=FakeFetch([r for r in ROWS if r["account_id"] != "ifrs-full_Revenue"]))
        v = judge(claim("매출액", 12, "조원"), store, CORP, YEAR)
        self.assertEqual(v.label, "unverifiable")
        self.assertIn("'매출액' 항목이 없습니다", v.explanation)

    def test_unknown_unit(self):  # ⑥
        v = self.judge(claim("영업이익", 2.2, "달러"))
        self.assertEqual(v.label, "unverifiable")
        self.assertEqual(v.db_value_won, 2_208_138_388_720)

    def test_rcept_mismatch_is_noted(self):
        v = self.judge(claim("영업이익", 2.2), rcept_no="20260101000001")
        self.assertIn("설정 공시(20260101000001)와 다릅니다", v.explanation)


class TestNode(unittest.TestCase):
    def run_node(self, c, fetch, **state):
        config = {"configurable": {"account_store": AccountStore(fetch=fetch)}}
        payload = {"claim": c, "corp_code": CORP, "fiscal_year": YEAR, "rcept_no": RCEPT, **state}
        return asyncio.run(verify_claim_node(payload, config))

    def test_returns_one_verdict(self):
        out = self.run_node(claim("영업이익", 2.2), FakeFetch())
        self.assertEqual([v.label for v in out["verdicts"]], ["match"])
        self.assertNotIn("errors", out)

    def test_db_failure_becomes_not_found(self):
        out = self.run_node(claim("영업이익", 2.2), FakeFetch(error=psycopg2.OperationalError("timeout")))
        self.assertEqual(out["verdicts"][0].label, "not_found")
        self.assertIn("OperationalError", out["errors"][0])

    def test_code_bug_is_not_hidden(self):
        with self.assertRaises(KeyError):
            self.run_node(claim("영업이익", 2.2), FakeFetch(error=KeyError("버그")))

    def test_missing_company(self):
        out = self.run_node(claim("영업이익", 2.2), FakeFetch(), corp_code=None)
        self.assertEqual(out["verdicts"][0].label, "not_found")

    def test_parallel_claims_share_one_fetch(self):
        fetch = FakeFetch()
        store = AccountStore(fetch=fetch)
        config = {"configurable": {"account_store": store}}
        claims = [claim("영업이익", 2.2, id="C1"), claim("자산총계", 41.1, id="C2"), claim("부채비율", 41.9, "%", id="C3")]

        async def run_all():
            return await asyncio.gather(*(verify_claim_node(
                {"claim": c, "corp_code": CORP, "fiscal_year": YEAR, "rcept_no": RCEPT}, config) for c in claims))
        results = asyncio.run(run_all())
        self.assertEqual([r["verdicts"][0].label for r in results], ["match", "match", "match"])
        self.assertEqual(fetch.calls, [(CORP, YEAR, "CFS")])


if __name__ == "__main__":
    unittest.main()


class TestROE(unittest.TestCase):
    """ROE 검증이 계산기의 평균 전체자본 기준과 일치하고 기초 값 누락을 숨기지 않는지 검사한다."""
    def store(self, opening=900, closing=1100, income=-100, scope='CFS'):
        rows=[row('CIS','ifrs-full_ProfitLoss','당기순이익',income,income),
              row('BS','ifrs-full_Equity','자본총계',closing,opening)]
        for r in rows: r['fs_div']=scope
        return AccountStore(fetch=lambda corp,year,fs: rows if fs==scope else [])

    def test_average_equity_and_loss(self):
        for item in ('ROE','자기자본이익률','자기자본수익률'):
            verdict=judge(claim(item,-10,'%',scope='consolidated'),self.store(),CORP,YEAR,RCEPT)
            self.assertEqual(verdict.label,'match')
            self.assertEqual(verdict.db_value_won,-10)
            self.assertIn('기초 자본총계',verdict.explanation)
        wrong=judge(claim('ROE',-9.09,'%',scope='consolidated'),self.store(),CORP,YEAR,RCEPT)
        self.assertEqual(wrong.label,'mismatch')

    def test_separate_uses_separate_inputs(self):
        verdict=judge(claim('ROE',-10,'%',scope='separate'),self.store(scope='OFS'),CORP,YEAR,RCEPT)
        self.assertEqual(verdict.label,'match')

    def test_missing_opening_equity_is_not_replaced_with_closing(self):
        verdict=judge(claim('ROE',-10,'%'),self.store(opening=None),CORP,YEAR,RCEPT)
        self.assertEqual(verdict.label,'unverifiable')
        self.assertIn('기초 자본총계',verdict.explanation)

    def test_nonpositive_average_equity_and_prior_year_are_explicit(self):
        verdict=judge(claim('ROE',-10,'%'),self.store(opening=-1100),CORP,YEAR,RCEPT)
        self.assertEqual(verdict.label,'unverifiable')
        self.assertIn('0 이하',verdict.explanation)
        prior=judge(claim('ROE',-10,'%',year=2024),self.store(),CORP,YEAR,RCEPT)
        self.assertEqual(prior.label,'unverifiable')
        self.assertIn('전전기말',prior.explanation)


def test_revenue_change_is_compared_with_difference_not_prior_level():
    rows=[row('CIS','ifrs-full_Revenue','매출액',1000000000000,1200000000000)]
    verdict=judge(claim('매출액',-2000,'억원',value_kind='change'),AccountStore(fetch=FakeFetch(rows)),CORP,YEAR,RCEPT)
    assert verdict.label=='match'
    assert verdict.db_value_won==-200000000000


def _borrowing_store():
    rows = [*ROWS, row("BS", "ifrs-full_LongtermBorrowings", "장기차입금", 300_000_000_000.0, 203_125_000_000.0, 50)]
    return AccountStore(fetch=FakeFetch(rows))


def test_mismatch_becomes_unclear_when_same_sentence_has_db_value():
    """SK텔레콤 실행: '차감잔액 503,125'를 '장기차입금'으로 뽑았지만 같은 문장에 DB 값 300,000이 있다."""
    text = ("총 장기차입금 차감잔액은 약 503,125백만원이며, 유동성 대체 차입금 203,125백만원을 "
            "제외한 순장기차입금은 300,000백만원입니다.")
    c = Claim(id="C1", text=text, item="장기차입금", value=503125, unit="백만원", year=2025,
              scope="consolidated", period="current", page=3)
    v = judge(c, _borrowing_store(), CORP, YEAR, RCEPT)
    assert (v.label, v.reason_code) == ("unverifiable", "unclear_basis")
    assert "DB 값(3,000억원)과 같은 다른 금액" in v.explanation


def test_mismatch_stays_when_sentence_has_no_db_value():
    c = Claim(id="C1", text="장기차입금은 503,125백만원입니다.", item="장기차입금", value=503125, unit="백만원",
              year=2025, scope="consolidated", period="current", page=3)
    assert judge(c, _borrowing_store(), CORP, YEAR, RCEPT).label == "mismatch"


def test_ratio_mismatch_is_not_relaxed_by_other_numbers():
    # 부채비율 DB 값은 약 41.9%. 같은 문장의 41.9%가 있어도 비율은 이 예외를 쓰지 않는다
    c = Claim(id="C1", text="부채비율은 60.0%로 전년 41.9%보다 높다.", item="부채비율", value=60.0, unit="%",
              year=2025, scope="consolidated", period="current", page=3)
    assert judge(c, AccountStore(fetch=FakeFetch()), CORP, YEAR, RCEPT).label == "mismatch"


OP_TEXT = "SK텔레콤의 2025년 연결 영업이익은 2.2조원으로, 전년 2.0조원보다 증가했습니다."


def test_swapped_period_without_year_is_unclear_not_mismatch():
    """gpt-6-luna 실행: 당기 값을 연도 없이 period=prior로 뽑아 전기 DB와 비교했다."""
    c = Claim(id="C1", text=OP_TEXT, item="영업이익", value=2.2, unit="조원", year=None,
              scope="consolidated", period="prior", page=2)
    v = judge(c, AccountStore(fetch=FakeFetch()), CORP, YEAR, RCEPT)
    assert (v.label, v.reason_code) == ("unverifiable", "unclear_basis")
    assert "당기 DB 값" in v.explanation and "기간 표시" in v.explanation


# 아래 두 경우는 문장에 다른 DB 값이 없어야 한다. 있으면 '같은 문장의 다른 금액' 예외가 먼저 경고로 낮춘다.
ONE_NUMBER_TEXT = "SK텔레콤의 연결 영업이익은 {v}조원입니다."


def test_explicit_year_mismatch_still_blocks():
    c = Claim(id="C1", text=ONE_NUMBER_TEXT.format(v=2.2), item="영업이익", value=2.2, unit="조원", year=2024,
              scope="consolidated", period="prior", page=2)
    assert judge(c, AccountStore(fetch=FakeFetch()), CORP, YEAR, RCEPT).label == "mismatch"


def test_swapped_period_that_matches_neither_still_blocks():
    c = Claim(id="C1", text=ONE_NUMBER_TEXT.format(v=3.0), item="영업이익", value=3.0, unit="조원", year=None,
              scope="consolidated", period="prior", page=2)
    assert judge(c, AccountStore(fetch=FakeFetch()), CORP, YEAR, RCEPT).label == "mismatch"


def _decrease_store():
    # 매출 1,000억 → 953억: -4.7%
    return AccountStore(fetch=FakeFetch([row('CIS', 'ifrs-full_Revenue', '매출액', 95_300_000_000, 100_000_000_000)]))


def _growth_claim(text, value):
    return Claim(id="C1", text=text, item="매출액", value=value, unit="%", year=2025, scope="consolidated",
                 period="current", value_kind="change", operation="growth_rate", base_item="매출액", page=2)


def test_positive_rate_followed_by_decrease_word_is_negated():
    """gpt-6-luna 실행: '전년 대비 4.7% 감소'를 +4.7로 뽑았다."""
    text = "2025년 연결 매출은 953억원으로 전년 대비 4.7% 감소했고, 영업이익은 41.1% 감소했습니다."
    assert judge(_growth_claim(text, 4.7), _decrease_store(), CORP, YEAR, RCEPT).label == "match"


def test_positive_rate_with_increase_word_still_mismatches():
    text = "2025년 연결 매출은 전년 대비 4.7% 증가했습니다."
    assert judge(_growth_claim(text, 4.7), _decrease_store(), CORP, YEAR, RCEPT).label == "mismatch"


def test_decrease_word_elsewhere_in_sentence_does_not_flip_sign():
    # '감소'가 다른 숫자 뒤에만 있으면 4.7은 뒤집지 않는다
    text = "2025년 연결 매출은 전년 대비 4.7% 늘었고, 영업이익은 41.1% 감소했습니다."
    assert judge(_growth_claim(text, 4.7), _decrease_store(), CORP, YEAR, RCEPT).label == "mismatch"


def test_gpt6_output_limit_leaves_room_for_reasoning():
    from fin_research.llm.router import load_model_config
    assert load_model_config()["models"]["gpt6"]["max_tokens"] >= 16000


def test_gpt6_keeps_its_output_limit_when_a_role_asks_for_less(monkeypatch):
    from fin_research.llm.client import get_chat_model
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")
    assert get_chat_model("gpt6", max_tokens=8192).max_tokens == 16000
    assert get_chat_model("large", max_tokens=8192).max_tokens == 8192
