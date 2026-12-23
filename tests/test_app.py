"""Test không cần mạng, không cần notebooklm-py (dùng NotebookLM giả). Chạy: python -m unittest discover tests"""
import enum, json, os, sys, tempfile, threading, time, types, unittest

DATA = tempfile.mkdtemp(prefix="messclone_test_")
os.environ["MESSCLONE_DATA"] = DATA
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# thư viện notebooklm giả
nb_mod, types_mod, enums = (types.ModuleType(n) for n in ("notebooklm", "notebooklm._types", "notebooklm._types.enums"))
nb_mod.ChatError = type("ChatError", (Exception,), {})
enums.ChatGoal = enum.Enum("ChatGoal", "CUSTOM DEFAULT")
enums.ChatResponseLength = enum.Enum("ChatResponseLength", "SHORTER LONGER")
sys.modules.update({"notebooklm": nb_mod, "notebooklm._types": types_mod, "notebooklm._types.enums": enums})

from messclone import fbexport, hoso, pacing, semantic, server  # noqa: E402
from messclone.nlm import parse_reply  # noqa: E402

A = "p_aaaaaaaaaa"
Obj = lambda **k: types.SimpleNamespace(**k)


class Fake:
    """NotebookLM giả: nhớ notebook, nguồn, chế độ chat."""

    def __init__(self):
        self.nbs, self.goal, self.uploads, self.fail_at, self.slow = {}, {}, [], None, 0
        self.asked, self.fail_restore = [], False
        self.notebooks = Obj(list=self._list, create=self._create, delete=self._none)
        self.sources = Obj(list=self._src, delete=self._del, add_file=self._add)
        self.chat = Obj(configure=self._conf, get_conversation_id=self._none, ask=self._ask)

    async def _none(self, *a): return None
    async def _list(self): return [Obj(id=i) for i in self.nbs]

    async def _create(self, title):
        i = f"nb{len(self.nbs) + 1}"
        self.nbs[i] = {}
        return Obj(id=i)

    async def _src(self, nb): return [Obj(id=i, title=t) for i, t in self.nbs[nb].items()]
    async def _del(self, nb, sid): self.nbs[nb].pop(sid)

    async def _add(self, nb, path, mime, title=None, **k):
        time.sleep(self.slow)
        self.uploads.append(title)
        if self.fail_at and len(self.uploads) == self.fail_at:
            raise RuntimeError("mất mạng")
        sid = f"s{len(self.uploads)}"
        self.nbs[nb][sid] = title
        return Obj(id=sid)

    async def _conf(self, nb, goal=None, **k):
        if self.fail_restore and goal.name == "CUSTOM":
            raise RuntimeError("mất mạng")
        self.goal[nb] = goal.name

    async def _ask(self, nb, q, **k):
        self.asked.append((nb, self.goal.get(nb)))
        time.sleep(self.slow)
        return Obj(answer="Hai người quen nhau từ 2024." if self.goal.get(nb) == "DEFAULT" else '{"lines": ["ok"], "react": null}')


def make_app():
    for pid in ("self", A):
        d = os.path.join(DATA, "profiles", pid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "pairs.jsonl"), "w", encoding="utf-8") as f:
            for i in range(60):
                f.write(json.dumps({"type": "dm", "context": [f"BẠN: alo {i}"], "group": "", "thread": 0, "reply": [f"ừ {i}"],
                                    "reply_after_s": 5, "ts": 1700000000000 + i * 86400000}) + "\n")
        with open(os.path.join(d, "stats.json"), "w") as f:
            json.dump({"behavior": {}}, f)
        with open(os.path.join(d, "persona.md"), "w") as f:
            f.write("x")
    server.save_settings({"active": A, "account": "a@b.c", "owner": "Chu Nha", "profiles": {
        "self": {"full": "Chu Nha", "name": "Nha"}, A: {"full": "Ban Be", "name": "Be"}}})
    app = server.App()
    app.nlm.client = Fake()
    app.index = lambda pid=None: Obj(ok=False, L=None)
    return app, app.nlm.client


def wait(app):
    end = time.time() + 10
    while app.task["running"] and time.time() < end:
        time.sleep(.01)
    assert not app.task["running"]


class Upload(unittest.TestCase):
    def test_switch_while_uploading(self):
        app, nlm = make_app()
        app.do_upload("self"); wait(app)
        nlm.slow = .1
        app.do_upload(A)
        time.sleep(.05)
        app.select("self")
        wait(app)
        self.assertIsNone(app.task["error"])
        self.assertEqual((app.nb_of("self"), app.nb_of(A)), ("nb1", "nb2"))

    def test_failed_upload_resumes(self):
        app, nlm = make_app()
        nlm.fail_at = 2
        app.do_upload(A); wait(app)
        self.assertIn("mất mạng", app.task["error"])
        self.assertIsNone(app.nb_of(A))   # dở dang: chưa được coi là sẵn sàng
        app = server.App(); app.nlm.client = nlm   # kể cả tắt app mở lại
        first = nlm.uploads[0]
        app.do_upload(A); wait(app)
        self.assertIsNone(app.task["error"])
        self.assertEqual(len(nlm.nbs), 1)
        self.assertEqual(nlm.uploads.count(first), 1)
        self.assertEqual(app.nb_of(A), "nb1")
        n = len(nlm.uploads)
        app.do_upload(A); wait(app)      # không có gì đổi -> không up lại
        self.assertEqual(len(nlm.uploads), n)
        with open(app.pp("about.md", pid=A), "w") as f:
            f.write("moi")
        app.do_upload(A); wait(app)
        self.assertEqual(nlm.uploads[n:], ["00_ve_toi.md"])
        os.remove(app.pp("about.md", pid=A))

    def test_delete_busy_profile(self):
        app, nlm = make_app()
        nlm.slow = .1
        app.do_upload(A)
        with self.assertRaises(RuntimeError):
            app.delete_profile(A)
        wait(app)


class ChatVsHoso(unittest.TestCase):
    def test_no_chat_in_neutral_mode(self):
        app, nlm = make_app()
        for p in ("self", A):
            app.do_upload(p); wait(app)
        app.select("self")
        plan = {"tl": {"months": {}, "first": "2024-01", "last": "2024-02"}, "partner": "x", "ps": [], "meta": {},
                "old": {"overview": None, "periods": {}}, "jobs": [("overview", None, ("q", None))]}
        app._hoso_plan = lambda restart=False: plan
        nlm.slow = .3
        nlm.asked.clear()
        h = [{"role": "user", "text": "alo"}]
        t = threading.Thread(target=lambda: app.chat(h, True))   # câu chat đang dở phải xong ở chế độ đóng vai
        t.start(); time.sleep(.1)
        app.do_hoso()
        with self.assertRaisesRegex(RuntimeError, "Đang viết hồ sơ"):
            app.chat(h, True)
        t.join(); wait(app)
        self.assertIsNone(app.task["error"])
        self.assertEqual([g for _, g in nlm.asked], ["CUSTOM", "DEFAULT"])
        app.chat(h, True, pid=A)     # pid do trang gửi lên, không phải bản sao đang mở trên server
        self.assertEqual(nlm.asked[-1], (app.nb_of(A), "CUSTOM"))

        nlm.fail_restore, nlm.slow = True, 0
        app.do_hoso(); wait(app)
        nlm.fail_restore = False
        app.chat(h, True)
        self.assertEqual(nlm.asked[-1][1], "CUSTOM")


class Reply(unittest.TestCase):
    def test_parse(self):
        for text, lines in [
            ('{"lines": ["a", "b"], "react": null, "memo": "m"}', ["a", "b"]),
            ('{"lines": ["ừ\nđể xem"], "react": null, "memo": "m"}', ["ừ\nđể xem"]),
            ('{"lines": ["ừ để xem",], "react": null, "memo": "m"}', ["ừ để xem"]),
            ('{"lines": ["nó bảo "thôi" r", "ok"], "react": null, "memo": "m"}', ['nó bảo "thôi" r', "ok"]),
            ('```json\n{"lines": ["xem [ảnh] "đẹp" ko"], "memo": "m"}\n```', ['xem [ảnh] "đẹp" ko']),
            ('{"lines": ["bị cắt", "giữa chừ', ["bị cắt", "giữa chừ"]),
            ('{"lines": [], "react": "❤", "memo": "m"}', []),
        ]:
            d = parse_reply(text)
            self.assertEqual(d["lines"], lines, text)
            if '"m"' in text:
                self.assertEqual(d["memo"], "m")
        self.assertIsNone(parse_reply("ừ để xem"))

    def test_sad_face_kept(self):
        h = [{"role": "me", "text": "haha :))"}] * 6
        self.assertEqual(pacing.tame(["buồn quá :(", "chán =(("], h, 5), ["buồn quá :(", "chán =(("])
        self.assertEqual(pacing.tame(["ok :))"], h, 5), ["ok"])


class Names(unittest.TestCase):
    def test_bare_given_name(self):
        an = fbexport.Anonymizer("Chủ Nhà")
        an.alias("Trần Vũ"); an.alias("Lê Hà"); an.alias("Đỗ Anh")
        for a, b in [("mai rủ Vũ đi", "mai rủ Người1 đi"), ("Vũ ơi", "Người1 ơi"), ("a vũ đâu", "a Người1 đâu"),
                     ("đi Hà Nội", "đi Hà Nội"), ("học tiếng Anh", "học tiếng Anh"), ("mưa vũ bão", "mưa vũ bão")]:
            self.assertEqual(an.text(a), b)

    def test_nicknames_masked(self):
        app, _ = make_app()
        nick = {"ts": 0, "date": "05/2022", "thread": "t"}
        with open(app.pp("stats.json", pid="self"), "w", encoding="utf-8") as f:
            json.dump({"timeline": {"months": {}}, "nicknames": [
                dict(nick, setter="Chu Nha", target="Trần Vũ", nick="Vũ béo"),
                dict(nick, setter="Trần Vũ", target="Chu Nha", nick="gà", setter_alias="Người7")]}, f)
        with open(app.pp("hoso.md", pid="self"), "w", encoding="utf-8") as f:
            f.write("# Hồ sơ\n" + hoso.NICK_HEAD + '05/2022 Nha đặt cho Vũ là "Vũ béo".\n- khác')
        out = app._mask_hoso("self")
        self.assertNotIn("Vũ", out)
        self.assertIn('Nha đặt cho người kia là "[tên] béo"', out)
        self.assertIn("Người7 đặt cho Nha", out)
        self.assertTrue(out.startswith("# Hồ sơ\n") and out.endswith("\n- khác"))
        os.remove(app.pp("hoso.md", pid="self"))


@unittest.skipIf(semantic.np is None, "cần numpy")
class Index(unittest.TestCase):
    def test_old_build_never_overwrites_new_data(self):
        app, _ = make_app()
        del app.index
        np, started, go = semantic.np, threading.Event(), threading.Event()

        class Enc:
            def encode(self, texts, batch=64, log=None, stop=None):
                old = not go.is_set()
                if old:
                    started.set(); go.wait(5)      # lượt cũ: đang tính thì dữ liệu bị xử lý lại
                return np.full((len(texts), 384), 1 if old else 2, np.float16)
        real, semantic.get_encoder = semantic.get_encoder, lambda *a, **k: Enc()
        try:
            app.index("self"); started.wait(5)
            app._drop_index("self"); go.set()
            app.index("self")
            end = time.time() + 10
            while app._building and time.time() < end:
                time.sleep(.01)
            time.sleep(.3)
            idx = app.index("self")
            self.assertTrue(idx.ok)
            self.assertEqual(float(idx.E[0, 0]), 2)
            self.assertIsNotNone(idx.L)
        finally:
            semantic.get_encoder = real
            app._drop_index("self")


if __name__ == "__main__":
    unittest.main()
