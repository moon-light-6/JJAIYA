// 로컬 승인 화면은 서버의 상태를 표시하며 승인 여부를 자체적으로 추측하지 않는다.
const $ = id => document.getElementById(id);
let active = '', state = null, polling = false, canRunLive = false;

async function api(path, body) {
  // 모든 상태 변경은 서버의 승인·동시 실행 검사를 통과한다.
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  };
  const response = await fetch('/api/office' + path, options);
  const value = await response.json();
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : JSON.stringify(value.detail));
  return value;
}

function fail(error) { $('error').textContent = error.message; }

function disableActions() {
  // 실행 전과 대상 전환 중에는 이전 실행을 승인할 수 없게 한다.
  for (const id of ['approve', 'reject', 'advance']) $(id).disabled = true;
}

async function list() {
  const rows = await api('/runs');
  $('runs').replaceChildren(new Option('실행을 선택하세요', ''), ...rows.map(r =>
    new Option(r.status + ' · ' + r.request + ' · ' + r.run_id.slice(0, 8), r.run_id)));
  $('runs').value = active;
}

async function load() {
  // 조회 도중 대상이 바뀌면 늦게 도착한 이전 실행의 응답을 화면에 적용하지 않는다.
  if (!active || polling) return;
  polling = true;
  const runId = active;
  try {
    const [current, events] = await Promise.all([
      api('/runs/' + runId), api('/runs/' + runId + '/events')
    ]);
    if (active !== runId) return;
    state = current;
    $('status').textContent = current.run_id + ' · ' + current.request.mode + ' · ' +
      current.status + ' · 조사 ' + current.research_round + '회';
    $('plan').textContent = JSON.stringify(current.plans, null, 2);
    $('verification').textContent = JSON.stringify({verification: current.verification,
      usage: current.usage, error: current.error}, null, 2);
    $('report').textContent = current.report || '보고서 작성 전';
    $('events').textContent = events.map(e => e.created_at + ' ' + e.kind + ' ' + JSON.stringify(e)).join('\n');
    $('approve').disabled = !['awaiting_plan_approval', 'awaiting_final_approval'].includes(current.status);
    $('reject').disabled = $('approve').disabled;
    $('advance').disabled = !['ready', 'needs_revision', 'planning'].includes(current.status);
    $('downloads').replaceChildren();
    if (current.report) {
      const link = document.createElement('a');
      link.href = '/api/office/runs/' + runId + '/report' + (current.status === 'completed' ? '?final=true' : '');
      link.textContent = current.status === 'completed' ? '승인 완료 보고서 다운로드' : '초안 다운로드';
      $('downloads').append(link);
    }
  } catch (error) { fail(error); }
  finally { polling = false; }
}

async function decide(approve) {
  // 사람 입력은 로컬 결정 기록이다. 별도의 인증 기능은 서버 배포 전에 추가해야 한다.
  if (!state || state.run_id !== active) return;
  const runId = active;
  try {
    if (!$('actor').value.trim()) throw Error('사람 총괄 이름을 입력하세요.');
    const stage = state.status === 'awaiting_plan_approval' ? 'plan' : 'final';
    disableActions();
    await api('/runs/' + runId + '/decisions/' + stage, {
      actor: $('actor').value, approve, comment: $('comment').value,
      acknowledge_partial: $('partial').checked
    });
    $('comment').value = '';
    $('partial').checked = false;
    await list();
  } catch (error) { fail(error); }
  finally { await load(); }
}

$('create').onclick = async () => {
  try {
    $('error').textContent = '';
    if ($('mode').value === 'live' && !canRunLive) throw Error('이 서버는 모의 실행 전용입니다.');
    $('create').disabled = true;
    const result = await api('/runs', {request: $('request').value,
      targets: JSON.parse($('targets').value), mode: $('mode').value});
    active = result.run_id;
    state = null;
    disableActions();
    await list();
    await load();
  } catch (error) { fail(error); }
  finally { $('create').disabled = false; }
};

$('runs').onchange = () => {
  active = $('runs').value;
  state = null;
  disableActions();
  load();
};
$('refresh').onclick = () => list().catch(fail);
$('approve').onclick = () => decide(true);
$('reject').onclick = () => decide(false);
$('advance').onclick = async () => {
  try {
    if (!state || state.run_id !== active) return;
    disableActions();
    await api('/runs/' + active + '/advance', {});
    await load();
  } catch (error) { fail(error); }
};

disableActions();
api('/health').then(health => {
  canRunLive = health.allow_live;
  $('health').textContent = health.allow_live ?
    '실제 모드 사용 가능 · 실제 요청에는 API 비용이 발생합니다.' :
    '모의 모드 전용 서버 · 실제 실행은 --allow-live로 서버를 시작해야 합니다.';
}).catch(fail);
list().catch(fail);
setInterval(load, 1500);
