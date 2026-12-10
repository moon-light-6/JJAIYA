"""별칭 YAML을 조사 지표·표 종류·표시 이름의 단일 기준으로 사용한다."""

import yaml

from fin_research.verify.accounts import ALIASES_PATH, load_aliases


def load_catalog(path=ALIASES_PATH):
    """모든 별칭을 조사 지표로 연결하고 잘못된 재무제표 범위는 거부한다."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["items"]
    catalog = {}
    for key, alias in load_aliases(path).items():
        metric = "operating_profit" if key == "operating_income" else key
        statements = tuple(raw[key].get("statements", ()))
        if not statements or not set(statements) <= {"IS", "CIS", "BS", "CF"}:
            raise ValueError(f"{key}: 조회할 statements를 YAML에 지정하세요.")
        catalog[metric] = {"label": alias.label, "ids": alias.account_ids,
                           "names": alias.names, "statements": statements}
    return catalog


CATALOG = load_catalog()


def canonical_metric(key):
    """팀원 템플릿의 별칭 키를 다중 도구의 지표 키로 통일한다."""
    return "operating_profit" if key == "operating_income" else key


def canonical_ratio(key):
    """기존 비율 키를 동일한 계산 도구의 이름으로 변환한다."""
    return {"operating_profit_margin": "operating_margin", "return_on_equity": "roe"}.get(key, key)


def capabilities():
    """Brief와 Planner가 같은 조회·계산 지원 목록을 확인하도록 안내문을 만든다."""
    return {"metrics": {key: item["label"] for key, item in CATALOG.items()},
            'account_lookup':'account_items에 실제 DB 계정명 또는 표준 ID를 지정하면 정확히 조회한다. 유사 계정 추정·합산은 하지 않는다.',
            'period_changes':'changes에 metric(기본 지표 또는 account:계정명), operation(difference/growth_rate)을 지정한다. 동일 공시의 당기·전기만 비교한다.',
            "ratios": {"debt_ratio": "부채비율", "current_ratio": "유동비율",
                       "roe": "평균 전체자본 ROE", "operating_margin": "영업이익률"},
            "limits": "단일 기업·단일 사업연도·선택한 연결/별도·동일 공시의 원화 연간 실적. 업계 비교·부문별 비율·임의 계산 미지원."}
