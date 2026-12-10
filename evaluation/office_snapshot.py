"""저장된 실행의 근거를 고정해 외부 DB·DART·임베딩 호출 없이 동일 자료로 Office를 재생한다."""
from __future__ import annotations

from hashlib import sha256
import json
import re
from types import SimpleNamespace
from pathlib import Path

from sai_research_office.backends import LiveBackend
from sai_research_office.store import RunStore
from fin_research.verify.accounts import find_alias, AccountValue
from fin_research.tools.financial_models import FinancialContext, FinancialFact, FinancialDataError


def digest(value):
    """키 정렬을 고정한 내용 해시로 입력 자료가 같은지 검사한다."""
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def export_snapshot(store, run_id, output):
    """실제 실행에 저장된 자료만 추출한다. 없는 원문·계정·표 종류를 추정해 채우지 않는다."""
    run=RunStore(store).get(run_id)
    if run.request.mode!='live': raise ValueError('실제 실행의 근거로 스냅샷을 만드세요.')
    targets={}
    for target in run.request.targets:
        facts,documents=[],[]
        for e in run.evidences.get(target.key,[]):
            if e.get('source_format')=='db' or e.get('source_file')=='fin.dart_financial_accounts':
                match=re.fullmatch(r'(\d{4})년 (.+): (-?[\d.]+)원',e.get('text',''))
                if not match: continue
                year,name,amount=match.groups(); alias=find_alias(name)
                metric=('operating_profit' if alias.key=='operating_income' else alias.key) if alias else 'account:'+name
                facts.append(FinancialFact(id=e['chunk_id'],metric=metric,value=amount,account_name=name,
                    context=FinancialContext(company=target.company,corp_code=target.corp_code,year=int(year),
                                             scope=target.scope,rcept_no=target.rcept_no)).model_dump(mode='json'))
            elif e.get('source_format') in ('xml','pdf'):
                documents.append({k:v for k,v in e.items() if k!='evidence_id'})
        targets[target.key]={'facts':facts,'documents':documents}
        if not facts or not documents: raise ValueError('각 기업의 숫자와 원문 근거가 모두 있는 실행을 선택하세요.')
    body={'version':1,'kind':'cached_evidence_replay','source_run_id':run_id,
          'request':run.request.model_dump(mode='json'),'targets':targets,
          'limitations':'저장된 근거 조각만 사용하며 전체 공시·전체 DB 또는 실제 Chroma 검색 평가가 아니다.'}
    payload={'sha256':digest(body),'payload':body}
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
    return payload


def load_snapshot(path):
    """파일 내용이 manifest의 해시와 일치하지 않으면 재개·비교를 거부한다."""
    value=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if digest(value['payload'])!=value['sha256']: raise ValueError('스냅샷 해시가 다릅니다.')
    if value['payload'].get('version')!=1: raise ValueError('지원하지 않는 스냅샷 버전입니다.')
    return value


class FrozenAccounts:
    """수집된 동일 공시 숫자만 계산·검증 양쪽에 제공한다. 자료가 없으면 누락으로 반환한다."""
    def __init__(self, facts, target):
        self.facts=[FinancialFact.model_validate(f) for f in facts]
        self.target=target

    def lookup(self, context, metrics=None, *, include_prior_equity=False,include_prior_metrics=()):
        """Researcher가 요구하는 수치 목록을 동일 기준의 저장 사실에서 선택한다."""
        selected=[]
        for metric in metrics:
            years=[context.year-1,context.year] if (include_prior_equity and metric=='total_equity') or metric in include_prior_metrics else [context.year]
            for year in years:
                expected=context.model_copy(update={'year':year})
                found=[f for f in self.facts if f.metric==metric and f.context==expected]
                if len({f.value for f in found})>1: raise FinancialDataError('스냅샷 계정값 충돌','ambiguous_data')
                if found: selected.append(found[0])
        return selected

    def has_company_data(self, corp, year, scope):
        scope='consolidated' if scope=='unknown' else scope
        return any(f.context.corp_code==corp and f.context.year==year and f.context.scope==scope for f in self.facts)

    def account_lookup(self, corp, year, item, scope='consolidated', period='current'):
        """기존 수치 검증기의 AccountStore 계약에 맞춰 당기·전기를 반환한다."""
        alias=find_alias(item)
        metric=('operating_profit' if alias.key=='operating_income' else alias.key) if alias else 'account:'+item
        scope='consolidated' if scope=='unknown' else scope
        context=FinancialContext(company=self.target.company,corp_code=corp,year=year,
            scope=scope,rcept_no=self.target.rcept_no)
        if period=='prior': context=context.model_copy(update={'year':year-1})
        found=self.lookup(context,[metric])
        if not found:return None
        f=found[0]
        return AccountValue(float(f.value),f.account_id or None,f.account_name,f.statement_type,
                            f.context.rcept_no,'CFS' if scope=='consolidated' else 'OFS',period)


class FrozenSearch:
    """모든 모델에 같은 고정 원문과 결정론적 BM25 검색을 제공한다. 임베딩 API는 사용하지 않는다."""
    def __init__(self, documents, fingerprint):
        self.documents=documents; self.persist_directory=Path('snapshot')
        self.collection_name='snapshot:'+fingerprint
        from rank_bm25 import BM25Okapi
        from fin_research.retrieval.bm25_retriever import simple_tokens
        self.tokenize=simple_tokens
        self.index=BM25Okapi([simple_tokens(d['text']) or ['_'] for d in documents])
        self.last_search_info={'snapshot':fingerprint,'retrieval':'fixed_bm25'}

    def session(self, target, **kwargs):
        """질문은 모델이 정하되 원문 집합·랭킹 함수·정렬 기준은 동일하게 유지한다."""
        def search(query, top_k):
            scores=self.index.get_scores(self.tokenize(query))
            order=sorted(range(len(scores)),key=lambda i:(-scores[i],i))[:top_k]
            return [{**self.documents[i],'metadata':{'snapshot':self.collection_name}} for i in order]
        return search


class SnapshotBackend(LiveBackend):
    """모델·LangGraph·계산·검증·작성은 실제 경로를 사용하고 외부 자료 준비만 고정 자료로 대체한다."""
    def __init__(self, snapshot):
        super().__init__();self.snapshot=snapshot

    async def prepare(self, target):
        """SQL과 원문은 이 스냅샷만 읽는다. 원본 시스템의 DB·DART·Chroma에는 연결하지 않는다."""
        if target.key not in self.data:
            data=self.snapshot['payload']['targets'][target.key]
            accounts=FrozenAccounts(data['facts'],target)
            self.data[target.key]=SimpleNamespace(account_tool=accounts,
                account_store=SimpleNamespace(has_company_data=accounts.has_company_data,lookup=accounts.account_lookup),
                search_tools=FrozenSearch(data['documents'],self.snapshot['sha256']),xml_version=2)
            (self.root/target.key).mkdir(parents=True,exist_ok=True)
        return self.data[target.key]
