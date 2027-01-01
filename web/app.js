const $ = (id) => document.getElementById(id);
const LABELS = { recording: "말하는 중", processing: "글로 바꾸는 중", failed: "실패", done: "" };
const RECONNECT_DELAY = 1500;

let socket = null;
let state = { calling: false, segments: [] };
let noticeTimer = 0;

const connected = () => socket?.readyState === WebSocket.OPEN;
const recording = () => state.segments.find((segment) => segment.state === "recording");

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.type === "error") return notify(message.message);
    state = message;
    render();
  };
  socket.onclose = () => {
    render();
    setTimeout(connect, RECONNECT_DELAY);
  };
}

function send(cmd, id) {
  if (!connected()) return notify("서버와 연결이 끊겼습니다.");
  socket.send(JSON.stringify({ cmd, id }));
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
  if (!live) {
    $("main").textContent = "말하기 시작";
    return;
  }
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - live.startedAt));
  $("main").textContent = `끝내기 ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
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
    item.querySelector(".state").textContent = LABELS[segment.state];
    if (item.querySelector(".text").textContent !== text) item.querySelector(".text").textContent = text;
    const done = segment.state === "done";
    const show = { copy: done, share: done && Boolean(navigator.share), retry: segment.canRetry, cancel: segment.state !== "recording" };
    for (const button of item.querySelectorAll("button")) button.hidden = !show[button.dataset.action];
  }
  if (added || atBottom) scroller.scrollTop = scroller.scrollHeight;
}

$("main").addEventListener("click", () => send(recording() ? "finish" : "start"));
$("cancel").addEventListener("click", () => {
  const live = recording();
  if (live) send("cancel", live.id);
});

$("list").addEventListener("click", async ({ target }) => {
  const button = target.closest("button");
  if (!button) return;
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
      send(button.dataset.action, id);
  }
});

setInterval(renderTime, 250);
connect();
