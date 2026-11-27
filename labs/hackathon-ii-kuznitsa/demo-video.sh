#!/usr/bin/env bash
# Recorded video tour of the jury stand: chat answer, cited source, clarify junction,
# search, corpus, document, quality desk. Replays the manual walkthrough hands-free,
# but like a person: the question is typed word by word, the cursor glides to
# each control before clicking, pages scroll in steps, and the camera lingers
# on answers and sources instead of jumping to the next page.
#
#   bash labs/hackathon-ii-kuznitsa/demo-video.sh                 # needs a running demo.sh stand
#   bash labs/hackathon-ii-kuznitsa/demo-video.sh --out tour.mp4  # custom output path
#
# Requires ffmpeg and agent-browser; the web stand must already be seeded
# (`bash labs/hackathon-ii-kuznitsa/demo.sh`). The .mp4 is an artifact, not a repo
# file: it stays out of git (see .gitignore), share it with the jury directly.
set -uo pipefail

WEB_PORT=${WEB_PORT:-5173}
API_PORT=${API_PORT:-8000}
STATE_DIR=${STATE_DIR:-/tmp/ocrrag-kuznitsa-demo}
OUT=${OUT:-/tmp/kuznitsa-demo-tour.mp4}
WAIT=${WAIT:-14}       # seconds for the stub to answer and pages to settle
TYPE_DELAY=${TYPE_DELAY:-0.16} # pause between "typed" words
SUBS=1                 # burn scene captions into the take (allowed: subtitles)
STAMP_FILE=/tmp/demovideo-stamps.txt # scene markers for the caption track

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT=$2; shift 2 ;;
    --web-port) WEB_PORT=$2; shift 2 ;;
    --api-port) API_PORT=$2; shift 2 ;;
    --state-dir) STATE_DIR=$2; shift 2 ;;
    --wait) WAIT=$2; shift 2 ;;
    --no-subs) SUBS=0; shift ;;
    -h | --help) sed -n '2,12p' "$0"; exit 0 ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

command -v ffmpeg >/dev/null || { echo "need ffmpeg: sudo apt install ffmpeg" >&2; exit 1; }
command -v agent-browser >/dev/null || { echo "need agent-browser on PATH" >&2; exit 1; }
if ! curl -fsS -m 2 "http://127.0.0.1:$WEB_PORT/" >/dev/null; then
  echo "web is not up on :$WEB_PORT: start bash labs/hackathon-ii-kuznitsa/demo.sh first" >&2
  exit 1
fi

SID=$(agent-browser session id --scope worktree --prefix demovideo 2>/dev/null | sed 's/^SESSION=//')
export AGENT_BROWSER_SESSION="$SID"
BASE="http://127.0.0.1:$WEB_PORT"
SNAP_FILE=/tmp/demovideo-snap.txt
CUR_X=640 CUR_Y=400 # tracked cursor position, so glides start where the eye left it

# Scene markers for the caption track: seconds since the take started plus the
# on-screen caption. The SRT is generated from these after the recording stops,
# so the titles always match the actual take, not the script's estimate.
REC_START=0
mark() { # <caption>: log the moment this caption goes on screen
  if [ "$SUBS" -eq 1 ]; then
    printf '%s %s\n' "$(date +%s.%N)" "$*" >>"$STAMP_FILE"
  fi
}

# Snapshot the current page, retrying through re-renders: a snapshot taken
# mid-hydration can miss elements that exist a second later.
snap() {
  local tries=0
  while [ $tries -lt 15 ]; do
    if agent-browser snapshot -i >"$SNAP_FILE" 2>/dev/null && grep -q "\[ref=e" "$SNAP_FILE"; then
      return 0
    fi
    sleep 1
    tries=$((tries + 1))
  done
  echo "no snapshot with refs after 15s" >&2
  return 1
}

# Element center in viewport pixels. Spec: field:<aria-label>, button:<aria-or-text>,
# link:<text-fragment>. Retries: the element may still be rendering.
el_center() {
  local spec=$1 kind=${1%%:*} name=${1#*:} tries=0 xy
  name=${name//\\/\\\\}
  name=${name//\"/\\\"}
  while [ $tries -lt 15 ]; do
    xy=$(agent-browser eval --json "(() => {
  const nm = \"$name\", kd = \"$kind\";
  let el = null;
  if (kd === 'field') el = [...document.querySelectorAll('textarea, input')].find(e => (e.getAttribute('aria-label') || '') === nm || (e.placeholder || '').includes(nm));
  if (kd === 'field' && !el) { const lab = [...document.querySelectorAll('label')].find(l => (l.textContent || '').includes(nm)); if (lab) el = lab.control || null; }
  if (kd === 'button') el = [...document.querySelectorAll('button')].find(b => (b.getAttribute('aria-label') || '') === nm || b.textContent.trim().includes(nm));
  if (kd === 'link') el = [...document.querySelectorAll('a')].find(a => a.textContent.includes(nm));
  if (!el) return null;
  const r = el.getBoundingClientRect();
  if (r.width === 0 && r.height === 0) return null;
  return [Math.round(r.left + r.width / 2), Math.round(r.top + Math.min(r.height, 500) / 2)];
})()" 2>/dev/null | python3 -c 'import json, sys
try:
    r = json.load(sys.stdin).get("data", {}).get("result")
    print(f"{r[0]} {r[1]}" if r else "")
except Exception:
    print("")')
    if [ -n "$xy" ]; then
      echo "$xy"
      return 0
    fi
    sleep 1
    tries=$((tries + 1))
  done
  echo "element not found: $spec" >&2
  return 1
}

# Glide the cursor in steps: at 30 fps steps render as motion, a teleport as a cut.
glide() {
  local tx=$1 ty=$2 steps=${3:-7} i fx fy
  for ((i = 1; i <= steps; i++)); do
    fx=$((CUR_X + (tx - CUR_X) * i / steps))
    fy=$((CUR_Y + (ty - CUR_Y) * i / steps))
    agent-browser mouse move $fx $fy >/dev/null 2>&1
    sleep 0.05
  done
  CUR_X=$tx
  CUR_Y=$ty
}

human_click() { # <spec> [dwell-secs]: look at the control, then press it
  local xy x y
  xy=$(el_center "$1") || return 1
  read -r x y <<<"$xy"
  glide "$x" "$y"
  sleep "${2:-0.4}"
  agent-browser mouse down >/dev/null 2>&1
  sleep 0.08
  agent-browser mouse up >/dev/null 2>&1
  sleep 0.6
}

human_type() { # <text>: word by word, with a breath at punctuation; long tokens in chunks
  local text=$1 w chunk i
  for w in $text; do
    if [ ${#w} -gt 12 ]; then
      for ((i = 0; i < ${#w}; i += 6)); do
        agent-browser keyboard type "${w:$i:6}" >/dev/null 2>&1
        sleep 0.07
      done
      agent-browser keyboard type " " >/dev/null 2>&1
    else
      agent-browser keyboard type "$w " >/dev/null 2>&1
    fi
    sleep "$TYPE_DELAY"
    case "$w" in
      *, | *. | *\? | *: ) sleep 0.25 ;;
    esac
  done
}

smooth_scroll() { # <total-px>: stepped scroll renders as motion, one jump as a cut
  local total=$1 step=140 done_px=0 d
  while [ $done_px -lt "$total" ]; do
    d=$((total - done_px))
    [ $d -gt $step ] && d=$step
    agent-browser eval --json "(window.scrollBy(0, $d), window.scrollY)" >/dev/null 2>&1
    sleep 0.08
    done_px=$((done_px + d))
  done
}

# The journal is the truth and a reload re-reads it: if the live turn stalls on
# screen (a stale «Ответ не получен» over an answer that already landed), one
# reload renders the dialogue clean instead of filming the glitch. Aborts when the
# notice survives the reload, so a broken take never ships silently.
settle_chat() {
  local has
  has=$(stuck_notice)
  if [ "$has" = "stuck" ]; then
    echo "[video] stale notice on screen, reloading the journal view ..."
    agent-browser eval --json "(window.location.reload(), 'ok')" >/dev/null 2>&1
    sleep 6
    smooth_scroll 400
    sleep 1
    if [ "$(stuck_notice)" = "stuck" ]; then
      echo "[video] notice survived the reload, aborting the take" >&2
      agent-browser record stop >/dev/null 2>&1
      exit 1
    fi
  fi
}

stuck_notice() {
  agent-browser eval --json "(document.body.innerText.includes('Ответ не получен') ? 'stuck' : 'ok')" 2>/dev/null |
    python3 -c 'import json,sys; print(json.load(sys.stdin).get("data",{}).get("result",""))'
}

# Drift across the answer column the way eyes do, then settle on the sources.
read_beat() {
  glide 500 350 5
  sleep 1.2
  smooth_scroll 350
  sleep 0.8
  glide 780 430 5
  sleep 1.5
}

# Prove the citations are real: open the first source row, read the excerpt the
# answer was built from in the dock beside the dialogue, then put it away.
cite_open() {
  agent-browser eval --json "(() => { const el = document.querySelector('button[data-citation-key]'); if (el) { el.scrollIntoView({ block: 'center' }); return 'ok'; } return null; })()" >/dev/null 2>&1
  sleep 1
  local xy x y
  xy=$(agent-browser eval --json "(() => {
    const el = document.querySelector('button[data-citation-key]');
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return null;
    return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
  })()" 2>/dev/null | python3 -c 'import json, sys
try:
    r = json.load(sys.stdin).get("data", {}).get("result")
    print(f"{r[0]} {r[1]}" if r else "")
except Exception:
    print("")')
  [ -n "$xy" ] || { echo "no citation row on screen" >&2; return 1; }
  read -r x y <<<"$xy"
  glide "$x" "$y"
  sleep 0.4
  agent-browser mouse down >/dev/null 2>&1
  sleep 0.08
  agent-browser mouse up >/dev/null 2>&1
  sleep 2
  # The dock opens beside the dialogue: read the excerpt, then put it away.
  glide 1050 400 6
  sleep 3
  human_click "button:Закрыть источник" 0.4
  sleep 1
}

chat_ask() { # <question>: type it, send it, read the answer down to the sources
  human_click "field:Вопрос" 0.5 || return 1
  human_type "$1"
  sleep 0.5
  human_click "button:Спросить" 0.3 || return 1
  sleep "$WAIT"
  settle_chat
  read_beat
  smooth_scroll 500
  sleep 1
}

echo "[video] session $SID, auth check ..."
agent-browser open "$BASE/" --args "--no-sandbox" >/dev/null
agent-browser set viewport 1280 800 >/dev/null
sleep 2

snap
if grep -q "Ключ доступа" "$SNAP_FILE"; then
  token=$(awk 'NF && $1 !~ /^#/ {print $1; exit}' "$STATE_DIR/tokens.txt")
  [ -n "$token" ] || { echo "token screen but $STATE_DIR/tokens.txt is empty" >&2; exit 1; }
  human_click "field:Ключ доступа" 0.4
  human_type "$token"
  human_click "button:Войти по ключу" 0.3
  sleep 3
fi

echo "[video] recording to $OUT ..."
: >"$STAMP_FILE"
agent-browser record start "$OUT" --cursor
REC_START=$(date +%s.%N)
sleep 2 # establishing shot of the empty chat

echo "[video] 1/6 direct answer, and the source it stands on"
mark "1 · Прямой ответ с цитатами в текст"
chat_ask "Кто проводит первичный скоринг возможной сделки на этапе пресейла в технических дирекциях?"
mark "Клик по источнику — проверяемый фрагмент"
cite_open

echo "[video] 2/6 clarify junction, second turn"
mark "2 · Уточнение и точный ответ"
agent-browser open "$BASE/" >/dev/null
sleep 3
chat_ask "Кто назначает руководителя проекта на этапе реализации?"
human_click "button:Проектная деятельность Дирекции ИБ" 0.6
sleep "$WAIT"
settle_chat
read_beat
smooth_scroll 500
sleep 1

echo "[video] 3/6 search"
mark "3 · Поиск по корпусу"
agent-browser open "$BASE/search" >/dev/null
sleep 4
human_click "field:Что найти" 0.5
human_type "суточные командировка ОАЭ"
sleep 0.5
human_click "button:Найти" 0.3
sleep 6
glide 500 330 5
sleep 1
smooth_scroll 450
sleep 1.5

echo "[video] 4/6 corpus"
mark "4 · Корпус регламентов"
agent-browser open "$BASE/corpus" >/dev/null
sleep 5
smooth_scroll 260
sleep 1.2
glide 640 420 5
sleep 1
smooth_scroll 260
sleep 1.5

echo "[video] 5/6 document"
mark "5 · Чтение документа"
# Doc ids are content hashes, so resolve one from the running stand instead of pinning it:
# a reseed keeps the tour working.
DOC_ID=$(curl -fsS -m 10 -H "Authorization: Bearer $(awk 'NF && $1 !~ /^#/ {print $1; exit}' "$STATE_DIR/tokens.txt" 2>/dev/null)" "http://127.0.0.1:$API_PORT/v1/documents?limit=100" 2>/dev/null |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["documents"][0]["document_id"])' 2>/dev/null || true)
[ -n "${DOC_ID:-}" ] || DOC_ID="be8a863862767683"
agent-browser open "$BASE/corpus/$DOC_ID" >/dev/null
sleep 6
smooth_scroll 550
sleep 1.5
glide 500 380 5
sleep 1.2
smooth_scroll 350
sleep 1.5

echo "[video] 6/6 quality desk"
mark "6 · Служба качества: обращение и база знаний"
agent-browser open "$BASE/quality" >/dev/null
sleep 5
smooth_scroll 320
sleep 1.2
# The queue alone is a list; the ticket is the story: open the first row and linger on
# the inspector, then unfold the drafted letter and peek at the published knowledge.
human_click "button:№СК" 0.6
sleep 5
glide 620 400 6
sleep 2
human_click "button:Показать письмо" 0.6
sleep 2
glide 500 520 5
sleep 2.5
human_click "button:В базе знаний" 0.6
sleep 4
glide 640 420 5
sleep 2
human_click "button:Ожидают" 0.5
sleep 3

agent-browser record stop
agent-browser close >/dev/null 2>&1
rm -f "$SNAP_FILE" /tmp/kuznitsa-demo-tour-test.mp4

# Captions are allowed on top of the single take (no re-cutting: the video is
# untouched, only a title track is rendered over it). Each marker holds the screen
# until the next one; the file doubles as an uploadable soft-sub track.
if [ "$SUBS" -eq 1 ] && [ -s "$STAMP_FILE" ]; then
  SRT="${OUT%.mp4}.srt"
  DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT" 2>/dev/null || echo 0)
  REC_START=${REC_START:-0}
  python3 - "$STAMP_FILE" "$SRT" "$DUR" "$REC_START" <<'EOF'
import sys
from datetime import timedelta
def ts(sec: float) -> str:
    if sec < 0:
        sec = 0
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
marks = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.rstrip("\n")
    if not line:
        continue
    epoch, _, caption = line.partition(" ")
    try:
        marks.append((float(epoch), caption.strip()))
    except ValueError:
        continue
dur = float(sys.argv[3] or 0)
start = float(sys.argv[4] or 0)
with open(sys.argv[2], "w", encoding="utf-8") as out:
    for i, (epoch, caption) in enumerate(marks):
        s = epoch - start
        e = (marks[i + 1][0] - start - 0.3) if i + 1 < len(marks) else (dur - 1.0)
        if e <= s + 0.5 or not caption:
            continue
        out.write(f"{i + 1}\n{ts(s)} --> {ts(e)}\n{caption}\n\n")
print(f"[video] captions: {sys.argv[2]}")
EOF
  if [ -s "$SRT" ]; then
    TMP_OUT="${OUT%.mp4}.captioned.mp4"
    if ffmpeg -y -v error -i "$OUT" -vf "subtitles='$SRT':force_style='FontName=DejaVu Sans,FontSize=14,PrimaryColour=&H00FFFFFF,BackColour=&HAA000000,BorderStyle=1,Outline=1,Shadow=0,Alignment=2,MarginV=26'" -c:v libx264 -preset veryfast -crf 21 -c:a copy "$TMP_OUT"; then
      mv "$TMP_OUT" "$OUT"
      echo "[video] captions burned into $OUT"
    else
      echo "[video] caption burn failed, keeping the take without titles" >&2
      rm -f "$TMP_OUT"
    fi
  fi
fi
ls -la "$OUT"
echo "[video] done: $OUT (artifact, do not commit)"
