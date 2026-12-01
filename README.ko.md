# youtube-stats

[English](README.md)

내가 사용을 승인한 YouTube 채널을 조회하는 읽기 전용 명령줄 도구입니다. 업로드 정보는 YouTube Data API v3로, 채널 보고서는 YouTube Analytics API로 조회합니다. 프로젝트 폴더에서 아래 명령을 실행합니다.

## 설치

Python 3.10 이상을 사용합니다. 가상환경을 권장합니다. 사용할 가상환경을 활성화한 뒤 다음 명령을 실행합니다.

```sh
python -m pip install -r requirements.txt
python yt_stats.py --help
```

## Google OAuth 준비

1. [Google Cloud 콘솔](https://console.cloud.google.com/)에서 프로젝트를 만들고 **YouTube Data API v3**와 **YouTube Analytics API**를 사용 설정합니다.
2. OAuth 동의 화면을 설정합니다. 앱이 테스트 모드라면 자신의 Google 계정을 테스트 사용자로 추가합니다.
3. **데스크톱 앱** 유형의 OAuth 클라이언트를 만들고 JSON을 내려받습니다. 설정 폴더에 `client_secret.json`으로 저장합니다. Windows의 기본 위치는 `%LOCALAPPDATA%\youtube-stats`이며, `LOCALAPPDATA`가 없으면 `~/.config/youtube-stats`를 사용합니다. 채널별로 설정을 구분하려면 `YOUTUBE_STATS_CONFIG_DIR` 환경 변수에 별도 폴더를 지정합니다.
4. `python yt_stats.py videos`를 실행하고 조회할 채널의 소유자로 로그인해 읽기 전용 권한 두 개를 허용합니다. 브라우저 인증은 로컬 콜백으로 완료됩니다. 도구는 같은 설정 폴더에 `token.json`을 저장합니다. 두 파일은 저장소 밖에 보관합니다.

## 사용

```sh
python yt_stats.py videos --json
python yt_stats.py summary --by day --start 2025-01-01 --end 2025-01-28
python yt_stats.py traffic --video YOUR_VIDEO_ID
python yt_stats.py retention --video YOUR_VIDEO_ID --raw --audience all --json
python yt_stats.py sources --type YT_SEARCH
```

`YOUR_VIDEO_ID`에는 `videos`에서 확인한 영상 ID를 넣습니다. `daily`, `audience`, `geo`, `device`, `subs`, `top` 보고서도 있습니다. `python yt_stats.py retention --help`처럼 하위 명령의 도움말에서 옵션을 볼 수 있습니다. 표와 JSON의 일부 열 이름과 오류 문구는 한국어입니다.

## 한계

- Google OAuth에서 선택한 채널을 조회합니다. 조회 기간은 미국 태평양 시간 기준이며 기본값은 어제까지 28일입니다. 지표 반영이 늦거나 일부 행과 필드가 비어 있을 수 있습니다.
- 시청 유지율은 기본적으로 자연 유입만 조회합니다. `--audience all`은 광고 시청을 포함하고, `--raw`는 API의 유지율 지점을 그대로 출력합니다. 영상 길이를 확인하면 초 단위 열을 추가합니다.
- API 요청 한도, 권한, 지표 조합 제한이 적용됩니다. `reach`는 썸네일 노출수와 클릭률을 요청합니다. API에서 거부하면 YouTube Studio에서 확인합니다. `sources`, `top` 등 상세 보고서는 최대 행 수가 정해져 있습니다.
- API 오류는 종료 코드 1로 나타납니다. 보조 요청에 실패하면 일부 결과만 출력될 수 있으므로 `--json`을 자동 처리할 때 종료 코드도 확인합니다.

## 오프라인 테스트

```sh
python -B -m unittest discover -s tests -v
```

테스트는 가짜 API 응답을 사용하며 위 Python 패키지가 필요합니다.

MIT 라이선스입니다. [LICENSE](LICENSE)를 참고하세요.
