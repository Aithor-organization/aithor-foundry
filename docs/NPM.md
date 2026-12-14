# Foundry through npm · npm 설치와 업데이트

## Install from npm · 공개 레지스트리에서 설치

[aithor-foundry@0.1.0-rc.1](https://www.npmjs.com/package/aithor-foundry/v/0.1.0-rc.1) is a release candidate. Use Node.js 22+, npm and CPython 3.12+. Pin the version for a repeatable installation. Close Foundry and [back up the workspace](#back-up-before-updating) before upgrading.

출시 후보를 설치하려면 아래처럼 버전을 지정하세요. 기존 사용자는 업데이트 전에 프로그램을 닫고 작업 공간을 백업하세요.

~~~sh
npm install -g --ignore-scripts aithor-foundry@0.1.0-rc.1
aithor-foundry doctor --json
aithor-foundry self-test --json
~~~

## Install a verified archive

The rc.3 candidate is available from the [GitHub Actions build](https://github.com/Aithor-organization/aithor-foundry/actions/runs/49297747358) as the `npm-candidate` artifact. Its tarball has SHA-256 `b9d82cf860b4341ad33cb2ced08bad54ca5a3a982d35d41885f821efc3bbda4f`. The registry command above installs rc.1.

The npm package contains a launcher, reviewed Python source, pinned data, fonts and third-party notices. It has no native executable, Python runtime, install hook or runtime npm dependencies. The optional Tk UI uses the existing interpreter. For CLI help use `aithor-foundry --help`. The local tarball commands below work without a registry account. Do not rely on a package name alone for provenance.

Node.js 22 이상, npm, CPython 3.12 이상이 필요합니다. 원격 레지스트리에 같은 이름이 있어도 이 파일과 동일하다고 가정하지 마세요. 신뢰하는 경로로 받은 SHA-256을 먼저 확인하세요. macOS는 shasum, Linux는 sha256sum, Windows는 PowerShell의 Get-FileHash를 사용할 수 있습니다. 결과가 다르면 설치하지 마세요.

~~~sh
shasum -a 256 aithor-foundry-0.1.0-rc.3.tgz
npm install -g --offline --ignore-scripts ./aithor-foundry-0.1.0-rc.3.tgz
aithor-foundry --version
aithor-foundry doctor --json
aithor-foundry self-test --json
~~~

전역 설치 권한 없이 한 번 검사할 때는 파일이 있는 폴더에서 실행하세요.

~~~sh
npm exec --offline --yes --ignore-scripts --package=./aithor-foundry-0.1.0-rc.3.tgz -- aithor-foundry self-test --json
~~~

- Python을 찾지 못하면 FOUNDRY_PYTHON에 신뢰하는 CPython 실행 파일의 절대 경로를 지정하세요. 설치 과정에서 Python이나 SDK를 내려받지 않습니다.
- doctor는 설치된 파일과 런타임을 점검합니다. self-test는 임시 폴더에 예제를 읽고 Shield 검사까지 진행합니다. 승인과 에이전트 실행은 하지 않습니다.
- Tk와 디스플레이가 있으면 `aithor-foundry app --check`로 임시 작업 공간에 화면을 만들고 닫아 확인한 후 `aithor-foundry app`으로 사용하세요. Apple 공증은 별도로 배포하는 네이티브 앱에 대해 판단합니다. 이 아카이브에는 .app, .pkg 또는 네이티브 실행 파일이 없습니다.

## Review, deliver and verify

~~~sh
aithor-foundry inspect ./my-agent --json
aithor-foundry deliver ./my-agent --out ./guarded
aithor-foundry jobs
aithor-foundry receipt JOB_ID > receipt.json
aithor-foundry verify ./guarded --pins ./receipt.json
~~~

deliver 실행 중 검토 화면과 계획 해시를 읽고 직접 승인합니다. 완료 후 표시된 ID를 JOB_ID 대신 입력하세요. receipt.json은 새 파일을 사용하고 출력 패키지 바깥에 보관합니다. 수신자에게 독립적으로 전달하세요. 정적 검증 결과와 외부 서명, 운영 실행 허가는 별개입니다. [지원 범위와 제한](API.md)을 확인하세요.

## Back up before updating

Close the desktop and all running jobs. Keep the old archive, a cold backup and its digest together. A backup may contain sensitive source and receipts. Use a restricted directory. Restoring uses a new destination only. It never reverses external effects, relocates references to other folders or authorizes another execution.

업데이트 전에 모든 창을 닫고 기존 버전의 작업 폴더를 보존하세요. 아래 경로는 macOS와 Linux 예시입니다. 최초 업그레이드에서는 새 CLI의 backup을 먼저 사용하세요. 이 명령은 원본 DB를 변경하지 않습니다. 새 버전의 GUI 실행이나 ledger-check는 원장 형식을 갱신할 수 있습니다.

~~~sh
aithor-foundry backup --workspace "$HOME/FoundryDeliveryCandidate" --out ./backup-before-update
aithor-foundry restore ./backup-before-update --sha256 SAVED_DIGEST --out ./restored-copy
aithor-foundry jobs --workspace ./restored-copy
~~~

SAVED_DIGEST는 백업 결과의 sha256입니다. 파일명, 내용 및 빈 디렉터리를 검증합니다. 권한·확장 속성·시각을 그대로 복제하는 도구는 아닙니다. 작업 폴더에 링크 또는 가상 환경이 있으면 자동 복사가 거부될 수 있습니다. 이 경우 원본을 그대로 유지하고 운영체제 전체 백업을 사용하세요. 경로가 달라지면 기존 외부 실행 결과는 다시 확인해야 합니다.

교체할 때는 새 파일의 해시를 확인한 뒤 설치 명령을 새 파일 경로로 다시 실행합니다. 되돌리려면 업그레이드 후의 작업도 별도로 보존한 다음 이전에 보관한 패키지와 그 당시의 사본을 함께 사용하세요. 새 원장을 이전 앱으로 열지 마세요. 제거 명령은 `npm uninstall -g aithor-foundry`입니다. 프로그램 폴더 바깥에 있는 작업 기록은 유지됩니다.

## Build and test

Use a clean public source checkout without operator cores. Choose a new output directory. These commands prepare a candidate locally and do not publish it.

~~~sh
python3.14 -I -B packaging/npm_release.py --out ../npm-out
python3.14 -I -B packaging/npm_smoke.py ../npm-out/aithor-foundry-0.1.0-rc.3.tgz --gui
~~~

Omit --gui on a headless machine. The test installs the exact archive into a disposable prefix with networking disabled in npm, exercises the CLI, rejects tampering and verifies workspace preservation after reinstallation. On POSIX it also runs an interactive terminal round trip for the built-in example. The package receipt records all file hashes, npm integrity and the archive SHA-256. The CI job creates a test artifact only. A dry run does not verify ownership of the registry name, account permissions or publication.
