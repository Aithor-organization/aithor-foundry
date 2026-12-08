# macOS 빠른 시작

Linux와 같은 소스 GUI와 정적 전달 흐름(검사 → 승인 → 후보 → 재검사 → A 내보내기)을
macOS에서 실행한다. 설치형 SDK 검사는 macOS에서 지원하지 않는다(아래 "제한").

## 준비

- 확인된 환경: macOS (Darwin 25.3, Apple Silicon arm64), Homebrew Python 3.14.10 + Tk 9.1. Intel Mac은 미확인
- Python 3.14와 Tk. Homebrew 기준:

```bash
brew install python@3.14 python-tk@3.14
/opt/homebrew/bin/python3.14 -c "import tkinter; print(tkinter.TkVersion)"
```

python.org 설치본은 Tk를 포함한다. Homebrew Python은 `python-tk@3.14`가 없으면
`No module named '_tkinter'`로 시작이 차단된다.

## 소스에서 실행

```bash
cd aithor-foundry
mkdir -p ~/FoundryWork
python3.14 start-foundry-platform-candidate.py --workspace ~/FoundryWork/ws --check   # 창 없이 점검만
python3.14 start-foundry-platform-candidate.py --workspace ~/FoundryWork/ws
```

예제: `examples/langgraph-input-guard/input`을 고르고 최대 입력 글자 수를 20으로 둔다.
절차는 [README.md](README.md)의 Windows/Linux 설명과 같다.

🔴 작업 공간과 입력 폴더는 **심볼릭 링크를 거치지 않는 경로**여야 한다. macOS의 `/tmp`는
`/private/tmp`, `/var`는 `/private/var`로 가는 링크라서 `symlink/reparse point`로 거부된다.
의도된 안전 검사다. 홈 디렉터리 아래 경로를 쓰면 된다.

## 테스트

```bash
python3.14 -B -m platform_candidate_v014.run_tests      # 준비물 없이 도는 기본 묶음
python3.14 -B -m unittest discover -s tests -t .
```

두 묶음 모두 임시 폴더를 실제 경로로 바꿔 돌린다(`/var/folders/...`는 `/var` 링크 아래라 Foundry가 거부한다).
설치 SDK 묶음(`tests_sdk`, `tests_sdk_frameworks`)은 환경변수가 없으면 돌리지 않고 `SDK_NOT_RUN — not run, not a pass`로
따로 적는다. 통과가 아니다. 직접 지정해 돌리면 종전대로 실패한다. `tests_desktop`은 실제 디스플레이에서 Tk 창을 연다.

## `.app` 빌드

PyInstaller는 별도 가상환경에 설치한다. 기존 Python 환경을 바꾸지 않는다.
버전과 파일 해시는 `platform_candidate_v014/build_pyinstaller.lock`에 고정돼 있어, 해시가 다른 파일은 설치되지 않는다.

```bash
python3.14 -m venv ~/FoundryWork/build-venv
~/FoundryWork/build-venv/bin/python -m pip install --require-hashes --only-binary=:all: --no-deps \
  -r platform_candidate_v014/build_pyinstaller.lock
~/FoundryWork/build-venv/bin/python -I platform_candidate_v014/build_program.py \
  --source "$PWD" --output ~/FoundryWork/build-out        # 출력 폴더는 새로 만든다
~/FoundryWork/build-out/dist/FoundryDeliveryCandidate.app/Contents/MacOS/FoundryDeliveryCandidate --check
open ~/FoundryWork/build-out/dist/FoundryDeliveryCandidate.app
```

`--workspace` 없이 열면 폴더 선택 창이 뜨고, 고른 폴더 아래에
`FoundryDeliveryCandidate-workspace`를 쓴다. 터미널에서 실행하면 시작 차단 사유가 stderr에
`STARTUP_BLOCKED` JSON으로도 출력된다.

빌드 결과는 같은 아키텍처(arm64 또는 x86_64)에서만 실행된다. 두 아키텍처를 모두 배포하려면
각 아키텍처의 Mac에서 따로 빌드한다.

### 서명과 공증 (배포 전 필수)

서명하지 않은 `.app`(기본값은 ad-hoc 서명)은 다른 Mac에서 내려받으면 Gatekeeper가 실행을 막는다.
배포하려면 Apple Developer ID로 서명하고 공증한다.

먼저 공증 자격 증명을 키체인 프로필로 한 번 저장한다. 앱 암호(account.apple.com → 앱 암호)는
프롬프트에서 직접 입력하며, 빌드 스크립트는 프로필 이름만 받는다.

```bash
xcrun notarytool store-credentials <프로필 이름> --apple-id <Apple ID 이메일> --team-id <TEAMID>
```

```bash
~/FoundryWork/build-venv/bin/python -I platform_candidate_v014/build_program.py \
  --source "$PWD" --output ~/FoundryWork/build-release \
  --codesign-identity "Developer ID Application: <이름> (<TEAMID>)" \
  --notary-profile <프로필 이름>
```

`--codesign-identity`를 주면 PyInstaller가 hardened runtime과 timestamp를 붙여 서명한다.
`--notary-profile`을 주면 이어서 공증 제출(`notarytool submit --wait`), 스테이플,
`stapler validate`, Gatekeeper 판정(`spctl --assess`가 `Notarized Developer ID`여야 함)을 하고,
스테이플된 `.app`을 `FoundryDeliveryCandidate-macos-<arch>.zip`으로 묶는다. 배포할 파일은 이 zip이다.
한 단계라도 실패하면 빌드는 실패로 끝나고, 공증이 거부되면 Apple 로그를 `notary-log.json`에 남긴다.
`BUILD_RECEIPT.json`에는 `notarized`, `notary_submission_id`, `distribution_zip_sha256`이 기록된다.

공증 제출에서 `HTTP 403 … required agreement is missing or has expired`가 나오면
developer.apple.com에서 Account Holder가 대기 중인 약관에 동의해야 한다.

## 제한

| 항목 | macOS 상태 |
|---|---|
| 정적 전달(A 내보내기), GUI, 재시작·복구 | 지원 |
| 설치형 SDK 검사(`sdk_prepare`, GUI의 SDK 검사) | 미지원 — lock이 Linux x86_64·Windows wheel 기준 |
| 승인 신원 | uid + 기기 UUID(`gethostuuid`) + 부팅 세션(`kern.bootsessionuuid`)의 해시. Linux와 달리 saved uid와 PID namespace는 확인하지 않는다(macOS에 공개 API 없음). 사람의 존재는 확인하지 않는다(모든 플랫폼 동일) |
| 작업 공간 잠금 | `flock` + `renamex_np(RENAME_EXCL)`. 이전 소유자는 `kill(pid, 0)`이 ESRCH일 때만 죽은 것으로 판정한다. PID가 살아 있거나 재사용됐으면 계속 차단한다 |
| 네트워크 파일시스템, 전원 차단 내구성 | Linux와 동일하게 보장하지 않음 |
