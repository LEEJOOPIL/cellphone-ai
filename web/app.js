const $ = (id) => document.getElementById(id);
const LABELS = { recording: "말하는 중", processing: "글로 바꾸는 중", failed: "실패" };
const RECONNECT_DELAY = 1500;
const REPLY_TIMEOUT = 3000;
// 두 번 눌리거나 버튼의 뜻이 바뀌는 순간에 눌려 반대로 동작하지 않게 한다.
const TAP_GUARD = 600;

let socket = null;
let state = { calling: false, segments: [] };
let noticeTimer = 0;
let replyTimer = 0;
let guardedUntil = 0;
let listGuardedUntil = 0;

const connected = () => socket?.readyState === WebSocket.OPEN;
const recording = () => state.segments.find((segment) => segment.state === "recording");

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.onmessage = ({ data }) => {
    clearTimeout(replyTimer);
    const message = JSON.parse(data);
    if (message.type === "error") return notify(message.message);
    const before = state;
    state = message;
    if (Boolean(recording()) !== before.segments.some((segment) => segment.state === "recording")) guard();
    if (before.segments.some((old) => state.segments.find(({ id }) => id === old.id)?.state !== old.state)) guardList();
    announce(before);
    render();
  };
  socket.onclose = () => {
    clearTimeout(replyTimer);
    render();
    setTimeout(connect, RECONNECT_DELAY);
  };
}

function send(cmd, id) {
  if (!connected()) return notify("서버와 연결이 끊겼습니다.");
  socket.send(JSON.stringify({ cmd, id }));
  clearTimeout(replyTimer);
  replyTimer = setTimeout(() => notify("서버가 응답하지 않습니다. 연결을 확인하세요."), REPLY_TIMEOUT);
}

function guard() {
  guardedUntil = performance.now() + TAP_GUARD;
}

// 항목이 지워지거나 바뀌면 다른 버튼이 손가락 밑으로 옮겨 온다.
function guardList() {
  listGuardedUntil = performance.now() + TAP_GUARD;
}

// 화면을 보지 않아도 결과를 알 수 있게 화면 낭독기에 읽어 준다.
function announce(before) {
  for (const segment of state.segments) {
    const old = before.segments.find(({ id }) => id === segment.id);
    if (!old || old.state === segment.state) continue;
    if (segment.state === "done") $("announce").textContent = segment.error || segment.text;
    if (segment.state === "failed") $("announce").textContent = `실패. ${segment.error}`;
  }
}

function notify(text) {
  $("notice").textContent = text;
  $("notice").hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $("notice").hidden = true; }, 4000);
}

function render() {
  const live = recording();
  $("status").textContent = !connected() ? "서버에 연결하는 중" : state.calling ? "통화 연결됨" : "통화를 기다리는 중";
  $("status").classList.toggle("on", connected() && state.calling);
  $("main").disabled = !connected() || !(state.calling || live);
  $("main").classList.toggle("live", Boolean(live));
  $("cancel").hidden = !live;
  $("cancel").disabled = !connected();
  $("empty").hidden = state.segments.length > 0;
  renderTime();
  renderList();
}

function renderTime() {
  const live = recording();
  $("label").textContent = live ? "끝내기" : "말하기 시작";
  $("time").textContent = "";
  if (!live) return;
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - live.startedAt));
  $("time").textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// 바뀐 항목만 고쳐야 누르던 버튼의 포커스와 선택한 글이 유지된다.
function renderList() {
  const list = $("list");
  const scroller = list.parentElement;
  const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
  const ids = new Set(state.segments.map((segment) => segment.id));
  for (const item of [...list.children]) if (!ids.has(item.dataset.id)) item.remove();

  let added = false;
  for (const segment of state.segments) {
    let item = list.querySelector(`[data-id="${segment.id}"]`);
    if (!item) {
      item = $("item").content.firstElementChild.cloneNode(true);
      item.dataset.id = segment.id;
      const started = new Date(segment.startedAt * 1000);
      item.querySelector("time").textContent = started.toLocaleTimeString("ko-KR", { hour: "numeric", minute: "2-digit" });
      list.append(item);
      added = true;
    }
    const text = segment.state === "failed" ? segment.error : segment.text;
    item.className = segment.state;
    item.querySelector(".state").textContent = segment.state === "done" ? segment.error : LABELS[segment.state];
    if (item.querySelector(".text").textContent !== text) item.querySelector(".text").textContent = text;
    const done = segment.state === "done";
    const show = { copy: done, share: done && Boolean(navigator.share), retry: segment.canRetry, cancel: segment.state !== "recording" };
    for (const button of item.querySelectorAll("button")) button.hidden = !show[button.dataset.action];
  }
  if (added || atBottom) scroller.scrollTop = scroller.scrollHeight;
}

$("main").addEventListener("click", () => {
  if (performance.now() < guardedUntil) return;
  guard();
  const live = recording();
  if (live) send("finish", live.id);
  else send("start");
});
$("cancel").addEventListener("click", () => {
  const live = recording();
  if (live) send("cancel", live.id);
});

$("list").addEventListener("click", async ({ target }) => {
  const button = target.closest("button");
  if (!button || performance.now() < listGuardedUntil) return;
  const { id } = button.closest("li").dataset;
  const text = state.segments.find((segment) => segment.id === id)?.text;
  switch (button.dataset.action) {
    case "copy":
      try {
        await navigator.clipboard.writeText(text);
        button.textContent = "복사됨";
        setTimeout(() => { button.textContent = "복사"; }, 1500);
      } catch {
        notify("복사하지 못했습니다. 글을 길게 눌러 복사하세요.");
      }
      break;
    case "share":
      try {
        await navigator.share({ text });
      } catch (error) {
        if (error.name !== "AbortError") notify("공유하지 못했습니다.");
      }
      break;
    default:
      guardList();
      send(button.dataset.action, id);
  }
});

setInterval(renderTime, 250);
connect();
