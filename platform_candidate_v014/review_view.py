"""What a person must see before and after approving a job, made in one place for every front end.

`build` returns the job's review as ordered sections plus the calls the Engine accepts now. For a plan that can be approved it
carries a token, without which Engine.approve refuses: a front end cannot approve a plan whose review it never asked for.
Whether a person read it is the front end's duty (docs/API.md, front-end contract), not something the Engine can prove.
Text only; nothing here decides, writes or runs anything. Part of the producer revision, because it decides what is shown.
"""
import json
from . import injection_scan, diagnostics,profile,studio_b,security_review,input_rules,review_ko

TITLES={
'ko':{'recovery_warning':'','sealed':'','security_review':'','diagnostics':'최적화 검토와 실행 전 점검','limit':'최대 입력 글자 수','input_rules':'문자 규칙','diff':'변경 내용','impact':'영향','changed':'바뀌는 것','preserved':'그대로인 것','plan':'','package':'저장 패키지','signature':'','sdk':'','recovery_record':'','export_record':'','b_limits':'','scope':'','expert_plan':'계획 전체'},
'en':{'recovery_warning':'','sealed':'','security_review':'','diagnostics':'Optimization and preflight','limit':'Maximum input characters','input_rules':'Character rule','diff':'Change','impact':'Impact','changed':'Changed','preserved':'Kept as is','plan':'','package':'Saved package','signature':'','sdk':'','recovery_record':'','export_record':'','b_limits':'','scope':'','expert_plan':'Whole plan'}}
SCOPE={'en':'Static source delivery or closed JSON B fixtures. The installed-SDK check of an exported A package (Linux, hash-locked venv) runs only when you press it, and its result is shown with its job. Other user-code execution, OS isolation, clean host and Studio UI import: NOT_RUN.',
       'ko':'정적 소스 전달 또는 폐쇄형 JSON B fixture 검사. 내보낸 A 패키지의 설치 SDK 검사(Linux, 해시 고정 venv)는 버튼을 누를 때만 실행되며 결과는 해당 작업에 표시됩니다. 그 밖의 사용자 코드 실행·OS 격리·새 컴퓨터·Studio UI import: NOT_RUN.'}
B_LIMITS='B: closed JSON literal/path/string concat only; no upper/lower, added length guard, coercion, code or inherited approval. Studio UI import NOT_RUN.'
SIGNATURE_PENDING=('Runtime policy / 실행 정책: PENDING_ORG_SIGNATURE — not releasable until the organization signs runtime-policy.json outside Foundry; Foundry does not enforce it. / '
                   '서명 대기 — 조직이 Foundry 밖에서 서명하기 전에는 배포할 수 없습니다. Foundry는 이 정책을 집행하지 않습니다.\n')

def build(engine,job,language='ko',expert=False):
    """The review of one job; see docs/API.md for the keys. Every section must be shown, in this order; `warning` ones never folded."""
    lang='en' if language=='en' else 'ko';row=engine.get(job);plan=row['payload'];checks=engine.sdk_checks(job);found=[]
    def add(kind,text,warning=False):
        # One escape for every front end: a name or a diff cannot hide or reorder what is shown.
        if text.strip():found.append({'kind':kind,'title':TITLES[lang][kind],'text':input_rules.visible(text.strip('\n')),'warning':bool(warning)})
    shield=plan.get('checks',{}).get('security_review');counts=(shield or {}).get('counts',{})
    warning = recovery_notice(row)
    if getattr(engine, 'integrity', {}).get('status') == 'BROKEN':
        warning += ('\n기록 손상으로 승인과 실행을 중단했습니다. 원본을 보존하고 ledger-check 결과를 확인하세요.'
                    if lang == 'ko' else '\nLedger integrity check failed. Preserve the store and review ledger-check before proceeding.')
    add('recovery_warning',warning,True)
    add('sealed',sealed_text(plan.get('impact',{}),lang),True)
    # The security review comes before the diff, so BLOCKING and OPEN findings are read before approving.
    scan = plan.get('checks', {}).get('prompt_injection')
    note = ('\n' + injection_scan.text(scan, lang)) if scan and scan['total'] else ''
    add('security_review',security_review.text(shield,lang) + note,bool(note) or shield is None or shield['status']!='REVIEWED' or any(counts.get(d) for d in ('BLOCKING','NEEDS_APPROVAL','OPEN')))
    if 'diagnostics' in plan:
        from . import preflight
        diagnostic_text = diagnostics.text(plan['diagnostics'],lang)
        if checks_before := plan['checks'].get('readiness'):
            diagnostic_text += '\n' + preflight.summary(checks_before, lang)
        if proof := plan['checks'].get('dynamic_preview'):
            diagnostic_text += ('\n승인 전 Docker 입력 검사 · 모델 응답 미검증 · 의존성은 실행 시 결정됨'
                                if lang == 'ko' else '\nDocker preview · model answer unchecked · dependencies resolved at run time')
            diagnostic_text += '\n' + json.dumps(proof['observations'], sort_keys=True)
            diagnostic_text += '\n' + proof['outcome'] + '\nSHA-256 ' + proof['result_sha256']
        add('diagnostics', diagnostic_text)
    add('limit',str(plan['limit']))
    labels = []
    if 'agent_policy' in plan:
        labels.append(('OpenAI 도구와 실행 한도 ' if lang == 'ko' else 'OpenAI tools and limits ') + json.dumps(plan['agent_policy'], sort_keys=True))
    if 'max_turns' in plan:
        labels.append(('OpenAI Runner 실행당 최대 %d턴 · 과금 상한은 별도' if lang == 'ko'
                       else 'OpenAI Runner maximum %d turns per run · no billing cap') % plan['max_turns'])
    if 'output_guard' in plan:
        if plan['profile'] == profile.sdk_entry_profile.PROFILE:
            label = ('최종 응답은 최대 %d자의 문자열만 허용 · 모델 호출 후 검사' if lang == 'ko'
                     else 'Final response must be text up to %d characters · checked after the call')
        else:
            label = '반환 문자열 하나당 최대 %d자, 초과 시 반환 거부' if lang == 'ko' else 'Reject returned text over %d characters per field'
        labels.append(label % profile.output_rules.selected(plan))
    if 'input_rules' in plan:
        rule = input_rules.selected(plan)
        if rule != input_rules.BLANK: labels.append('보이지 않는 문자·제어 문자도 거부' if lang=='ko' else 'also refuses invisible and control characters')
        if rule in input_rules.BLANK_RULES: labels.append('빈 문자열과 공백만 있는 입력 거부' if lang=='ko' else 'refuses empty or whitespace-only text')
    if labels: add('input_rules', '\n'.join(labels))
    add('diff',plan['diff']);add('impact',impact_text(plan['impact'],lang,expert));add('plan','Plan hash: '+row['plan_hash'])
    if row['export_path']:add('package',row['export_path'])
    if row['export_path'] and any(item['mode']=='A' and item['outcome']=='COMMITTED' for item in row['exports']):add('signature',SIGNATURE_PENDING,True)
    add('sdk',sdk_text(engine,row,checks));history=recovery_text(engine,row);add('recovery_record',history,'RENAME_FAILED' in history or 'UNCONFIRMED' in row['recovery']['certainty'])
    if row['exports'] or row['ledger_state'] not in ('REVIEW_REQUIRED','APPROVED','REJECTED'):
        add('export_record',export_text(row),any(item['outcome']=='UNCONFIRMED' for item in row['exports']))
    mode='B' if plan.get('profile')==studio_b.PROFILE else 'A'
    if mode=='B':add('b_limits',B_LIMITS)
    add('scope',SCOPE[lang])
    if expert:add('expert_plan',json.dumps(plan,ensure_ascii=False,indent=2))
    actions=engine.actions(job)
    preview = (row['ledger_state'] == 'REVIEW_REQUIRED' and 'approve' in actions
               and plan.get('profile') in (profile.PROFILE, profile.sdk_entry_profile.PROFILE)
               and shield and shield.get('status') == 'REVIEWED' and not plan['checks'].get('dynamic_preview'))
    return {'preview_available':bool(preview),'job':row['id'],'state':row['state'],'plan_hash':row['plan_hash'],'profile':plan.get('profile'),'mode':mode,'stopped':engine.stopped(row),
            'sections':found,'actions':actions,'next':engine.next_call(row),'token':engine._issue_review(row) if 'approve' in actions else None}

def plain(review):
    """The sections as one text, for front ends that show a single scrolling view."""
    return '\n\n'.join((item['title']+'\n' if item['title'] else '')+item['text'] for item in review['sections'])+'\n'

def sealed_text(impact,lang):
    """One notice before the diff naming the parts Foundry did not inspect; empty for profiles without sealed parts."""
    parts=impact.get('sealed_not_inspected')
    if not parts:return ''
    found=''.join('  '+part+': '+(review_ko.say(words) if lang=='ko' else words)+'\n' for part,words in profile.sealed_profile.found(impact))
    read=bool(impact.get('agent_graph'))  # OpenAI Agents: the graph was read from these files; only the model call stays sealed
    if lang=='ko':return ('\n봉인(실행하지 않음): '+', '.join(parts)+'\n원래 코드 그대로 유지됩니다. 에이전트 구조와 도구 입력의 흐름은 소스에서 읽었고(아래 \'에이전트 구조\'), 모델 호출과 실제 동작은 검사하지 않았습니다.\n' if read else
                         '\n봉인(검사하지 않음): '+', '.join(parts)+'\n내용과 동작은 검사하지 않았고, 원래 코드 그대로 유지됩니다.\n')+(found and '코드에서 보이는 것(안전 판정 아님):\n'+found)
    return ('\nSealed (not run): '+', '.join(parts)+'\nKept byte for byte. The agent graph and where tool inputs go were read from the source (see agent_graph); the model call and the actual behavior were not inspected.\n' if read else
            '\nSealed (not inspected): '+', '.join(parts)+'\nIts content and behavior were not inspected; it is kept byte for byte.\n')+(found and 'Visible in the code (not a safety verdict):\n'+found)

COMPAT={'ko':{'left_out':'패키지에서 뺀 파일 (내보내지 않음)','read_as':'다르게 읽은 설정 (원래 파일은 그대로 내보냄)',
              'unpinned':'버전이 고정되지 않은 의존성 (설치할 때 버전이 정해지며, Foundry는 그 버전을 검토하지 않음)'},
        'en':{'left_out':'Left out of the package (not exported)','read_as':'Metadata read differently (the original file is exported as is)',
              'unpinned':'Dependencies without a fixed version (the version is chosen at install time; Foundry did not review it)'}}

REVIEWED_AS={'ko':'판정 근거','en':'Reviewed as'}  # an impact key, not a section kind

def impact_text(impact,lang,expert):
    """The plan's impact: the exact JSON for experts, one line per statement otherwise (sealed parts have their own notice)."""
    strings=dict({key:TITLES[lang][key] for key in ('changed','preserved')},reviewed_as=REVIEWED_AS[lang])  # the rest of an impact is shown under its own name
    if expert:return json.dumps(impact,ensure_ascii=False,indent=2)
    lines=[];say=review_ko.say if lang=='ko' else (lambda text:text)  # display only: the plan and its hash keep the English
    for key,value in impact.items():
        if key in ('sealed_not_inspected','sealed_findings'):continue
        if key=='input_compat':  # what was left out of the package unread, and metadata read differently from its exact form
            if value.get('left_out'):lines.append(COMPAT[lang]['left_out']);lines+=['  - %s (%s)'%(name,say(why)) for name,why in value['left_out'].items()]
            loose=[i.removeprefix(profile.compat.UNPINNED) for i in value.get('read_as',[]) if i.startswith(profile.compat.UNPINNED)]
            other=[i for i in value.get('read_as',[]) if not i.startswith(profile.compat.UNPINNED)]
            if loose:lines.append(COMPAT[lang]['unpinned']);lines+=['  - '+item for item in loose]
            if other:lines.append(COMPAT[lang]['read_as']);lines+=['  - '+item for item in other]
            continue
        if value==[]:continue  # an empty statement has nothing to show under its name
        lines.append(strings.get(key,review_ko.heading(key) if lang=='ko' else key));lines+=['  - '+(say(item) if type(item) is str else json.dumps(item,ensure_ascii=False)) for item in (value if type(value) is list else [value])]
    return '\n'.join(lines)

def export_text(row):
    lines=['','Export record / 내보내기 기록 — recorded attempts only; old destinations are not inferred. / 기록된 시도만 표시하며 과거 목적지를 추정하지 않습니다.']
    if not row['exports']:
        return '\n'.join(lines+['No export intent recorded / 내보내기 의도 기록 없음. Missing history does not prove no external files exist / 기록 부재는 외부 파일 부재를 뜻하지 않습니다.'])+'\n'
    lines.append('Destination is recorded intent, not current file integrity or permission to retry. Candidate recovery does not resolve external exports. / 목적지는 당시 의도이며 현재 무결성·재시도 허가가 아닙니다. 후보 복구는 외부 내보내기를 해소하지 않습니다.')
    for item in row['exports']:
        lines.append(item['attempt']+' ['+item['mode']+'] '+item['outcome']+' -> '+item['destination'])
        if item['outcome']=='COMMITTED':lines.append('  Ledger commit recorded; current files not checked / 원장 완료 기록 있음, 현재 파일 미검사')
        elif item['outcome']=='REFUSED':lines.append('  No file written: the folder already existed / 이미 있는 폴더라 아무 파일도 쓰지 않음')
        else:lines.append('  Effects UNCONFIRMED: files may be absent, partial or complete. Inspect this path; do not assume success or retry automatically. / 영향 미확정: 파일이 없거나 일부 또는 전부 남을 수 있습니다. 이 경로를 확인하고 성공 추정·자동 재시도하지 마세요.')
        if item['error']:lines.append('  '+item['error'])
    return '\n'.join(lines)+'\n'

def sdk_text(engine,row,checks):
    from . import facilities_profile as facilities
    from . import sdk_targets
    target=sdk_targets.for_profile(row['payload'].get('profile'))
    if row['payload'].get('profile')==profile.sdk_entry_profile.PROFILE and not checks:
        if not row['export_path'] and row['payload'].get('checks', {}).get('dynamic_preview'):
            return ''
        if not row['export_path']:
            return '\nDocker preview requires separate consent / 승인 전 Docker 검사에는 별도 동의가 필요합니다.\n'
        return ('\nContainer check / 격리 실행 확인: NOT_RUN — "Run container check" imports this package with its SDK inside Docker (no network) '
                'and checks that the guard refuses bad input before anything leaves; the model answer is not checked. / '
                '"격리 실행 확인"을 누르면 Docker 안(네트워크 없음)에서 이 패키지를 SDK와 함께 불러와, 잘못된 입력이 밖으로 나가기 전에 거부되는지 확인합니다. 모델 답은 확인하지 않습니다.\n')
    if row['payload'].get('profile') in profile.SOURCE_PROFILES and target is None and row['payload'].get('profile')!=profile.sdk_entry_profile.PROFILE:
        return '\nSource static delivery / 소스 정적 전달: native SDK NOT_RUN; installed-SDK checks and result linking unsupported / 설치 SDK 검사·결과 연결 미지원.\n'
    if row['payload'].get('profile')==facilities.PROFILE:
        return '\nFacilities handoff / 시설 신고 인계: exact authored document change; static source delivery only. Native SDK NOT_RUN / 기존 1024자 경계 보존, 검토 문구 추가만 지원. 설치 SDK 검사·결과 연결 및 Studio 변환 미지원.\n'
    if not checks:
        if target is not None and target != 'langgraph' and hasattr(engine,'pack_inputs'):
            return '\nStatic delivery only in managed mode / 관리형 모드에서는 정적 전달만 지원: this target managed SDK pack is not included; native SDK NOT_RUN.\n'
        if not row['export_path'] or row['payload'].get('profile')==studio_b.PROFILE:return ''
        if row['export_pins'] is None:return '\nInstalled-SDK check / 설치 SDK 검사: unavailable — this package was exported before its pins were recorded, and nothing is inferred from its current bytes; export a fresh review to check it / 이 패키지는 pin 기록 전에 내보내져 검사할 수 없습니다(현재 바이트로 추정하지 않음). 새 검토로 다시 내보내세요.\n'
        if hasattr(engine,'pack_inputs'):
            return '\nManaged LangGraph SDK: NOT_RUN — use the offline pack panel and current-job environment binding. A separately admitted prepared pack is required; no automatic installation or external receipt linking. / 오프라인 팩 패널의 현재 작업 환경 연결을 사용하세요. 별도 인수된 준비 팩이 필요하며 자동 설치·외부 결과 연결은 하지 않습니다.\n'
        spec=sdk_targets.get(target or 'langgraph')
        return '\nInstalled %s SDK: NOT_RUN — choose an existing separately prepared hash-locked CPython %s venv and matching wheelhouse, or link a separate result. / 기존 해시 고정 venv와 해당 wheelhouse를 선택하거나 별도 결과를 연결하세요.\n' % (target or 'langgraph',spec['python'])
    lines=['','Installed-SDK check / 설치 SDK 검사 — only results whose package tree and producer revision equal the pins this job recorded at export (tree '+(row['export_pins'] or {}).get('tree_sha256','?')+') / 이 작업이 내보낼 때 기록한 pin(패키지 트리·생성기 리비전)과 일치하는 결과만 표시. A result file is not authenticated; now = the file when shown, not integrity / 결과 파일은 인증되지 않으며 now는 표시 시점 상태일 뿐 무결성이 아님']
    if checks and all(c.get('source') == 'preview' for c in checks):
        lines = ['', 'Pre-approval Docker run / 승인 전 Docker 검사 · 내보내기 전 기록']
    for number,check in enumerate(checks,1):
        outcome=check['outcome'];how={'gui_run':'run here / 여기서 실행','linked_folder':'linked folder / 연결한 폴더','container_run':'Docker container, no network / Docker 컨테이너, 네트워크 없음'}.get(check.get('source'),str(check.get('source')))
        lines.append('#'+str(number)+' '+outcome+' ('+check['native_sdk_execution']+') — '+how+' — '+check.get('at',check['started_at']))
        if outcome=='REJECTED':lines.append('  '+str(check.get('code'))+' — refused before the SDK interpreter started; nothing ran / SDK 인터프리터 시작 전 거부, 실행되지 않음')
        elif outcome=='STARTED_RESULT_NOT_CONFIRMED':lines.append('  '+('no result was recorded for this run' if check.get('reason')=='NO_RECORDED_RESULT' else 'only the start marker, no final receipt')+(' ('+check['error']+')' if check.get('error') else '')+': the check was begun; whether the SDK interpreter started, its outcome and effects are unconfirmed, and it is not retried automatically / 검사를 시작했으나 SDK 인터프리터 시작 여부·결과·영향 미확인, 자동 재시도 없음')
        elif outcome=='SDK_RUN_FAILED_AFTER_START':lines.append('  '+str(check.get('code'))+' — failed after the start; effects unconfirmed, raw child output kept in the folder, not retried automatically / 시작 후 실패, 영향 미확인, 원출력 보존, 자동 재시도 없음')
        else:
            lines.append('  findings / 발견: '+(', '.join(check.get('findings') or []) or 'none / 없음'))
            comp = check.get('comparison')
            if comp and check.get('observed_now') == 'UNCHANGED':
                lines.append('  Output matches / 출력 일치 · %d/%d' % (comp['matched'], len(comp['pairs']))
                             if comp['aligned'] else '  Cases unaligned / 비교할 예제 불일치')
                totals = comp['invocation_total_ns']
                if totals:
                    lines.append('  Single run / 단일 실행 합계 (ms) · %.3f → %.3f' % (totals['original']/1e6, totals['candidate']/1e6))
                for side, effects in comp['audit_events'].items():
                    lines.append('  %s · denied / 차단 %d · scratch writes / 임시 쓰기 %d' %
                                 (side, effects['denied'], effects['scratch_writes']))
                if 'workspace_observation' in check:
                    observed = check['workspace_observation']
                    lines.append('  Residual files / 종료 후 파일 %d · %d bytes · 폴더 %d' % (observed['files'], observed['bytes'], observed['directories']))
                lines.append('  Model cost and tokens not measured / 모델 비용과 토큰 미측정')
            lines+=['  qualification / 단서: '+q for q in check.get('qualifications') or []]
        if check.get('file'):lines.append('  file / 파일: '+check['file']+' (now: '+check.get('observed_now','?')+')')
        elif outcome!='REJECTED':lines.append('  folder / 폴더: '+str(check.get('folder'))) # a refused check leaves no folder
    return '\n'.join(lines)+'\n'

def recovery_notice(row):
    view=row['recovery']
    if view['certainty']!='UNCONFIRMED':return ''
    lines=['Recovery NOT fully confirmed / 복구가 완전히 확인되지 않음: '+', '.join(view['reasons'])+' — nothing here is inferred from files on disk or folder names / 디스크 파일이나 폴더 이름으로 추정하지 않음']
    for move in view['unconfirmed_moves']:
        if move.get('status')=='RENAME_FAILED':lines.append('  RENAME_FAILED '+move['name']+' (rename raised '+str(move.get('error'))+'; whether it moved is unknown / 이동 호출 오류, 실제 이동 여부 알 수 없음): '+move['source']+' -> '+move['target'])
        else:lines.append('  UNCONFIRMED '+move['name']+' (no recorded result / 결과 기록 없음): '+move['source']+' -> '+move['target'])
    why={'RENAME_ERROR_EFFECT_UNKNOWN':'A rename call raised an error. The error does not prove the folder stayed (on some filesystems, e.g. NFS per Linux rename(2), a rename can take effect and still report an error), and neither a later attempt nor what is on disk now resolves it. This may be a false alarm when nothing moved. / 이동 호출이 오류를 냈습니다. 오류만으로 폴더가 그대로라고 볼 수 없고(일부 파일시스템에서는 이동 후에도 오류가 날 수 있음), 이후 시도나 현재 디스크 상태로도 해소되지 않습니다. 실제로 이동하지 않았다면 과잉 경고일 수 있습니다.','PRIOR_ATTEMPT_UNRECORDED':'An earlier recovery attempt of this job left no record. / 이 작업의 이전 복구 시도는 기록이 없습니다.','PRIOR_ORIGIN_UNRECORDED':'The cause of the earlier UNKNOWN state was never recorded, so an unrecorded recovery cannot be ruled out. / 이전 UNKNOWN 상태의 원인이 기록되지 않아 기록 없는 복구를 배제할 수 없습니다.','PRIOR_STATE_UNRECORDED':'The record lacks the state this recovery started from. / 복구 시작 전 상태가 기록에 없습니다.','NO_RECORD':'Recovered before the record existed. / 기록이 생기기 전에 복구되었습니다.','NO_COMPLETED_RECORD':'The record has no completed recovery attempt. / 기록에 완료된 복구 시도가 없습니다.','UNCONFIRMED_REASON_NOT_DERIVABLE':'The stored state is unconfirmed but its reason cannot be derived from the record; it is not downgraded. / 저장 상태는 미확인이지만 기록에서 이유를 도출할 수 없어 낮추지 않습니다.'}
    for code in view['reasons']:
        if code in why:lines.append('  '+code+': '+why[code])
    return '\n'.join(lines)+'\n\n'

def recovery_text(engine,row):
    history=engine.recovery_history(row['id'])
    if not history:
        if row['state'] not in ('RECOVERING','UNKNOWN_RECOVERY_REQUIRED','RECOVERY_FAILED','RECOVERED_CANDIDATE_QUARANTINED','RECOVERED_UNCONFIRMED'):return ''
        return '\nRecovery record / 복구 기록: no recovery attempt recorded in this ledger; earlier attempts are UNVERIFIED and quarantine folders are not attributed by name. / 이 원장에 기록된 복구 시도가 없습니다. 이전 시도는 미확인이며 격리 폴더를 이름으로 귀속하지 않습니다.\n'
    lines=['','Recovery record / 복구 기록 — only attempts recorded in this ledger; attempts before the record existed are UNVERIFIED and not shown / 이 원장에 기록된 시도만 표시, 기록 이전 시도는 미확인. MOVED = rename returned and was recorded then, not a current byte check / 당시 이동 반환 기록, 현재 바이트 검증 아님 · RENAME_FAILED = the rename call raised; whether it moved is unknown / 이동 호출 오류, 실제 이동 여부 미상 · UNCONFIRMED = no recorded result, not treated as moved / 결과 기록 없음, 이동으로 보지 않음 · now = presence when shown, not integrity / 표시 시점 존재 여부, 무결성 아님']
    for number,attempt in enumerate(history,1):
        lines.append('#'+str(number)+' '+attempt['attempt']+' '+attempt['outcome']+(' — '+attempt['error'] if attempt['error'] else ''))
        for move in attempt['moves']:
            now=move['observed_now'];lines.append('  '+move['name']+' '+move['status']+(' (effect unknown / 이동 여부 미상)' if move['status']=='RENAME_FAILED' else '')+': '+move['source']+' -> '+move['target']+' (now: source '+('present' if now['source_exists'] else 'absent')+', target '+('present' if now['target_exists'] else 'absent')+')')
    return '\n'.join(lines)+'\n'
