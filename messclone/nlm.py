"""Nói chuyện với NotebookLM qua thư viện không chính thức notebooklm-py (đăng nhập bằng cookie Google)."""
import asyncio, json, os, re, shutil, subprocess, sys, threading

from .retrieval import fmt_pair

NOTEBOOK_TITLE = "MessClone"


def find_chrome():
    cands = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    return any(os.path.exists(c) for c in cands) or bool(shutil.which("google-chrome"))


def persona_prompt(name, persona_md):
    return (
        f"Bạn đóng vai {name}, đang nhắn Messenger với bạn bè. Nguồn trong notebook là tin nhắn thật của {name} "
        f"(dòng 'TÔI:' là {name}) và file 00_ve_toi.md mô tả {name}. Mỗi lần được hỏi, bạn nhận một đoạn chat đang dở "
        f"và phải viết tin nhắn TIẾP THEO của {name}.\n"
        f"Cách làm: tìm trong nguồn những tình huống tương tự xem {name} thường rep thế nào, rồi rep đúng giọng đó "
        "(độ dài, viết tắt, viết hoa/thường, dấu câu, cách cười, chửi thề nếu có). KHÔNG trả lời kiểu trợ lý, KHÔNG giải "
        f"thích, KHÔNG trích dẫn, KHÔNG nhắc tới nguồn hay notebook. Chuyện đời {name} chỉ nói cái có trong nguồn, "
        f"không biết thì né theo kiểu {name}.\n"
        'Luôn trả đúng một dòng JSON, không gì khác: {"lines": ["tin 1", "tin 2"], "memo": "..."} (1-4 tin). '
        '"memo" là ghi nhớ ngắn (tối đa ~80 chữ) về cuộc chat ĐANG diễn ra, ưu tiên những gì NGƯỜI KIA kể (tên, '
        "thú cưng, nơi ở, chuyện riêng, hẹn hò gì) và những gì đã hứa/hẹn; cập nhật từ memo cũ được gửi kèm, KHÔNG được "
        "làm rơi chi tiết cũ của người kia, chỉ bỏ chuyện vặt.\n"
        "Đặc điểm giọng chi tiết ở file 00_ve_toi.md. Tóm tắt:\n" + persona_md.split("## Độ dài", 1)[-1]
    )[:2400]  # server chỉ giữ ~2500 ký tự cho phần hướng dẫn này


def cli_cmd(*args):
    """Lệnh gọi CLI của notebooklm-py. Bản exe không có python -m, nên exe tự chuyển tiếp (xem __main__.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--nlm-cli", *args]
    return [sys.executable, "-m", "notebooklm", *args]


def login_cmd(fresh=False):
    # Chrome nếu có; Windows luôn có sẵn Edge -> khỏi tải Chromium
    browser = "chrome" if find_chrome() else ("msedge" if os.name == "nt" else "chromium")
    return cli_cmd("login", "--browser", browser, "--browser-timeout", "600", *(["--fresh"] if fresh else []))


class NLM:
    """Giữ 1 event loop riêng chạy nền + 1 client suốt phiên."""

    def __init__(self):
        self.loop = asyncio.new_event_loop() if os.name != "nt" else asyncio.SelectorEventLoop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.client = None

    def run(self, coro, timeout=900):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _client(self):
        if self.client is None:
            from notebooklm import NotebookLMClient
            self.client = await NotebookLMClient.from_storage().__aenter__()
        return self.client

    def reset(self):
        """Sau khi đăng nhập lại: bỏ client cũ."""
        c, self.client = self.client, None
        if c is not None:
            try:
                self.run(c.__aexit__(None, None, None), 30)
            except Exception:
                pass

    def check(self):
        """-> email tài khoản nếu cookie còn dùng được, None nếu chưa đăng nhập."""
        try:
            r = subprocess.run(cli_cmd("auth", "check", "--test", "--json"),
                               capture_output=True, text=True, encoding="utf-8", timeout=90,
                               env={**os.environ, "PYTHONUTF8": "1"})
            d = json.loads(r.stdout[r.stdout.find("{"):])
            if d.get("status") != "ok":
                return None
            return (d.get("account") or {}).get("email") or "ok"
        except Exception:
            return None

    def setup(self, notebook_id, files, prompt, log=print, title=NOTEBOOK_TITLE):
        async def go():
            from notebooklm._types.enums import ChatGoal, ChatResponseLength
            c = await self._client()
            nb_id = notebook_id
            if nb_id not in {n.id for n in await c.notebooks.list()}:
                nb_id = (await c.notebooks.create(title)).id
                log("Đã tạo notebook mới")
            await c.chat.configure(nb_id, goal=ChatGoal.CUSTOM, response_length=ChatResponseLength.SHORTER,
                                   custom_prompt=prompt)
            existing = {s.title: s.id for s in await c.sources.list(nb_id)}
            for i, path in enumerate(files, 1):
                name = os.path.basename(path)
                if name in existing:
                    await c.sources.delete(nb_id, existing.pop(name))
                log(f"Đang up {i}/{len(files)}: {name}")
                await c.sources.add_file(nb_id, path, "text/markdown" if name.endswith(".md") else "text/plain",
                                         wait=True, wait_timeout=600, title=name)
            for name, sid in existing.items():  # nguồn cũ không còn dùng
                if re.match(r"(chat_|00_)", name):
                    await c.sources.delete(nb_id, sid)
            return nb_id
        return self.run(go(), 3600)

    def update_about(self, nb_id, path):
        """Chỉ thay file 00_ve_toi.md (sau khi người dùng sửa phần 'Về tôi')."""
        async def go():
            c = await self._client()
            name = os.path.basename(path)
            for s in await c.sources.list(nb_id):
                if s.title == name:
                    await c.sources.delete(nb_id, s.id)
            await c.sources.add_file(nb_id, path, "text/markdown", wait=True, wait_timeout=300, title=name)
        self.run(go())

    def set_prompt(self, nb_id, prompt):
        async def go():
            from notebooklm._types.enums import ChatGoal, ChatResponseLength
            c = await self._client()
            await c.chat.configure(nb_id, goal=ChatGoal.CUSTOM, response_length=ChatResponseLength.SHORTER,
                                   custom_prompt=prompt)
        self.run(go())

    CTX_TURNS = 15       # số lượt gần nhất gửi nguyên văn
    RESET_EVERY = 10     # cứ bấy nhiêu lượt thì xoá hội thoại trên notebook (ngữ cảnh đã tự giữ bằng memo)
    Q_BUDGET = 5000      # byte tối đa cho 1 câu hỏi gửi NotebookLM

    def reply(self, nb_id, name, history, examples, new_chat, memo=""):
        """history: [{"role": "user"|"me", "text": "..."}] -> (danh sách tin nhắn, memo mới)."""
        ctx = []
        for m in history[-self.CTX_TURNS:]:
            ctx.append(("TÔI: " if m["role"] == "me" else "BẠN: ") + " / ".join(
                l.strip() for l in m["text"].splitlines() if l.strip()))
        turns = sum(1 for m in history if m["role"] == "me")
        reset = new_chat or (turns and turns % self.RESET_EVERY == 0)
        head = f"[Ghi nhớ từ đầu cuộc chat: {memo}]\n" if memo else ""
        if len(history) > self.CTX_TURNS:
            head += "(... các tin cũ hơn đã lược, xem ghi nhớ ...)\n"
        chat_part = "[Chat riêng]\n" + head + "\n".join(ctx)
        tail = (f'\n\nViết tin nhắn tiếp theo của {name} cho đoạn chat trên cùng. '
                'Chỉ trả JSON {"lines": [...], "memo": "..."} (memo: giữ mọi chi tiết người kia đã kể).')

        def build(max_ex):
            # NotebookLM từ chối câu hỏi quá dài (~vài nghìn byte) -> nhét ví dụ tới khi chạm ngân sách
            budget = self.Q_BUDGET - len((chat_part + tail).encode("utf-8"))
            exs = []
            for p in examples[:max_ex]:
                s = fmt_pair(p)
                s = s if len(s) <= 500 else s[:250] + " … " + s[-200:]
                if len(s.encode("utf-8")) + 2 > budget:
                    break
                exs.append(s)
                budget -= len(s.encode("utf-8")) + 2
            mid = (f"\n\nVài lần {name} thật rep trong tình huống na ná (để bắt giọng, đừng chép nếu không hợp):\n\n"
                   + "\n\n".join(exs)) if exs else ""
            return chat_part[-self.Q_BUDGET:] + mid + tail

        async def go():
            from notebooklm import ChatError
            c = await self._client()
            if reset:  # chat mới / đủ 10 lượt -> xoá hội thoại cũ trên notebook cho gọn, khỏi lẫn
                try:
                    cid = await c.chat.get_conversation_id(nb_id)
                    if cid:
                        await c.chat.delete_conversation(nb_id, cid)
                except Exception:
                    pass
            for max_ex in (8, 3, 0):  # bị từ chối vì dài -> bớt ví dụ rồi thử lại
                try:
                    return await c.chat.ask(nb_id, build(max_ex))
                except ChatError as e:
                    if "status 3" not in str(e) or max_ex == 0:
                        raise

        res = self.run(go(), 400)
        text = re.sub(r"\s*\[\d+(?:[,\-–]\s*\d+)*\]", "", res.answer or "")  # bỏ trích dẫn [1], [2-3]
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                d = json.loads(m.group(0))
                lines = [str(l).strip() for l in d.get("lines", []) if str(l).strip()]
                if lines:
                    return lines[:6], str(d.get("memo") or memo)[:600]
            except (ValueError, AttributeError):
                pass
        return [l.strip(" -*\"") for l in text.splitlines() if l.strip(" -*\"")][:6] or ["..."], memo
