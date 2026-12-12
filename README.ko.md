# youtube-stats

[English](README.md)

내가 사용을 승인한 YouTube 채널을 조회하는 읽기 전용 명령줄 도구입니다. 업로드 정보는 YouTube Data API v3로, 채널 보고서는 YouTube Analytics API로 조회합니다. 프로젝트 폴더에서 아래 명령을 실행합니다.

## 설치

Python 3.10 이상을 사용합니다. 가상환경을 권장합니다. 설치 요구 사항에는 google-auth-oauthlib 1.5.0 이상이 포함됩니다. 사용할 가상환경을 활성화한 뒤 다음 명령을 실행합니다.

```sh
python -m pip install -r requirements.txt
python yt_stats.py --help
```

## Google OAuth 준비

1. [Google Cloud 콘솔](https://console.cloud.google.com/)에서 프로젝트를 만들고 **YouTube Data API v3**와 **YouTube Analytics API**를 사용 설정합니다.
2. OAuth 동의 화면을 설정합니다. 앱이 테스트 모드라면 자신의 Google 계정을 테스트 사용자로 추가합니다. 외부 사용자 유형의 테스트 앱에서는 갱신 토큰이 보통 7일 후 만료됩니다. Google이 승인이 폐기됐거나 만료됐다고 확인하면(`invalid_grant`) 다시 로그인합니다. 갱신 요청 중 연결이 끊기거나 시간이 초과되면 연결을 확인하고 명령을 다시 실행합니다.
3. **데스크톱 앱** 유형의 OAuth 클라이언트를 만들고 JSON을 내려받습니다. 설정 폴더에 `client_secret.json`으로 저장합니다. Windows의 기본 위치는 `%LOCALAPPDATA%\youtube-stats`이며, `LOCALAPPDATA`가 없으면 `~/.config/youtube-stats`를 사용합니다. 채널별로 설정을 구분하려면 `YOUTUBE_STATS_CONFIG_DIR` 환경 변수에 별도 폴더를 지정합니다.
4. `python yt_stats.py videos`를 실행하고 조회할 채널의 소유자로 로그인해 읽기 전용 권한 두 개를 허용합니다. 브라우저 인증은 로컬 콜백으로 완료됩니다. 브라우저는 자동으로 열리고 새 로그인이 필요할 때 동의를 다시 요청합니다. 저장된 갱신 토큰 없이 재설치한 경우에도 같습니다. 브라우저 콜백은 3분 안에 완료합니다. 콜백이 끝나지 않으면 기본 브라우저를 확인하고 명령을 다시 실행합니다. 이후 토큰 교환에는 별도로 연결과 읽기 각각 30초 제한을 적용합니다. Google에서 갱신 토큰을 받으면 같은 설정 폴더에 소유자만 읽을 수 있는 `token.json`을 저장합니다. 갱신 토큰을 받지 못하면 Google 계정에서 앱 연결을 확인하고 다시 로그인합니다. 자격 증명을 다시 읽을 수 있는지 확인한 뒤 저장합니다. 필수 권한이 빠졌거나 저장된 승인 범위를 확인할 수 없거나 API가 OAuth 권한 부족을 알리면 종료 코드 1을 반환합니다. 설정 폴더에 `token.json`이 있으면 이름을 바꿔 보관합니다. Google 계정에서 앱 연결을 해제하고 명령을 다시 실행한 뒤 YouTube와 YouTube Analytics 읽기 권한을 모두 허용합니다. SDK가 승인 범위를 알려주면 실제 승인 범위를 저장합니다. 이전에 권한이 과다 기록된 파일은 파일만으로 구별할 수 없습니다. 두 파일은 저장소 밖에 보관합니다.

## 사용

```sh
python yt_stats.py videos --json
python yt_stats.py summary --by day --start 2025-01-01 --end 2025-01-28
python yt_stats.py traffic --video=YOUR_VIDEO_ID
python yt_stats.py retention --video=YOUR_VIDEO_ID --raw --audience all --json
python yt_stats.py sources --type YT_SEARCH
```

`YOUR_VIDEO_ID`에는 `videos`에서 확인한 영상 ID를 넣습니다. 하이픈으로 시작하는 ID는 `--video=-ID` 형식으로 지정합니다. 영문 ASCII 문자, 숫자, 하이픈, 밑줄로 구성된 11자 영상 ID 하나를 지정합니다. `daily`, `audience`, `geo`, `device`, `subs`, `top` 보고서도 있습니다. `top --video=YOUR_VIDEO_ID`는 해당 영상의 기간 합계를 표시합니다. `python yt_stats.py retention --help`처럼 하위 명령의 도움말에서 옵션을 볼 수 있습니다. 표와 JSON의 일부 열 이름과 오류 문구는 한국어입니다.

Windows PowerShell 5.1에서 UTF-8 JSON을 파이프로 받기 전에 콘솔 인코딩을 설정합니다:

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
python yt_stats.py videos --json | ConvertFrom-Json
```

## 한계

- 403에 여러 사유가 있으면 속도 제한 사유가 가려질 수 있고 `servingLimitExceeded`도 중단 조건으로 인식하지 않아 `videos`가 추가 요청을 보낼 수 있습니다.
- 업로드 목록 조회 중 일일 할당량이 소진돼도 `videos`가 이미 확보한 ID의 상세 조회를 시작할 수 있습니다.

- 저장된 OAuth 세션에 갱신 토큰이 빠져 있으면 HTTP 401 뒤에 연결 확인과 재실행 안내가 나올 수 있습니다. `token.json` 이름을 바꿔 보관한 뒤 명령을 다시 실행해 로그인합니다.

- `videos` 상세 조회 중 일일 API 할당량이 소진되면 남은 묶음도 요청한 뒤 종료 코드 1을 반환할 수 있습니다.

- Google OAuth에서 선택한 채널을 조회합니다. 조회 기간은 미국 태평양 시간 기준이며 기본값은 어제까지 28일입니다. 지표 반영이 늦거나 일부 행과 선택 필드가 비어 있을 수 있습니다. Analytics 응답에는 행이 비어 있어도 요청한 차원과 필수 지표의 열이 있어야 합니다. 유지율 지표는 빠질 수 있습니다. `videos`의 공개일 열은 [YouTube의 `snippet.publishedAt`](https://developers.google.com/youtube/data/reference/rest/v3/videos#snippet.publishedAt)에서 받은 UTC 날짜입니다. 소유자가 조회한 비공개 영상(공개 전 예약 영상 포함)이나 일부 공개로 업로드한 영상에는 업로드 날짜가 표시될 수 있습니다. 공개 영상의 첫날을 Analytics 보고서에 포함하려면 공개 시각의 태평양 날짜를 `--start`에 지정합니다.
- 시청 유지율은 기본적으로 자연 유입만 조회합니다. `--audience all`은 광고 시청을 포함하고, `--raw`는 API의 유지율 지점을 그대로 출력합니다. 요청한 영상의 길이를 확인하면 초 단위 열을 추가합니다. 빠진 유지율 값은 표에서 빈칸, JSON에서 `null`로 표시합니다. 구간 평균에는 지표별로 값이 있는 지점만 사용합니다.
- API 요청 한도, 권한, 지표 조합 제한이 적용됩니다. `reach`는 썸네일 노출수와 클릭률을 요청합니다. Analytics API의 `reports.query`는 이 두 지표를 제공하지 않습니다. YouTube Studio에서 확인합니다. `sources`, `top` 등 상세 보고서는 최대 행 수가 정해져 있습니다. `videos`에서 읽을 수 없는 횟수는 표에서 빈칸, JSON에서 `null`로 표시합니다.
- API 오류는 종료 코드 1로 나타납니다. 보조 요청에 실패하면 일부 결과만 출력될 수 있습니다. `videos`가 HTTP 429나 `rateLimitExceeded` 또는 `userRateLimitExceeded` 사유가 담긴 403을 받으면 남은 요청을 멈추고 확보한 상세 행을 출력합니다. 업로드 목록에서 한도에 걸리면 상세 조회를 건너뛰고 빈 결과를 출력합니다. 호출 한도가 풀린 뒤 다시 실행합니다. `videos`의 상세 응답에서 누락, 중복, 요청하지 않은 영상은 오류로 알립니다. 요청한 ID마다 유효한 행을 하나씩 출력합니다. `top`은 유효한 순위 행을 출력하고, 누락된 제목은 빈칸과 오류로 표시합니다. `--json`에서 표준 출력은 결과용이고 진단은 표준 오류로 나옵니다. 일부 결과나 실패 여부는 종료 코드로 확인합니다. `device --json`에서 성공한 보고서의 값은 배열, 실패한 보고서의 값은 `{"오류": "문구"}`입니다. 오류는 표준 오류에도 나오며 종료 코드는 1입니다.

- EFS를 지원하는 Windows에서 기존 `token.json` 파일에만 EFS 암호화를 적용했다면 토큰 교체 때 암호화가 유지되지 않을 수 있습니다. Windows 11 Home에는 EFS가 없습니다.
- Linux에서 토큰 저장 직후 전원이 끊기면 재부팅 후 새 `token.json`이 없을 수 있습니다. 파일 내용은 동기화하지만 교체 후 설정 폴더 항목의 영속성은 보장하지 않습니다.
- API 요청 중 SDK가 갱신한 자격 증명은 두 필수 권한이 있으면 그 요청에 사용하며, 메모리에만 둡니다. 저장 파일은 도구가 직접 로그인하거나 시작 시 갱신할 때 업데이트합니다.
- OAuth 로컬 콜백의 3분 제한은 연결 대기에 적용됩니다. 연결 뒤 브라우저가 HTTP 요청을 끝내지 않으면 CLI가 더 오래 기다릴 수 있습니다.
- `top`은 API가 같은 영상의 순위 행을 여러 번 보내면 중복으로 표시할 수 있습니다. 제목이 비어 있으면 빈칸을 내고, 같은 ID의 제목이 여러 번 오면 마지막 값을 씁니다. 순위 행의 열 개수가 맞지 않으면 종료 코드 1로 끝나고 순위는 출력되지 않습니다.
- Analytics의 지표별 값 범위를 모두 검사하지 않습니다. API가 규격에 맞지 않는 조회수나 유지율 값을 보내면 결과에 남을 수 있습니다. 제목에 백스페이스 같은 제어 문자가 있으면 터미널에 따라 표의 글자가 다르게 보일 수 있습니다.

- 기존 토큰을 읽지 못하거나 형식이 손상되면 로그인으로 교체될 수 있으므로 복구 전에 백업하세요. 같은 OAuth 클라이언트에 이미 부여한 추가 권한이 토큰 갱신 요청에 포함될 수 있습니다.
- `client_secret.json` 교체만으로 기존 토큰의 클라이언트가 바뀌지는 않습니다. 별도 설정 폴더를 사용하세요. 앱 연결 해제는 같은 Google Cloud 프로젝트의 다른 인증에도 영향을 줄 수 있습니다.
- exFAT나 FAT32 설정 드라이브에서는 토큰의 소유자 전용 보호를 보장할 수 없습니다. 접근 제어 목록을 지원하는 드라이브를 사용하세요.
- API 응답에 잘못된 영상 ID가 있으면 출력은 되지만 다음 명령에서 거부될 수 있습니다.

- 토큰 엔드포인트가 `invalid_client` 또는 `invalid_scope`를 반환해도 연결 오류로 안내할 수 있습니다. `invalid_client`는 데스크톱 OAuth 클라이언트 설정을, `invalid_scope`는 요청한 권한과 승인된 권한을 확인합니다.
- API 요청 중 토큰이 거부되고 갱신에서 승인 폐기가 확인돼도 남은 보고서나 영상 묶음에서 갱신을 다시 시도한 뒤 종료 코드 1로 끝날 수 있습니다.
- 값을 하나 받는 옵션을 반복하면 마지막 값만 사용합니다. 앞선 값이 인자 파싱을 통과해야 합니다.
- 표 너비는 근사치입니다. 결합 이모지를 여러 글자로 표시하거나 다른 칸 너비를 쓰는 터미널에서는 열이 어긋날 수 있습니다.


## 오프라인 테스트

```sh
python -B -m unittest discover -s tests -v
```

테스트는 가짜 API 응답을 사용하며 위 Python 패키지가 필요합니다.

MIT 라이선스입니다. [LICENSE](LICENSE)를 참고하세요.
인스타그램: [@gyulbit.music](https://www.instagram.com/gyulbit.music/) · X: [@gyulbit_music](https://x.com/gyulbit_music) · 유튜브: [@gyulbit_music](https://www.youtube.com/@gyulbit_music)
