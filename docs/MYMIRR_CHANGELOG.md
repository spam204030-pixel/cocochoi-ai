# MY MIRR 변경 기록

## 2026-11-30 — 작업 M0-1 전용 DB · 실행 명령 · 기본 화면

**만든 것**
- 실행 명령 `uv run mymirr` → http://localhost:8100 (기존 `uv run factory` 8000번은 그대로)
- 전용 DB `storage/mymirr/mymirr.db`에 표 4개를 만든다: blog_posts, post_images, videos, video_scenes
  - 껐다 켜도 데이터는 유지된다. 표를 지우는 되돌리기는 막아 두었다.
- 전용 폴더 `storage/mymirr/` (images, audio, videos, tmp, logs)
- 기본 화면: 저장 폴더, DB, FFmpeg, 내 블로그 아이디 설정 상태 표시 / `/api/health`
- 설정 추가(`.env`): `MYMIRR_PORT`(기본 8100), `MY_BLOG_IDS`(내 블로그 아이디)

**재사용한 기존 코드 (수정 없음)**
- `app/core/settings.py`(설정 상속), `app/core/db.py`(SQLite 연결 방식), `app/core/errors.py`, `app/core/logging.py`
- `app/media/probe.py`(FFmpeg 확인), factory 오류 화면 `error.html`

**설계서와 다르게 정한 것**
- 대표 조건 1에 따라 DB를 분리했다. 사진은 factory `assets` 표 대신 `post_images`에 저장한다(설계서 v1.1).

**기존 코드에서 바꾼 것**
- `pyproject.toml`: 실행 명령 `mymirr` 한 줄 추가
- `CLAUDE.md`: MY MIRR 개발 규칙과 규칙 9(블로그 가져오기) 추가
- `.env.example`: MY MIRR 설정 2개 추가
