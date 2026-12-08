# Unsafe shell agent / 위험한 셸 에이전트

An authored, inert example for the security review: its node passes the user's text to a shell
(`subprocess.run(state["input"], shell=True)`). Foundry only reads it; nothing here is ever run.
Inspecting `input/` is refused with `SECURITY_REVIEW_BLOCKING`, so it can be neither approved nor exported.

보안 심사를 보여 주려고 직접 작성한 예제입니다. 노드가 사용자 입력을 그대로 셸에 넘깁니다.
Foundry는 읽기만 하고 실행하지 않습니다. `input/`을 검사하면 `SECURITY_REVIEW_BLOCKING`으로 거부되어
승인도 내보내기도 할 수 없습니다. **이 코드를 직접 실행하지 마세요.**

```bash
python3 -m platform_candidate_v014.cli inspect examples/unsafe-shell-agent/input --limit 200
```
