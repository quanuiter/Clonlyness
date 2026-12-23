"""Nói chuyện với NotebookLM qua thư viện không chính thức notebooklm-py (đăng nhập bằng cookie Google)."""
import asyncio, hashlib, json, os, re, shutil, subprocess, sys, threading

from .retrieval import fmt_pair

NOTEBOOK_TITLE = "MessClone"


def find_chrome():
    cands = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    return any(os.path.exists(c) for c in cands) or bool(shutil.which("google-chrome"))


def persona_prompt(name, persona_md, partner=None, behavior=None, stats=None):
    """Hướng dẫn cài vào notebook. Phần chung giữ tối thiểu; con số (độ dài, số tin, xưng hô, người đang nhắn)
    lấy từ data của đúng người đó, để các bản sao không cùng một giọng 'AI'."""
    behavior, stats = behavior or {}, stats or {}
    lpt = {int(k): v for k, v in (behavior.get("lines_per_turn") or {}).items()}
    typical = max(lpt, key=lpt.get) if lpt else 1
    acc, p90 = 0, 3
    for k in sorted(lpt):
        acc += lpt[k]
        if acc >= 0.9:
            p90 = k
            break
    wpl = (stats.get("words_per_line") or {}).get("mean")
    pr = stats.get("pronouns") or {}
    who = (f"Người đang nhắn là {partner} (trong nguồn là 'BẠN'): {name} đang chat riêng với đúng người này, giữ cách "
           f"hai người nói với nhau (xưng hô, biệt danh, chuyện chung). " if partner else
           f"{name} đang chat riêng với một người bạn. ")
    style = (f"Thói quen của {name}: mỗi lượt thường {typical} tin, ít khi quá {p90} tin"
             + (f", mỗi tin khoảng {wpl:.0f} chữ" if wpl else "")
             + (f"; hay xưng '{pr['self']}'" if pr.get("self") else "")
             + (f", gọi người kia '{pr['other']}'" if pr.get("other") else "") + ". ")
    return (
        f"Bạn đóng vai {name} nhắn Messenger. {who}Nguồn là tin nhắn thật của {name} (dòng 'TÔI:' là {name}), file "
        f"00_ve_toi.md, các file 01_ho_so_* (hồ sơ theo thời gian do AI tóm tắt: nếu mâu thuẫn thì tin nhắn gốc đúng hơn; "
        f"chỉ nhắc chuyện cũ khi đang nói tới). Mỗi lần được hỏi, bạn nhận một đoạn chat đang dở và viết tin nhắn TIẾP THEO của {name}.\n"
        f"Tìm trong nguồn tình huống giống vậy xem {name} rep thế nào rồi rep đúng như thế. {style}"
        "Không trả lời kiểu trợ lý, không giải thích, không trích dẫn, không nhắc tới nguồn hay notebook. "
        f"Chuyện đời {name} chỉ nói cái có trong nguồn; không biết thì né theo kiểu {name}.\n"
        'Luôn trả đúng một dòng JSON, không gì khác: {"lines": ["tin 1", "tin 2"], "react": null, "memo": "..."}. '
        '"react" là emoji thả vào tin người kia, hiếm khi dùng. "memo" là ghi nhớ ngắn (tối đa ~80 chữ) về cuộc chat '
        "đang diễn ra, ưu tiên những gì người kia kể và những gì đã hẹn; cập nhật từ memo cũ, không làm rơi chi tiết cũ.\n"
        "Đặc điểm giọng (rút từ data):\n" + persona_md.split("## Độ dài", 1)[-1]
    )[:2400]  # server chỉ giữ ~2500 ký tự cho phần hướng dẫn này


REPLY_KEYS = r'"(?:lines|react|reply_to|memo|ke)"\s*:'


def parse_reply(text):
    """Câu trả lời JSON của model -> dict, chịu được JSON hơi hỏng (xuống dòng thật, dư phẩy, ngoặc kép không escape,
    bị cắt cụt). None nếu không phải JSON."""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        for s in (m.group(0), re.sub(r",\s*([\]}])", r"\1", m.group(0))):
            try:
                d = json.loads(s, strict=False)
                if isinstance(d, dict):
                    return d
            except ValueError:
                pass
    m = re.search(r'"lines"\s*:\s*\[(.*)', text, re.S)
    if not m:
        return None
    unesc = lambda s: s.replace('\\n', "\n").replace('\\"', '"').replace("\\\\", "\\")
    # mảng lines kết thúc ở dấu ] đứng trước khoá kế tiếp / dấu } / hết câu
    body = re.split(r"\]\s*(?:,\s*(?=" + REPLY_KEYS + r")|\}|$)", m.group(1), maxsplit=1)[0]
    body = re.sub(r'^\s*"|"?\s*,?\s*$', "", body)
    d = {"lines": [unesc(x) for x in re.split(r'"\s*,\s*"', body)] if body.strip() else []}
    for k in ("react", "reply_to", "memo", "ke"):
        v = re.search(r'"' + k + r'"\s*:\s*"(.*?)"\s*(?:,\s*' + REPLY_KEYS + r"|\}|$)", text, re.S)
        if v:
            d[k] = unesc(v.group(1))
    return d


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
        self.restored = True   # lần viết hồ sơ gần nhất có cài lại được chế độ đóng vai không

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

    def setup(self, notebook_id, files, prompt, log=print, title=NOTEBOOK_TITLE, done=dict, on_created=None, on_file=None):
        """done() -> {tên file: mã nội dung} đã up xong những lần trước: file không đổi thì khỏi up lại."""
        async def go():
            from notebooklm._types.enums import ChatGoal, ChatResponseLength
            c = await self._client()
            nb_id = notebook_id
            if nb_id not in {n.id for n in await c.notebooks.list()}:
                nb_id = (await c.notebooks.create(title)).id
                if on_created:
                    on_created(nb_id)
                log("Đã tạo notebook mới")
            await c.chat.configure(nb_id, goal=ChatGoal.CUSTOM, response_length=ChatResponseLength.SHORTER,
                                   custom_prompt=prompt)
            existing, finished = {}, done()
            for s in await c.sources.list(nb_id):
                existing.setdefault(s.title or "", []).append(s.id)
            for i, path in enumerate(files, 1):
                name = os.path.basename(path)
                with open(path, "rb") as f:
                    digest = hashlib.sha1(f.read()).hexdigest()
                ids = existing.pop(name, [])
                if len(ids) == 1 and finished.get(name) == digest:
                    log(f"Đang up {i}/{len(files)}: {name} (không đổi, bỏ qua)")
                    continue
                finished.pop(name, None)
                for sid in ids:
                    await c.sources.delete(nb_id, sid)
                log(f"Đang up {i}/{len(files)}: {name}")
                await c.sources.add_file(nb_id, path, "text/markdown" if name.endswith(".md") else "text/plain",
                                         wait=True, wait_timeout=600, title=name)
                finished[name] = digest
                if on_file:
                    on_file()
            for name, ids in existing.items():  # nguồn cũ không còn dùng
                if re.match(r"(chat_|00_|01_ho_so|tmp_)", name):
                    finished.pop(name, None)
                    for sid in ids:
                        await c.sources.delete(nb_id, sid)
            return nb_id
        return self.run(go(), 3600)

    def delete_notebook(self, nb_id):
        async def go():
            c = await self._client()
            await c.notebooks.delete(nb_id)
        self.run(go(), 120)

    async def _drop_conv(self, c, nb_id):
        try:
            cid = await c.chat.get_conversation_id(nb_id)
            if cid:
                await c.chat.delete_conversation(nb_id, cid)
        except Exception:
            pass

    def ask_neutral(self, nb_id, questions, restore_prompt, log=print, temp_files=()):
        """Hỏi notebook ở chế độ thường (không đóng vai) để viết hồ sơ. questions: [(câu hỏi, lọc tên nguồn | None)].
        Mỗi câu chỉ cho đọc các nguồn khớp bộ lọc (vd đúng giai đoạn). Xong thì cài lại chế độ đóng vai."""
        async def go():
            from notebooklm import ChatError
            from notebooklm._types.enums import ChatGoal, ChatResponseLength
            c = await self._client()
            temp_ids = []
            out = []
            try:
                for i, path in enumerate(temp_files, 1):  # nguồn tạm (nhật ký) chỉ để viết hồ sơ, xoá ngay sau đó
                    log(f"Đang up nhật ký tạm {i}/{len(temp_files)}")
                    src = await c.sources.add_file(nb_id, path, "text/plain", wait=True, wait_timeout=600,
                                                   title=os.path.basename(path))
                    temp_ids.append(src.id)
                titles = {s.title: s.id for s in await c.sources.list(nb_id)}
                await c.chat.configure(nb_id, goal=ChatGoal.DEFAULT, response_length=ChatResponseLength.LONGER)
                for i, (q, want) in enumerate(questions, 1):
                    log(f"Đang viết phần {i}/{len(questions)}")
                    ids = [sid for t, sid in titles.items() if want and want(t)] or None
                    await self._drop_conv(c, nb_id)
                    try:
                        r = await c.chat.ask(nb_id, q, source_ids=ids)
                        out.append(re.sub(r"\s*\[\d+(?:[,\-–]\s*\d+)*\]", "", r.answer or "").strip())
                    except Exception as e:  # hết lượt / bị từ chối: dừng luôn, phần còn lại để lần sau viết tiếp
                        log(f"Dừng ở phần {i}: {e}")
                        self.last_error = str(e)
                        out += [None] * (len(questions) - len(out))
                        break
            finally:
                await self._drop_conv(c, nb_id)
                try:
                    await c.chat.configure(nb_id, goal=ChatGoal.CUSTOM, response_length=ChatResponseLength.SHORTER,
                                           custom_prompt=restore_prompt)
                    self.restored = True
                except Exception as e:   # đừng làm mất phần đã viết; lượt chat sau sẽ cài lại
                    self.restored = False
                    log(f"Chưa cài lại được chế độ đóng vai ({e}), lượt chat sau sẽ cài lại")
                for sid in temp_ids:
                    try:
                        await c.sources.delete(nb_id, sid)
                    except Exception:
                        pass
            return out
        return self.run(go(), 3600)

    def replace_group(self, nb_id, prefix, paths, log=print):
        """Xoá mọi nguồn có tên bắt đầu bằng prefix rồi up lại bộ file mới (vd hồ sơ tách theo giai đoạn)."""
        async def go():
            c = await self._client()
            for s in await c.sources.list(nb_id):
                if (s.title or "").startswith(prefix):
                    await c.sources.delete(nb_id, s.id)
            for i, path in enumerate(paths, 1):
                log(f"Đang up hồ sơ {i}/{len(paths)}")
                await c.sources.add_file(nb_id, path, "text/markdown", wait=True, wait_timeout=300,
                                         title=os.path.basename(path))
        self.run(go(), 1800)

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


    REFUSAL_RE = re.compile(r"(xin lỗi|không thể (giúp|hỗ trợ|trả lời|tạo)|tôi là (một )?(AI|trợ lý|mô hình)|"
                            r"I can'?t|I'?m sorry|I am unable|nội dung (này )?(không phù hợp|nhạy cảm))", re.I)

    def reply(self, nb_id, name, history, examples, new_chat, memo="", kind="reply", behavior=None,
              allow_seen=False, nudge_examples=(), idle_min=0, now="", who="", target_lines=None, laugh_pct=None,
              memories=(), last_told=None):
        """history: [{"role": "user"|"me", "text": "..."}].
        kind="reply": rep tin cuối của người kia; kind="nudge": người kia im lâu, tự nhắn gợi chuyện.
        memories: kỷ niệm thật gần nghĩa với chuyện đang nói (semantic.ProfileIndex.memories) - để kể NẾU hợp.
        last_told: kỷ niệm lượt trước vừa kể (để kể tiếp nếu người kia hỏi thêm, không kể lại từ đầu).
        -> {"lines": [...], "react": emoji|None, "memo": str, "ke": id|None, "refused": bool}"""
        behavior = behavior or {}
        ctx = []
        for m in history[-self.CTX_TURNS:]:
            ctx.append(("TÔI: " if m["role"] == "me" else "BẠN: ") + " / ".join(
                l.strip() for l in m["text"].splitlines() if l.strip()))
        turns = sum(1 for m in history if m["role"] == "me")
        reset = new_chat or (turns and turns % self.RESET_EVERY == 0)
        head = f"[Ghi nhớ từ đầu cuộc chat: {memo}]\n" if memo else ""
        if len(history) > self.CTX_TURNS:
            head += "(... các tin cũ hơn đã lược, xem ghi nhớ ...)\n"
        import time as _t
        today = _t.strftime("%d/%m/%Y")
        chat_part = (f"[Chat riêng] [Hôm nay {today}. Nguồn có cả chuyện cũ lẫn mới, mốc '--- tháng MM/YYYY ---' cho biết lúc nào. "
                     f"Hỏi chuyện hiện tại thì dựa vào mấy tháng gần nhất; nhắc chuyện cũ thì vẫn nói được, kể cả tự nhắc lại "
                     f"kỷ niệm khi hợp, nhưng đúng là chuyện đã qua (hồi đó, năm ngoái...), đừng nói như đang xảy ra. "
                     f"Giọng gần đây của {name} quan trọng hơn giọng nhiều năm trước.]\n"
                     + (f"[Dạo này của {name} (theo hồ sơ): {now}]\n" if now else "")
                     + (f"[Người đang nhắn với {name}: {who}. Trả lời đúng theo mối quan hệ này; người lạ hoặc mới quen thì "
                        f"chưa biết nhau, không gọi tên/biệt danh, không nhắc chuyện riêng hai người.]\n" if who else "")
                     + head)
        chat_pre = chat_part   # phần đầu cố định; các tin chat (ctx) ghép vào lúc dựng, thiếu chỗ thì bỏ tin cũ nhất

        if kind == "nudge":
            tail = (
                f"\n\n[Người kia im {idle_min} phút sau tin cuối của {name}, chưa trả lời.] Viết tin {name} nhắn tiếp để "
                f"gợi chuyện, đúng kiểu {name} thật hay nhắn khi người kia im. Thứ tự ưu tiên: (1) chuyện còn dở trong "
                "đoạn chat/ghi nhớ: câu hỏi người kia chưa trả lời, kèo đang hẹn, chuyện đang kể dở; (2) chuyện liên quan "
                f"mà hai người hay nói với nhau (tìm trong nguồn: đoạn chat riêng giữa {name} và người này); (3) chuyện "
                f"thật của {name} dạo này có trong nguồn. Nhắn cụ thể, có móc nối với nội dung trên. CẤM hỏi chung chung "
                "kiểu 'đang làm gì đấy', 'sao im thế', 'ngủ chưa', cấm lặp lại ý đã nói, cấm nhảy sang chuyện chẳng liên quan. "
                'Nếu không có gì tự nhiên để nhắn thì trả "lines": [] (thà im còn hơn sượng). '
                'Chỉ trả JSON {"lines": [...], "react": null, "memo": "..."}.')
        else:
            rate = round(100 * behavior.get("react_rate", 0.05))
            emo = " ".join(behavior.get("react_emoji") or ["😆", "❤", "👍"])
            n = target_lines or 1
            laugh = round(laugh_pct if laugh_pct is not None else 15)
            tail = (
                f"\n\nViết tin nhắn tiếp theo của {name} cho đoạn chat trên cùng. "
                f"Lượt này {name} nhắn khoảng {n} tin" + (" (có thể chỉ 1 chữ)" if n == 1 else "")
                + f"; nội dung cần thì được lệch 1-2 tin ({name} thật lúc rep 1 chữ, lúc kể một tràng, không lượt nào giống lượt nào). "
                f"Cười (':))', 'kk', 'haha'...) chỉ ở khoảng {laugh}% số tin, tức phần lớn tin KHÔNG có cười; chuyện nghiêm túc, "
                "buồn, hỏi thật thì không cười. Đổi nhịp theo không khí: vui thì nhắn nhanh, cụt; nghiêm túc thì câu dài hơn; "
                "đừng lặp lại cách mở đầu hay câu cửa miệng vừa dùng ở mấy lượt trước. "
                'Chỉ trả JSON {"lines": [...], "react": null, "reply_to": null, "memo": "..."} (memo: giữ mọi chi tiết người kia đã kể). '
                '"reply_to": chỉ khi đang trả lời một tin CŨ hơn tin cuối của người kia (vd họ nhắn vài chuyện một lúc, hoặc quay lại '
                'chuyện trước) thì chép nguyên văn tin đó; còn lại để null. Hiếm khi dùng. '
                f'"react" là cảm xúc {name} thả vào tin cuối của người kia, hoặc null. {name} thật chỉ thả cảm xúc ở '
                f"khoảng {rate}% lượt (hay dùng: {emo}). Mặc định null; chỉ thả khi thật sự hợp: người kia khoe, kể chuyện "
                "buồn cười/buồn, cảm ơn, chốt kèo. Không thả cho có, không thả liên tục. "
                'Khi tin người kia không cần trả lời bằng chữ (vd "ok", "ngủ đây", "thanks") có thể chỉ thả cảm xúc và để "lines": [].'
                + (f' Nếu {name} thật sẽ seen rồi để đó không rep thì trả "lines": [] và "react": null.' if allow_seen else
                   ' Ngoài trường hợp chỉ thả cảm xúc, luôn có ít nhất 1 tin trong "lines".'))

        def mem_txt(m, body_max=300):
            when = _t.strftime("tháng %m/%Y", _t.localtime(m["ts"] / 1000)) if m.get("ts") else "không rõ lúc nào"
            ctx_ = " / ".join(l.split(": ", 1)[-1] for l in (m.get("context") or [])[-1:])[:90]
            body = " / ".join(m["text"])
            body = body if len(body) <= body_max else body[:body_max] + " …"
            return f"[{m['id']}] ({when}; đang nói về: {ctx_}) {name} kể: {body}"

        def mem_block_of(n_mem):
            """Mục kỷ niệm với n_mem đoạn (câu hỏi gửi NotebookLM có giới hạn ~5000 byte nên phải co giãn được)."""
            ms = list(memories)[:n_mem]
            if not ms and not last_told:
                return ""
            out = (f"\n\nChuyện thật {name} từng kể/tâm sự, gần với chuyện đang nói (chỉ dùng NẾU thật sự hợp, "
                   f"không hợp thì bỏ qua; đây là chuyện CŨ, kể thì nói đúng là hồi đó):\n" + "\n".join(mem_txt(m) for m in ms))
            if last_told:
                out += (f"\n(Lượt trước {name} vừa kể chuyện {last_told['id']}: {mem_txt(last_told, 400)} - "
                        "người kia hỏi thêm thì kể tiếp chi tiết, đừng kể lại từ đầu.)")
            return out
        if memories and kind != "nudge":
            tail += (f" Cách người thật chia sẻ: nghe trước. Người kia đang buồn/đang kể chuyện của họ thì hỏi han, đồng cảm "
                     f"trước, đừng giành lời kể chuyện mình. {name} chỉ kể chuyện của mình khi thật sự giống hoàn cảnh hoặc "
                     "được hỏi; kể ngắn 1-2 ý cho người kia thấy mình hiểu rồi quay lại chuyện của họ. Chỉ kể chuyện có trong "
                     "mục 'Chuyện thật' hoặc nguồn, đúng thời điểm, không bịa thêm chi tiết, không kể lại chuyện đã kể. "
                     'Có kể chuyện nào trong mục đó thì thêm "ke": "<mã, vd K12>" vào JSON, không thì "ke": null.')
        elif memories:
            tail += (f" (Có thể gợi lại một chuyện trong mục 'Chuyện thật' nếu nối được tự nhiên với đoạn chat; "
                     'dùng chuyện nào thì thêm "ke": "<mã>" vào JSON.)')
        ex_title = (f"Vài lần {name} thật nhắn tiếp khi người kia im (để bắt kiểu gợi chuyện, đừng chép):"
                    if kind == "nudge" else
                    f"Vài lần {name} thật rep trong tình huống na ná (để bắt giọng, đừng chép nếu không hợp):")
        pool = [fmt_pair(p) for p in (nudge_examples if kind == "nudge" else examples)]

        B = lambda x: len(x.encode("utf-8"))

        def build(max_ex, n_mem, cap=None):
            # NotebookLM từ chối câu hỏi quá dài (~5000 byte). Thứ tự ưu tiên: phần đầu + yêu cầu (bắt buộc) > tin chat
            # gần nhất > kỷ niệm > ví dụ. Tin chat cũ nhất bị bỏ trước (đã có ghi nhớ giữ ý chính).
            mem_block = mem_block_of(n_mem)
            fixed = B(chat_pre) + B(tail) + 50
            room = (cap or self.Q_BUDGET) - fixed
            keep = []
            for line in reversed(ctx):                       # luôn giữ tin mới nhất, cắt bớt nếu một tin quá dài
                line = line if B(line) <= 1200 else line[:350] + " … " + line[-350:]
                if keep and B(line) + 1 > room - min(B(mem_block), 1500):
                    break
                keep.insert(0, line)
                room -= B(line) + 1
            if B(mem_block) > room:                          # không đủ chỗ cho kỷ niệm -> bớt dần
                while n_mem > 0 and B(mem_block) > room:
                    n_mem -= 1
                    mem_block = mem_block_of(n_mem)
                if B(mem_block) > room:
                    mem_block = ""
            budget = room - B(mem_block)
            exs = []
            for s in pool[:max_ex]:
                s = s if len(s) <= 500 else s[:250] + " … " + s[-200:]
                if len(s.encode("utf-8")) + 2 > budget:
                    break
                exs.append(s)
                budget -= len(s.encode("utf-8")) + 2
            mid = f"\n\n{ex_title}\n\n" + "\n\n".join(exs) if exs else ""
            return chat_pre + "\n".join(keep) + mem_block + mid + tail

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
            tries = [(8, 3), (3, 2), (0, 1), (0, 0)]   # bị từ chối vì dài -> bớt ví dụ, bớt kỷ niệm rồi thử lại
            for i, (max_ex, n_mem) in enumerate(tries):
                try:
                    return await c.chat.ask(nb_id, build(max_ex, n_mem, self.Q_BUDGET - 700 * i))
                except ChatError as e:
                    if "status 3" not in str(e) or i == len(tries) - 1:
                        raise

        res = self.run(go(), 400)
        text = re.sub(r"\s*\[\d+(?:[,\-–]\s*\d+)*\]", "", res.answer or "")  # bỏ trích dẫn [1], [2-3]
        d = parse_reply(text)
        if d is not None:
            raw = d.get("lines") or []
            raw = raw if isinstance(raw, list) else [raw]
            lines = [x.strip() for l in raw for x in str(l).splitlines() if x.strip()]
            react = d.get("react")
            react = str(react).strip()[:4] if react and str(react).strip().lower() not in ("null", "none") else None
            rt = d.get("reply_to")
            rt = str(rt).strip()[:200] if rt and str(rt).strip().lower() not in ("null", "none") else None
            ke = str(d.get("ke") or "").strip()
            ke = ke if any(ke == m["id"] for m in memories) else None   # chỉ nhận mã có thật trong danh sách đưa vào
            return {"lines": lines[:8], "react": react, "reply_to": rt, "memo": str(d.get("memo") or memo)[:600],
                    "ke": ke, "refused": False}
        if not text.strip() or text.lstrip().startswith("{") or self.REFUSAL_RE.search(text):  # bị bộ lọc của Google chặn / trả lời kiểu trợ lý
            return {"lines": [], "react": None, "memo": memo, "refused": True}
        lines = [l.strip(" -*\"") for l in text.splitlines() if l.strip(" -*\"")][:8]
        return {"lines": lines, "react": None, "memo": memo, "refused": False}
