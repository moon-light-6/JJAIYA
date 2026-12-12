"""구조화 숫자의 중복 추출을 없애고 원문 검토는 E의 주제별 업무로 나눈다."""
from .feedback import human_feedback, automatic_feedback
import hashlib
import json
import re

POLICY_VERSION = 'token-efficient-review-v4-local-sections'


def fingerprint(value):
    """원문·기준·정책이 달라지면 다른 검증 업무로 취급한다."""
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def scoped_numeric_review(run, target_key, topic, numeric):
    """같은 주장의 판정·기준만 주제에 연결한다. 추출 횟수·캐시 적중 수는 검토 내용이 아니다."""
    from .backends import verdict_topics
    findings = run.findings.get(target_key,[])
    def belongs(issue):
        if issue.get('target_key') and issue['target_key']!=target_key:return False
        topics = issue.get('subtopic_ids',[])
        if not topics:
            raw = {'id':'scope','item':issue.get('subject',''),'text':issue.get('location','')}
            topics = verdict_topics({'claims':[raw]}, {'claim_id':'scope'},findings)
        return not topics or topic in topics  # 범위를 확정하지 못한 문제는 모든 관련 검토에 남긴다.
    workflow_codes = {'research_incomplete','additional_research_deferred'}
    issues = [i for i in numeric.get('issues',[]) if i.get('code') not in workflow_codes and belongs(i)]
    info = numeric.get('details',{}).get(target_key,{})
    by_id = {c['id']:c for c in info.get('claims',[])}
    outcomes, passages = [], {}
    for verdict in info.get('verdicts',[]):
        topics = verdict_topics(info,verdict,findings)
        if topics and topic not in topics:continue
        claim = by_id.get(verdict.get('claim_id'),{})
        # C1 같은 순번과 전체 요약 개수 대신 주장의 내용과 실제 판정을 보존한다.
        passage_id = 'P'+fingerprint(claim.get('text',''))[:16]
        passages[passage_id] = claim.get('text','')
        outcomes.append({'claim':{k:v for k,v in claim.items() if k not in ('id','page','text')},
            'passage_id':passage_id,
            'verdict':{k:verdict.get(k) for k in ('label','reason_code','claim_value_won','db_value_won',
                'account_id','account_nm','rcept_no','explanation')},
            'basis':[{k:v for k,v in e.items() if k!='id'} for e in verdict.get('evidence',[])]})
    return {'issues':sorted(issues,key=fingerprint),'outcomes':sorted(outcomes,key=fingerprint),'passages':passages}


def semantic_material(packet):
    """상태 변화는 코드가 새로 검사하고, E의 캐시는 실제 내용·의미·근거에만 연결한다."""
    result = dict(packet)
    result['finding'] = {k:v for k,v in packet['finding'].items() if k!='status'}
    result['questions'] = [{k:v for k,v in q.items() if k!='status'} for q in packet['questions']]
    return result


def collection_narrative(run, target):
    """C가 생성한 구조화 수치 줄을 제외하고 D의 설명과 기존 비구조화 결과를 보존한다."""
    lines = [f"# {target.company} {target.fiscal_year}년 {target.scope}"]
    for finding in run.findings.get(target.key, []):
        questions = finding.get('question_results', [])
        texts = []
        for q in questions:
            if q.get('explanation'):
                texts.append(q['explanation'])
            elif not q.get('numbers') or (q.get('task_kind') != 'numeric' and
                    q.get('component_status',{}).get('explanation') != 'not_requested'):
                # 구조가 알려지지 않은 과거 자료는 임의로 숫자 전용 결과라 간주하지 않는다.
                texts.append(q.get('summary',''))
        if not questions:
            texts.append(finding.get('summary',''))
        if any(texts):
            lines += [f"## {finding['subtopic_id']}", *dict.fromkeys(t for t in texts if t)]
    return '\n\n'.join(lines) if len(lines)>1 else ''


def review_units(run, final):
    """주제별 자료와 완전한 원문 조각을 구성한다. 잘린 표를 근거로 만들지 않는다."""
    from .context_material import narrative_only
    for target in run.request.targets:
        findings = run.findings.get(target.key, [])
        plan = run.plans.get(target.key, {})
        for finding in findings:
            topic = finding['subtopic_id']
            questions = finding.get('question_results', [])
            # 항목별 질문·상태·설명만 전달하고 C 숫자와 검색 이력을 여러 번 복사하지 않는다.
            packet = {'target':target.model_dump(mode='json'),'target_key':target.key,'topic':topic,
                'questions':[{'question':q.get('question'),'status':q.get('status'),
                    'explanation':q.get('explanation',''), 'limitations':q.get('limitations',[])} for q in questions],
                'finding':{'status':finding.get('status'),'summary':finding.get('summary',''),
                           'limitations':finding.get('limitations',[])},
                'plan':[{k:s.get(k) for k in ('id','title','questions','metrics')} for s in plan.get('subtopics',[]) if s['id']==topic],
                'facts':[{k:f.get(k) for k in ('id','metric','label','value','unit','context','source_ids','verification')}
                         for f in run.fact_ledger.get(target.key,[]) if f.get('subtopic_id')==topic],
                'source_cards':[], 'coverage':{'omitted_source_count':0,'omitted_draft_count':0}}
            ids = set(finding.get('evidence_ids',[]))
            full_sources = [e for e in run.evidences.get(target.key,[]) if e['evidence_id'] in ids]
            # 캐시 키에는 전달하지 못한 원문까지 포함해 원문 교체를 놓치지 않는다.
            source_hash = fingerprint(full_sources)
            size = 0
            for e in full_sources:
                if e.get('source_file')=='fin.dart_financial_accounts':
                    continue  # 실제 DB 비교는 매번 Python이 다시 수행한다.
                if size+len(e.get('text',''))>6000:
                    packet['coverage']['omitted_source_count'] += 1
                    continue
                packet['source_cards'].append({k:v for k,v in {**e,'id':target.key+'.'+e['evidence_id']}.items()
                    if k in ('id','evidence_id','source_file','chunk_id','source_xpath','pdf_page','title','text',
                             'source_format','context_key','table_layout_version','table_structure_hash')})
                size += len(e.get('text',''))
            if final:
                draft = narrative_only(run.drafts.get(target.key,''))
                # 작성기는 주제 ID를 제목으로 사용한다. 다른 제목의 문서는 전체를 별도 검토한다.
                from .report_parts import topic_sections
                packet['draft'] = topic_sections(draft,plan,topic)
                packet['coverage']['draft_topic_matched'] = bool(packet['draft'])
            yield target.key+':'+topic, packet, source_hash


async def review_in_units(team, run, phase, data, backend):
    """E가 주제별 원문을 독립 검토하고 최종 보고서는 별도의 전체 정합성 검토를 수행한다."""
    final = phase=='guard_report'
    reviews, coverage = [], {'omitted_source_count':0,'omitted_draft_count':0,'source_text_truncated':False}
    for unit, packet, source_hash in review_units(run, final):
        target_key = unit.rsplit(':',1)[0]
        packet['numeric_verification'] = scoped_numeric_review(run,target_key,packet['topic'],data['numeric_verification'])
        packet['review_rule'] = data['review_rule'] + ' 업무 상태·미완료 여부는 코드가 매번 따로 검사한다. 이 검토는 원문·수치·해석의 의미만 판단한다. 코드 판정에 이의가 있으면 원문·수치 근거를 제시한다. numeric_verification의 passage_id는 passages에 보존한 전체 주장 문장을 참조한다.'
        packet['human_feedback'] = human_feedback(run)
        # 자동 요청의 전체 문구는 신원 문맥에서만 제공한다. 아래 주제별 보완 항목이 실제
        # 재검토 범위를 결정하므로 무관한 업무의 자동 요청으로 캐시를 모두 무효화하지 않는다.
        packet['human_messages'] = [h for h in run.human_messages.values() if h.get('recipient')=='E']
        packet['request'] = run.request.request
        packet['required_verification_items'] = run.request.required_verification_items
        packet['required_research_topics'] = run.request.required_research_topics
        from .report_format import is_format_issue
        packet['corrections'] = [c['issue'] for c in run.correction_requests if
            c.get('revision')==run.revision and not is_format_issue(c['issue']) and
            (not c['issue'].get('target_key') or c['issue']['target_key']==target_key) and
            (not c['issue'].get('subtopic_ids') or packet['topic'] in c['issue']['subtopic_ids'])]
        workflow = {'finding_status':packet['finding'].get('status'),
                    'questions':[{'question':q.get('question'),'status':q.get('status')} for q in packet['questions']]}
        packet = semantic_material(packet)
        from fin_research.llm.client import load_model_config
        from pathlib import Path
        import os
        cfg = load_model_config()['models'][team.model_key('E')]
        from fin_research.llm.agent_scope import MODEL_OPTIONS
        model_identity = [cfg,os.getenv(cfg.get('model_env',''),''),MODEL_OPTIONS.get()]
        policy_hash = fingerprint([(Path(__file__).parent/name).read_text(encoding='utf-8')
            for name in ('agents.py','organization.py','context_material.py','numeric_review.py',
                         'models.py','verification_policy.py','verification_efficiency.py',
                         'feedback.py','review_contract.py','communication.py','report_parts.py','report_format.py','verification_notes.py')]+[
            (Path(__file__).parents[1]/'fin_research'/name).read_text(encoding='utf-8')
            for name in ('verify/numbers.py','verify/nodes/verify_claim.py','verify/note_facts.py',
                         'llm/generation_policy.py','llm/router.py','llm/output_parser.py',
                         'verify/source_basis.py','verify/measurement_basis.py','tools/financial_expression.py',
                         'tools/metric_identity.py','tools/money.py','tools/calc_tool.py','tools/ratios.py','research/report_output.py')])
        identity = fingerprint([POLICY_VERSION,phase,model_identity,policy_hash,packet,source_hash,load_model_config().get('generation')])
        cache_key = 'semantic:'+unit+':'+phase
        saved = run.verification_cache.get(cache_key,{})
        if saved.get('fingerprint')==identity:
            review = saved['review']
            backend.emit('verification_reused', agent_id='E', unit=unit, review_kind='semantic',fingerprint=identity)
        else:
            review = await team.review('E',phase,{'review_packet':packet})
            run.verification_cache[cache_key] = {'fingerprint':identity,'review':review,
                'reviewer':'E','phase':phase,'policy_version':POLICY_VERSION}
            backend.emit('checkpoint_saved',unit='independent_review',review_unit=unit)
        reviews.append({'unit':unit,'reused':saved.get('fingerprint')==identity,'fingerprint':identity,
                        'current_workflow_state':workflow, **review})
        for key in ('omitted_source_count','omitted_draft_count'):
            coverage[key] += packet['coverage'].get(key,0)
    if final or not reviews:
        # E의 독립 검토 결과를 바탕으로 전체 초안의 범위·모순·미검토 본문을 별도로 확인한다.
        # 최종 전체 검토는 캐시를 사용하지 않는다.
        from .context_material import narrative_only, compact_verification
        from .context_material import compact_issue
        # 전체 의미 검토에는 각 검토의 판정·연결 정보만 전달한다. 원문과 최종 본문은 별도 보존한다.
        summaries = [{'unit':r.get('unit'),'fingerprint':r.get('fingerprint'),'reused':r.get('reused'),
            'evidence_ids':r.get('evidence_ids',[]),
            'issues':[compact_issue(i) for i in r.get('issues',[])]} for r in reviews]
        from .verification_notes import assertion_report
        cross = {'purpose':'E 주제별 검토 사이의 모순·전체 범위·누락된 본문을 독립 검토한다.',
            'unit_reviews':summaries,'drafts':{target.key:narrative_only(assertion_report(run,target)) for target in run.request.targets if target.key in run.drafts},
            'verification_notes':run.report_verification_notes,
            'verification_notes_rule':'별도 메모는 이전 검사 의견이다. 메모 숫자를 확정된 주장으로 재추출하지 않는다. 실제 본문의 수치·원문과 독립 비교하고 기존 오류가 해결되었는지는 계속 검토한다.',
            'numeric_verification':compact_verification(data['numeric_verification']),
            'review_rule':data['review_rule'],'coverage':coverage,
            'format_repairs':[r for r in run.report_format_repairs if r.get('revision')==run.revision]}
        # 전체 본문이 큰 경우 주제별로 검토한 부분 외의 본문만 별도 분할 검토해야 한다.
        # 여기서는 전체를 보내며 원문은 주제별 검토에만 있어 중복 전송하지 않는다.
        reviews.append(await team.review('E',phase,{'review_packet':cross}))
    coverage['source_text_truncated'] = bool(coverage['omitted_source_count'] or coverage['omitted_draft_count'])
    team.context_coverage[('E',phase)] = coverage
    return {'speech':'E의 주제별 독립 검토'+(' 및 최종 전체 정합성 검토' if final else ''),
        'questions':[q for r in reviews for q in r.get('questions',[])],
        'evidence_ids':list(dict.fromkeys(e for r in reviews for e in r.get('evidence_ids',[]))),
        'issues':[i for r in reviews for i in r.get('issues',[])], 'unit_reviews':reviews}
