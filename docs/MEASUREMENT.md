# Measuring repeated calls · 반복 호출 실측

## Run the local example

From a source checkout, use CPython 3.12+ with a trusted local Ollama server and the qwen2.5:0.5b model already available. Set OLLAMA_NO_CLOUD=1 on the server. The benchmark is a source-only test tool. It only contacts 127.0.0.1 on the specified port, using fixed public questions. It never loads an application, prompts from disk or an API key.

~~~sh
python3.14 -IB packaging/measure_batch.py --run-local-model --port 11434 --out ./measurements
python3.14 -B -m platform_candidate_v014.cli inspect ./measurements/input --entry agent:agent --limit 200 --json --workspace ./measurement-jobs
~~~

Replace JOB with the review ID above. Use the same checkout or the matching rc.3 installation.

~~~sh
python3.14 -B -m platform_candidate_v014.cli optimize JOB --batch-function agent.py:request_each --reuse-identical --usage ./measurements/usage.json --json --workspace ./measurement-jobs
~~~

The example measures the built-in helper and its generated replacement through the same local adapter. It compares ordered results for three lists, including one list without duplicates. The adapter calls the local model sequentially for each requested string. The model receives one additional warm-up call outside the totals. Output hashes capture exact equality only. A single timing run depends on hardware and caching. Treat this as a workload-specific measurement, not a forecast of production latency or charges.

## 적용 조건

동일한 문자열 입력이 항상 같은 문자열 결과를 내고 호출마다 별도의 효과가 없을 때만 중복 제거를 선택하세요. 한 번의 함수 호출 안에서만 결과를 재사용합니다. 세션별 상태가 있는 요청, 매번 다른 응답을 원하는 작업, 쓰기나 알림을 수반하는 작업에는 사용하지 마세요. 동일한 응답을 보장할 수 없으면 기본 동작을 유지하세요.

실험은 사전에 고정한 예제와 Foundry가 생성한 대체 함수만 실행합니다. 사용자가 지정한 에이전트는 실행하지 않습니다. 실행 결과는 새 폴더에 저장합니다.

- input은 다시 검사할 입력 예제입니다.
- usage.json은 요청별 토큰과 비용 기록입니다.
- report.json은 입력·출력 비교, 호출 수, 토큰과 지연의 합계 및 차이를 담습니다. 측정한 값은 모델 서버가 반환한 토큰 수입니다.
- LOCAL_NO_PROVIDER_FEE는 제공자 API 청구액이 0임을 뜻합니다. 전력이나 하드웨어 비용은 포함하지 않습니다.

## Per-request receipts · 호출별 기록

Both `compare-usage` and `optimize --usage` accept the original foundry-usage/1 format and foundry-usage/2. For v2, follow the generated usage.json structure. Supply the two tree hashes printed by the exact proposal or the verified export. The fields below are mandatory and extra fields are refused.

| 위치 | 필드 |
| --- | --- |
| 최상위 | schema 값 foundry-usage/2, billing, original, candidate |
| original 및 candidate | tree_sha256, cases |
| cases의 각 항목 | id, input_sha256, output_sha256, elapsed_ms, calls |
| calls의 각 요청 | request_sha256, model, input_tokens, output_tokens, cost_usd_micros |

For real bills, use PROVIDER_REPORTED with the actual per-request amounts in millionths of a US dollar. Hash each distinct provider request identifier for request_sha256. Keep the raw bills in a trusted system. Never fill an unknown charge with zero or a guessed price. Do not include raw prompts, answers or credentials. Costs, token counts and elapsed milliseconds must be nonnegative integers. Measure elapsed time for the entire case, including concurrent calls.

사례마다 요청을 1~1,000건까지 기록할 수 있고 한쪽 전체의 상한은 10,000건입니다. 요청 식별자 중복과 서로 다른 모델을 섞은 사례를 거부합니다. 원본과 후보의 모델이나 출력이 다르거나 개별 비용이 증가한 경우 비용 절감으로 표시하지 않습니다. 외부 청구 자료의 진위와 응답 품질은 독립적으로 검증해야 합니다. 입력 사본 작성 승인은 별도로 받습니다.
