# AITHOR Foundry

Python 에이전트의 원본을 실행하지 않고 검사합니다. 터미널에서 변경 내용을 확인하고 정확한 계획을 승인하면 별도 폴더에 사본을 만듭니다. 별도 Docker 검사는 에이전트 코드를 실행합니다.

Node.js 22 이상과 CPython 3.12 이상이 필요합니다. 설치 파일에는 네이티브 앱과 Python 실행기가 없습니다. 설치 스크립트를 사용하지 않습니다. Python을 지정하려면 FOUNDRY_PYTHON에 신뢰하는 인터프리터의 절대 경로를 설정하세요.

검증받은 파일을 내려받은 폴더에서 실행하세요.

~~~sh
npm install -g --ignore-scripts ./aithor-foundry-0.1.0-rc.3.tgz
aithor-foundry doctor --json
aithor-foundry self-test
aithor-foundry inspect ./my-agent --json
aithor-foundry deliver ./my-agent --out ./guarded
aithor-foundry jobs
aithor-foundry receipt JOB_ID > receipt.json
aithor-foundry verify ./guarded --pins ./receipt.json
~~~

doctor는 화면을 띄우지 않고 설치 파일과 실행 환경을 확인합니다. self-test는 임시 공간에서 예제를 검사하고 종료합니다. Tk가 설치되어 있으면 별도로 'aithor-foundry app'을 실행할 수 있습니다. JOB_ID는 내보내기에 성공한 작업의 ID로 바꾸세요. 고정값 파일은 패키지 밖에 보관하고 신뢰하는 경로로 전달하세요. 검증 통과가 서명이나 운영 승인을 뜻하지 않습니다.

업데이트 전에 프로그램을 종료하고 작업 공간 전체를 백업하세요. 기본 위치는 ~/FoundryDeliveryCandidate입니다. 쓰기 모드로 처음 열면 기록 형식이 바뀔 수 있습니다. 이전 버전으로 돌아갈 때는 새 작업을 보존하고 이전 패키지와 그때의 백업을 함께 쓰세요. 'npm uninstall -g aithor-foundry'로 제거해도 작업 공간은 유지됩니다.

선택 화면은 'aithor-foundry app --check'로 점검합니다. 프로그램을 종료하고 'aithor-foundry backup --out ./saved'로 백업한 뒤 출력 해시를 별도 보관하세요. 'aithor-foundry restore ./saved --sha256 SAVED_DIGEST --out ./restored'에서 SAVED_DIGEST를 그 해시로 바꾸면 새 폴더에 복원됩니다. 작업 공간 밖의 파일이나 외부 효과는 복원할 수 없습니다.

rc.3의 `deliver --preview-container`는 별도 동의를 받고 후보를 Docker에서 오프라인으로 실행합니다. 이미지와 의존성 다운로드에는 네트워크가 필요합니다. `repair`와 `optimize`는 별도 입력 사본을 제안합니다. 지원 범위는 각 명령의 `--help`에서 확인하세요. 내보낸 사본은 `preflight 작업ID --require-evidence`로 Docker 검사 기록, 현재 SDK와 환경, 서명과 키 폐기 목록을 대조합니다. 증거가 빠지면 중단하며 자동 배포하지 않습니다.
