"""Server web chạy trên máy (chỉ nghe 127.0.0.1) + giao diện ở web/index.html."""
import contextlib, datetime, json, os, re, secrets, socket, subprocess, sys, threading, traceback, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import fbexport, hoso, pacing, persona, semantic, sources
from .nlm import NLM, login_cmd, persona_prompt
from .retrieval import Retriever, load_pairs

FROZEN = getattr(sys, "frozen", False)  # đang chạy bản .exe đóng gói bằng PyInstaller
# bản exe: dữ liệu để cạnh file exe; bản chạy từ mã nguồn: thư mục data/ trong repo
ROOT = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("MESSCLONE_DATA", os.path.join(ROOT, "data"))
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PROMPT_V = 8
TOKEN = secrets.token_hex(16)
_save_lock = threading.Lock()
P = lambda *a: os.path.join(DATA, *a)


def friendly_error(e):
    """Lỗi hay gặp -> câu dễ hiểu (thay vì nguyên văn tiếng Anh của thư viện)."""
    msg = str(e) or type(e).__name__
    if "AuthError" in type(e).__name__ or "Authentication expired" in msg or "signed-out" in msg:
        return "Phiên đăng nhập Google đã hết hạn. Vào Thiết lập, bước 2, bấm Đăng nhập (hoặc Đổi tài khoản) rồi thử lại."
    if "RateLimit" in type(e).__name__ or "429" in msg:
        return "Hết lượt chat NotebookLM hôm nay (tài khoản free khoảng 50 lượt/ngày). Mai thử lại nhé."
    return msg


def load_settings():
    try:
        return json.load(open(P("settings.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    with _save_lock:  # luồng up file và luồng chat có thể cùng lưu
        os.makedirs(DATA, exist_ok=True)
        tmp = P("settings.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
        os.replace(tmp, P("settings.json"))


MIN_PAIRS = 800  # ít hơn thì bắt chước không ra hồn


def pid_for(name):
    import hashlib
    return "p_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]  # không để tên thật trong tên thư mục


class App:
    def __init__(self):
        self.s = load_settings()
        self._migrate()
        self.nlm = NLM()
        self.task = {"name": None, "running": False, "log": [], "error": None, "pid": None}
        self.lock = threading.Lock()
        self._retrievers = {}
        self._indexes, self._building = {}, {}   # _building: bản sao -> đời dữ liệu đang được tính vector
        self._gen, self._index_lock = {}, threading.Lock()   # đời dữ liệu: tăng mỗi lần xử lý lại / xoá bản sao
        self._chat_locks = {}

    def _migrate(self):
        """Bản 0.1: dữ liệu nằm thẳng trong data/ -> chuyển vào data/profiles/self/."""
        if os.path.exists(P("pairs.jsonl")) and not os.path.isdir(P("profiles", "self")):
            os.makedirs(P("profiles", "self"))
            for f in ("pairs.jsonl", "stats.json", "persona.md", "about.md", "sources"):
                if os.path.exists(P(f)):
                    os.replace(P(f), P("profiles", "self", f))
            me = self.s.pop("me", None)
            self.s["owner"] = me
            self.s["profiles"] = {"self": {"full": me, "name": self.s.pop("name", None) or persona.first_name(me),
                                           "notebook_id": self.s.pop("notebook_id", None),
                                           "uploaded_at": self.s.pop("uploaded_at", None),
                                           "prompt_v": self.s.pop("prompt_v", None)}}
            self.s.pop("uploaded_for", None)
            self.s["active"] = "self"
            save_settings(self.s)
        self.s.setdefault("profiles", {})
        self.s.setdefault("active", "self")

    # ---------- hồ sơ (mỗi bản sao 1 thư mục + 1 notebook) ----------
    @property
    def pid(self):
        a = self.s.get("active")
        return a if a in self.s["profiles"] else "self"

    @property
    def prof(self):
        return self.s["profiles"].setdefault(self.pid, {})

    def pp(self, *a, pid=None):
        return P("profiles", pid or self.pid, *a)

    # Việc chạy lâu (up, chat, hồ sơ) phải giữ pid từ lúc bắt đầu: người dùng có thể mở bản sao khác giữa chừng.
    def prof_of(self, pid):
        return self.s["profiles"].setdefault(pid, {})

    def name_of(self, pid):
        return self.s["profiles"].get(pid, {}).get("name") or "Bản sao"

    def nb_of(self, pid):
        """Notebook dùng được của bản sao; None nếu chưa có hoặc lần up đầu còn dở dang."""
        p = self.s["profiles"].get(pid, {})
        return None if p.get("pending") else p.get("notebook_id")

    @property
    def name(self):
        return self.name_of(self.pid)

    def read(self, *a, default="", pid=None):
        try:
            with open(self.pp(*a, pid=pid), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return default

    def retriever(self, pid=None):
        pid = pid or self.pid
        if pid not in self._retrievers and os.path.exists(self.pp("pairs.jsonl", pid=pid)):
            self._retrievers[pid] = Retriever(load_pairs(self.pp("pairs.jsonl", pid=pid)))
        return self._retrievers.get(pid)

    # ---------- tác vụ chạy nền (xử lý file, đăng nhập, up nguồn) ----------
    def start(self, name, fn, pid=None):
        with self.lock:
            if self.task["running"]:
                raise RuntimeError("Đang bận việc khác, chờ chút")
            self.task = {"name": name, "running": True, "log": [], "error": None, "pid": pid}

        def log(msg):
            self.task["log"] = (self.task["log"] + [str(msg)])[-200:]

        def run():
            try:
                fn(log)
            except Exception as e:
                traceback.print_exc()
                self.task["error"] = friendly_error(e)
            finally:
                self.task["running"] = False
        threading.Thread(target=run, daemon=True).start()

    def about_text(self, pid=None):
        pid = pid or self.pid
        name = self.name_of(pid)
        who = "bạn" if pid == "self" else name
        default = (f"# Về {name}\n\n"
                   f"<!-- Viết vài dòng về {who}: học/làm ở đâu, thích gì, dạo này bận gì...\n"
                   "Bản sao chỉ nói chuyện đời theo những gì có ở đây và trong tin nhắn. Đừng ghi SĐT, địa chỉ, mật khẩu. -->\n\n"
                   "- Học / làm: \n- Sở thích: \n- Dạo này: \n")
        return self.read("about.md", default=default, pid=pid)

    def state(self):
        st = None
        try:
            d = json.load(open(self.pp("stats.json", pid="self"), encoding="utf-8"))
            st = {k: d.get(k) for k in ("me", "me_candidates", "threads_used", "groups", "pairs", "processed_at")}
            st["people"] = [dict(x, pid=pid_for(x["name"])) for x in d.get("people", [])]
        except (OSError, ValueError):
            pass
        today = datetime.date.today().isoformat()
        profiles = [{"pid": k, "name": v.get("name"), "full": v.get("full"), "ready": bool(self.nb_of(k)),
                     "self": k == "self", "uploaded_at": v.get("uploaded_at"), "avatar": self.avatar_ver(k)}
                    for k, v in self.s["profiles"].items()]
        return {"stats": st, "owner": self.s.get("owner"), "account": self.s.get("account"),
                "export_paths": self.s.get("export_paths") or [],
                "profiles": profiles, "active": self.pid, "name": self.name,
                "notebook_id": self.nb_of(self.pid), "uploaded_at": self.prof.get("uploaded_at"),
                "processed": os.path.exists(self.pp("pairs.jsonl")), "about": self.about_text(),
                "used_today": self.s.get("usage", {}).get(today, 0), "task": self.task,
                "persona": self.read("persona.md"), "min_pairs": MIN_PAIRS, "behavior": self.behavior(),
                "hoso": self.read("hoso.md"), "hoso_q": self.hoso_cost(), "hoso_meta": self.hoso_meta(),
                "hoso_full": len((self._hoso_plan(True) or {}).get("jobs", []))}

    def avatar_ver(self, pid):
        path = self.pp("avatar.jpg", pid=pid)
        return int(os.path.getmtime(path)) if os.path.exists(path) else None

    def set_avatar(self, pid, data_url):
        """Ảnh đại diện cho một bản sao. Trình duyệt đã cắt vuông + thu nhỏ, ở đây chỉ kiểm tra rồi lưu."""
        import base64
        if pid not in self.s["profiles"]:
            raise RuntimeError("Không có bản sao này")
        if not data_url:  # xoá ảnh
            path = self.pp("avatar.jpg", pid=pid)
            if os.path.exists(path):
                os.remove(path)
            return
        m = re.match(r"data:image/(jpeg|png|webp);base64,(.+)$", data_url, re.S)
        if not m:
            raise RuntimeError("Ảnh không hợp lệ")
        raw = base64.b64decode(m.group(2))
        is_img = raw[:3] == bytes([0xFF, 0xD8, 0xFF]) or raw[:4] == bytes([0x89, 0x50, 0x4E, 0x47]) or raw[8:12] == b"WEBP"
        if len(raw) > 1_500_000 or not is_img:
            raise RuntimeError("Ảnh không hợp lệ hoặc quá lớn")
        os.makedirs(self.pp(pid=pid), exist_ok=True)
        with open(self.pp("avatar.jpg", pid=pid), "wb") as f:
            f.write(raw)

    def select(self, pid):
        if pid not in self.s["profiles"]:
            raise RuntimeError("Không có bản sao này")
        self.s["active"] = pid
        save_settings(self.s)

    # ---------- các bước ----------
    def _build_profile(self, pid, target, log, dm_only=False):
        stats = fbexport.process(self.s["export_paths"], self.pp(pid=pid), me=target, log=log, dm_only=dm_only)
        prof = self.s["profiles"].setdefault(pid, {})
        prof.update(full=stats["me"], name=persona.first_name(stats["me"]))
        with open(self.pp("persona.md", pid=pid), "w", encoding="utf-8") as f:
            f.write(persona.build(stats, prof["name"]))
        self._retrievers.pop(pid, None)
        self._retrievers.pop(pid + ":nudge", None)
        log("Đang dựng bộ tìm ví dụ...")
        self.retriever(pid)
        # chỉ mục nghĩa + kho kỷ niệm: dữ liệu vừa đổi -> xoá bản cũ, dựng lại NGẦM (vài phút với chat lớn) để không bắt chờ;
        # trong lúc dựng, chat vẫn chạy bằng tìm theo chữ
        self._drop_index(pid)
        self.index(pid)
        return stats

    def _drop_index(self, pid):
        """Bỏ chỉ mục cũ; lượt tính vector đang chạy trên dữ liệu cũ (nếu có) sẽ tự dừng và không được ghi ra nữa."""
        with self._index_lock:
            self._gen[pid] = self._gen.get(pid, 0) + 1
            for f in ("emb_ctx.npy", "emb_ids.json", "emb_mem.npy", "memories.jsonl", "emb_mline.npy", "emb_mline_owner.npy"):
                try:
                    os.remove(self.pp(f, pid=pid))
                except OSError:
                    pass
            self._indexes.pop(pid, None)

    def index(self, pid=None):
        """Chỉ mục nghĩa của bản sao. Bản sao cũ chưa có thì dựng ngầm (không chặn chat; xong thì lượt sau dùng)."""
        pid = pid or self.pid
        if pid not in self._indexes:
            self._indexes[pid] = semantic.ProfileIndex(self.pp(pid=pid))
        idx = self._indexes[pid]
        stale = idx.ok and idx.L is None   # chỉ mục bản cũ thiếu vector từng câu của kỷ niệm -> bổ sung (nhanh, ~20s)
        gen = self._gen.get(pid, 0)
        if (not idx.ok or stale) and self._building.get(pid) != gen and os.path.exists(self.pp("pairs.jsonl", pid=pid)):
            self._building[pid] = gen
            stop = lambda: self._gen.get(pid, 0) != gen   # dữ liệu đã đổi -> kết quả này bỏ

            def commit(write):
                with self._index_lock:
                    if stop():
                        return False
                    write()
                    self._indexes[pid] = semantic.ProfileIndex(self.pp(pid=pid))
                    return True

            def bg():
                say = lambda m: print(m, flush=True)
                try:
                    if stale:
                        enc = semantic.get_encoder(DATA, log=say)
                        if enc is not None:
                            commit(semantic.line_index_writer(self.pp(pid=pid), enc, idx.mem, stop))
                    else:
                        semantic.build_index(self.pp(pid=pid), DATA, commit, log=say, stop=stop)
                except semantic.Cancelled:
                    say("Dữ liệu vừa đổi: bỏ lượt tính vector cũ")
                finally:
                    if self._building.get(pid) == gen:
                        del self._building[pid]
            threading.Thread(target=bg, daemon=True).start()
        return idx

    def do_process(self, paths, me=None):
        def fn(log):
            self.s["export_paths"] = paths
            stats = self._build_profile("self", me, log)
            self.s["owner"] = stats["me"]
            self.s["active"] = "self"
            save_settings(self.s)
            log("Xong bước 1")
        self.start("process", fn, "self")

    def do_clone(self, name):
        """Bản sao của một người từng nhắn với chủ máy: xử lý lại file với người đó làm 'TÔI', rồi up luôn."""
        if not self.s.get("export_paths"):
            raise RuntimeError("Làm bước 1 trước")
        if not self.s.get("account"):
            raise RuntimeError("Đăng nhập Google (bước 2) trước")
        pid = pid_for(name)

        def fn(log):
            log(f"Đang xử lý tin nhắn của {name}...")
            stats = self._build_profile(pid, name, log, dm_only=True)
            if stats["pairs"] < MIN_PAIRS:
                self._drop_profile(pid)
                raise RuntimeError(f"{name} chỉ có {stats['pairs']} cặp hỏi-đáp, cần ít nhất {MIN_PAIRS} để bắt chước")
            save_settings(self.s)   # không tự đổi bản sao đang mở: người dùng có thể đang chat với bản sao khác
            self._upload(log, pid)
        self.start("clone", fn, pid)

    def delete_profile(self, pid, remote=False):
        """Xoá bản sao người khác: dữ liệu trên máy, và (remote=True) cả notebook trên NotebookLM."""
        if pid == "self" or pid not in self.s["profiles"]:
            raise RuntimeError("Không xoá được")
        if self.task["running"] and self.task.get("pid") == pid:
            raise RuntimeError("Bản sao này đang được xử lý, chờ xong rồi xoá")
        nb = self.s["profiles"][pid].get("notebook_id")
        if remote and nb:
            try:
                self.nlm.delete_notebook(nb)
            except Exception as e:  # notebook đã bị xoá tay / hết cookie: vẫn xoá trên máy
                traceback.print_exc()
        self._drop_profile(pid)

    def _drop_profile(self, pid):
        import shutil
        self._drop_index(pid)
        shutil.rmtree(self.pp(pid=pid), ignore_errors=True)
        del self.s["profiles"][pid]
        self._retrievers.pop(pid, None)
        self._retrievers.pop(pid + ":nudge", None)
        if self.s.get("active") == pid:
            self.s["active"] = "self"
        save_settings(self.s)

    def do_login(self, fresh=False):
        def fn(log):
            if not fresh:
                log("Kiểm tra cookie có sẵn...")
                acc = self.nlm.check()
                if acc:
                    self.nlm.reset()  # bỏ phiên cũ app đang giữ, lần sau dùng cookie mới nhất
                    self.s["account"] = acc
                    save_settings(self.s)
                    return log(f"Phiên đăng nhập vẫn còn: {acc}")
            log("Đã mở trình duyệt, hãy đăng nhập Google trong cửa sổ đó (tự đóng khi xong)...")
            r = subprocess.run(login_cmd(fresh), capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env={**os.environ, "PYTHONUTF8": "1"})
            if r.returncode != 0:
                tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
                raise RuntimeError("Đăng nhập không thành công: " + " ".join(tail))
            self.nlm.reset()
            log("Đang kiểm tra cookie...")
            acc = self.nlm.check()
            if not acc:
                raise RuntimeError("Đăng nhập xong nhưng cookie không dùng được, thử lại")
            if acc != self.s.get("account"):  # đổi tài khoản -> notebook cũ nằm bên tài khoản kia
                for p in self.s["profiles"].values():
                    for k in ("notebook_id", "pending", "files"):
                        p.pop(k, None)
            self.s["account"] = acc
            save_settings(self.s)
            log(f"Đã đăng nhập: {acc}")
        self.start("login", fn)

    def _upload(self, log, pid):
        if not os.path.exists(self.pp("pairs.jsonl", pid=pid)):
            raise RuntimeError("Chưa xử lý file Facebook (bước 1)")
        log("Đang dựng file nguồn...")
        prof = self.prof_of(pid)
        about = self.about_text(pid) + "\n\n" + self.read("persona.md", pid=pid)
        files = sources.build(self.pp("pairs.jsonl", pid=pid), self.pp("sources", pid=pid), about, self.name_of(pid))
        if os.path.exists(self.pp("hoso.md", pid=pid)):  # hồ sơ theo thời gian (nếu đã tạo) luôn đi kèm, tách theo giai đoạn
            files += self._hoso_files(pid, self._mask_hoso(pid))
        log(f"{len(files)} file, {sum(os.path.getsize(f) for f in files) / 1e6:.1f}MB. Đang up lên NotebookLM...")
        title = "MessClone" if pid == "self" else f"MessClone {pid}"

        def created(nb_id):   # ghi lại ngay: up lỗi giữa chừng thì lần sau dùng tiếp notebook này, không tạo cái mới
            prof.update(notebook_id=nb_id, pending=True, files={})
            save_settings(self.s)
        nb = self.nlm.setup(prof.get("notebook_id"), files, self.prompt(pid), log, title=title,
                            done=lambda: prof.setdefault("files", {}), on_created=created, on_file=lambda: save_settings(self.s))
        prof.pop("pending", None)
        prof.update(notebook_id=nb, uploaded_at=datetime.datetime.now().isoformat(timespec="seconds"), prompt_v=PROMPT_V)
        save_settings(self.s)
        log("Xong! Qua tab Chat để nói chuyện.")

    def _forget_files(self, pid, prefix):
        """File sắp bị thay trên notebook ngoài đường _upload -> lần cập nhật sau phải up lại."""
        files = self.prof_of(pid).get("files") or {}
        for k in [k for k in files if k.startswith(prefix)]:
            del files[k]
        save_settings(self.s)

    def do_upload(self, pid=None):
        pid = pid or self.pid
        if pid not in self.s["profiles"]:
            raise RuntimeError("Không có bản sao này")
        self.start("upload", lambda log: self._upload(log, pid), pid)

    def do_about(self, text):
        os.makedirs(self.pp(), exist_ok=True)
        with open(self.pp("about.md"), "w", encoding="utf-8") as f:
            f.write(text)
        nb, pid = self.nb_of(self.pid), self.pid
        if nb and os.path.isdir(self.pp("sources")):
            path = self.pp("sources", "00_ve_toi.md")
            persona_md = self.read("persona.md")

            def fn(log):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text + "\n\n" + persona_md)
                log("Đang cập nhật lên notebook...")
                self._forget_files(pid, "00_ve_toi")
                self.nlm.update_about(nb, path)
                log("Đã cập nhật")
            self.start("about", fn, pid)

    def prompt(self, pid=None):
        """Hướng dẫn riêng cho bản sao đang mở: số tin mỗi lượt, độ dài, xưng hô, và (với bản sao người khác) người đang nhắn."""
        pid = pid or self.pid
        stats = self._stats(pid)
        partner = None if pid == "self" else persona.first_name(self.s.get("owner"))
        return persona_prompt(self.name_of(pid), self.read("persona.md", pid=pid), partner=partner,
                              behavior=stats.get("behavior"), stats=stats)

    def _stats(self, pid=None):
        try:
            with open(self.pp("stats.json", pid=pid), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _nicknames(self, pid):
        """Biệt danh để ghi vào hồ sơ. Tên thật chỉ dùng cho người trong cuộc của bản sao (đã có sẵn trong hướng dẫn);
        người khác thì thay bằng mã ẩn danh, và xoá tên họ nếu nằm ngay trong biệt danh."""
        known = {self.s["profiles"].get(pid, {}).get("full")} | ({self.s.get("owner")} if pid != "self" else set())
        out = []
        for n in self._stats(pid).get("nicknames", []):
            people, nick, res = (n["setter"], n["target"]), n["nick"], dict(n)
            for role, full in zip(("setter", "target"), people):
                res[role] = persona.first_name(full) if full in known else (n.get(role + "_alias") or "người kia")
                if full not in known:
                    for w in sorted(full.split(), key=len, reverse=True):
                        if len(w) >= 2:
                            nick = re.sub(r"\b" + re.escape(w) + r"\b", "[tên]", nick, flags=re.I)
            out.append(dict(res, nick=nick))
        return out

    def _mask_hoso(self, pid):
        """Hồ sơ viết bằng bản cũ có dòng biệt danh ghi tên thật của bạn bè -> dựng lại dòng đó trước khi up."""
        text, tl = self.read("hoso.md", pid=pid), self._stats(pid).get("timeline")
        if not text or not tl:
            return text
        new = hoso.replace_nicknames(text, self._nicknames(pid))
        if new != text:
            with open(self.pp("hoso.md", pid=pid), "w", encoding="utf-8") as f:
                f.write(new)
        return new

    def _hoso_plan(self, restart=False):
        """Hồ sơ cần viết những phần nào: phần đã viết tử tế (lần trước) thì giữ, chỉ hỏi phần thiếu."""
        st_all = self._stats()
        tl = st_all.get("timeline")
        if not tl:
            return None
        tl = dict(tl, _nicknames=self._nicknames(self.pid))
        partner = None if self.pid == "self" else persona.first_name(self.s.get("owner"))
        ps = hoso.periods(tl)
        old = {"overview": None, "periods": {}} if restart else hoso.parse_existing(self.read("hoso.md"))
        meta = {} if restart else self.hoso_meta()
        qs = hoso.questions(self.name, partner, ps)  # [tổng quan, giai đoạn..., (thông tin cá nhân)]
        jobs = []
        if not old["overview"]:
            jobs.append(("overview", None, qs[0]))
        for i, p in enumerate(ps):
            if hoso._key(p) not in old["periods"]:
                jobs.append(("period", i, qs[1 + i]))
        if partner is None and (not meta.get("facts") or hoso._BAD_RE.search(meta.get("facts", ""))):
            jobs.append(("facts", None, qs[-1]))
        return {"tl": tl, "partner": partner, "ps": ps, "old": old, "meta": meta, "jobs": jobs}

    def hoso_cost(self):
        plan = self._hoso_plan()
        return len(plan["jobs"]) if plan else 0

    def hoso_meta(self, pid=None):
        try:
            with open(self.pp("hoso_meta.json", pid=pid), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def do_hoso(self, restart=False):
        """Hồ sơ theo thời gian (luôn mức chi tiết): số liệu trên máy -> NotebookLM viết phần còn thiếu ->
        tự kiểm chứng câu trích/ngày -> tách file theo giai đoạn. Hết lượt giữa chừng thì giữ phần đã viết, lần sau viết tiếp."""
        nb = self.nb_of(self.pid)
        if not nb:
            raise RuntimeError("Tạo bản sao (bước 3) trước đã")
        plan = self._hoso_plan(restart)
        if not plan:
            raise RuntimeError("Dữ liệu cũ chưa có mốc thời gian: làm lại bước 1 (Xử lý tin nhắn) rồi Cập nhật bản sao")
        if not plan["jobs"]:
            raise RuntimeError("Hồ sơ đã đủ các phần. Muốn viết lại thì bấm Tạo lại từ đầu.")
        pid, name = self.pid, self.name
        partner, ps, old, jobs = plan["partner"], plan["ps"], plan["old"], plan["jobs"]
        restore = self.prompt()

        def fn(log):
            log("Đang dựng lại tin nhắn có ngày để kiểm chứng...")
            lines = hoso.dated_lines(self.pp("pairs.jsonl", pid=pid))
            temp = []
            if partner is None:  # clone chính mình: nhật ký các giai đoạn cần viết, up tạm
                kinds = {k for k, _, _ in jobs}
                # tổng quan / thông tin cá nhân cần nhìn mọi giai đoạn; còn lại chỉ cần nhật ký giai đoạn đang viết
                need = ps if kinds & {"overview", "facts"} else [ps[i] for kind, i, _ in jobs if kind == "period"]
                log("Đang dựng nhật ký từng giai đoạn...")
                temp = hoso.build_digests(lines, need or ps[-1:], self.pp("tmp_digest", pid=pid), name)
            log(f"{len(ps)} giai đoạn; cần viết {len(jobs)} phần")
            self.nlm.last_error = ""
            prof = self.prof_of(pid)
            try:
                with self.chat_lock(pid):   # chờ câu chat đang dở trả lời xong rồi mới tắt chế độ đóng vai
                    prof["prompt_v"] = None   # tắt app / rớt mạng giữa chừng: lượt chat sau tự cài lại hướng dẫn đóng vai
                    save_settings(self.s)
                    answers = self.nlm.ask_neutral(nb, [q for _, _, q in jobs], restore, log, temp_files=temp)
                    if self.nlm.restored:
                        prof["prompt_v"] = PROMPT_V
                        save_settings(self.s)
            finally:
                import shutil
                shutil.rmtree(self.pp("tmp_digest", pid=pid), ignore_errors=True)
            asked = sum(a is not None for a in answers) + (1 if None in answers else 0)
            today = datetime.date.today().isoformat()
            self.s["usage"] = {today: self.s.get("usage", {}).get(today, 0) + asked}
            log("Đang kiểm chứng câu trích và ngày với tin gốc...")
            ver = hoso.Verifier(lines)
            overview = old["overview"]
            sections = [old["periods"].get(hoso._key(p)) for p in ps]
            meta = dict(plan["meta"])
            for (kind, i, _), a in zip(jobs, answers):
                if a is None:
                    continue
                a = hoso._clean(a)
                if kind == "overview":
                    overview = ver.fix_answer(a)
                elif kind == "period":
                    sections[i] = ver.fix_answer(a, ps[i])
                else:
                    meta["facts"] = ver.fix_answer(a)
            doc, now, missing = hoso.assemble(name, partner, plan["tl"], ps, overview, sections, lines)
            prev = meta.get("verify", {}) if not restart else {}
            stats = {k: prev.get(k, 0) + ver.stats.get(k, 0) for k in set(prev) | set(ver.stats)}
            meta.update(created=datetime.datetime.now().isoformat(timespec="seconds"), verify=stats, now=now, missing=missing)
            with open(self.pp("hoso_meta.json", pid=pid), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
            self._save_hoso(pid, nb, doc, log)
            if missing:
                raise RuntimeError(f"Hết lượt chat giữa chừng: đã lưu phần viết được, còn thiếu {missing} phần. "
                                   "Mai bấm \"Viết tiếp\" để viết nốt (không tốn lại lượt cho phần đã có).")
            log("Xong hồ sơ")
        self.start("hoso", fn, pid)

    def _hoso_files(self, pid, text):
        """Ghi hồ sơ tách theo giai đoạn vào thư mục nguồn -> danh sách file để up."""
        d = self.pp("sources", pid=pid)
        os.makedirs(d, exist_ok=True)
        for old in os.listdir(d):
            if old.startswith(hoso.HOSO_PREFIX):
                os.remove(os.path.join(d, old))
        paths = []
        for fname, content in hoso.split_files(text):
            path = os.path.join(d, fname)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            paths.append(path)
        return paths

    def _save_hoso(self, pid, nb, text, log):
        with open(self.pp("hoso.md", pid=pid), "w", encoding="utf-8") as f:
            f.write(text)
        paths = self._hoso_files(pid, text)
        log(f"Đang up hồ sơ ({len(paths)} file) lên notebook...")
        self._forget_files(pid, hoso.HOSO_PREFIX)
        self.nlm.replace_group(nb, hoso.HOSO_PREFIX, paths, log)
        save_settings(self.s)

    def save_hoso(self, text):
        nb, pid = self.nb_of(self.pid), self.pid
        if not nb:
            raise RuntimeError("Tạo bản sao (bước 3) trước đã")
        self.start("hoso_save", lambda log: (self._save_hoso(pid, nb, text, log), log("Đã lưu hồ sơ")), pid)

    def behavior(self, pid=None):
        return self._stats(pid).get("behavior") or {}

    def nudge_retriever(self, pid):
        key = pid + ":nudge"
        if key not in self._retrievers:
            path = self.pp("nudges.jsonl", pid=pid)
            ps = [json.loads(l) for l in open(path, encoding="utf-8")] if os.path.exists(path) else []
            self._retrievers[key] = Retriever(ps) if ps else None
        return self._retrievers[key]

    def chat_lock(self, pid):
        return self._chat_locks.setdefault(pid, threading.Lock())

    def chat(self, history, new_chat, memo="", kind="reply", allow_seen=False, idle_min=0, who="", told=(), pid=None):
        pid = pid or self.pid
        with self.chat_lock(pid) if not self._writing_hoso(pid) else contextlib.nullcontext():
            if self._writing_hoso(pid):   # notebook đang ở chế độ thường, hỏi lúc này sẽ ra giọng trợ lý
                raise RuntimeError("Đang viết hồ sơ cho bản sao này, xong rồi mới chat được")
            return self._chat(pid, history, new_chat, memo, kind, allow_seen, idle_min, who, told)

    def _writing_hoso(self, pid):
        return self.task["running"] and self.task["name"] == "hoso" and self.task.get("pid") == pid

    def _chat(self, pid, history, new_chat, memo, kind, allow_seen, idle_min, who, told):
        nb, prof = self.nb_of(pid), self.prof_of(pid) if pid in self.s["profiles"] else {}
        if not nb:
            raise RuntimeError("Bản sao này chưa up dữ liệu lên NotebookLM (bước 3)")
        if not history or (kind == "reply" and history[-1]["role"] != "user"):
            raise RuntimeError("Tin nhắn trống")
        if prof.get("prompt_v") != PROMPT_V:  # bản cũ: cài lại persona
            self.nlm.set_prompt(nb, self.prompt(pid))
            prof["prompt_v"] = PROMPT_V
            save_settings(self.s)
        recent = "\n".join(m["text"] for m in history[-6:])
        bh = self.behavior(pid)
        laugh = self._stats(pid).get("pct_lines_with_laugh", 15)
        last_user = next((m["text"] for m in reversed(history) if m["role"] == "user"), "")
        n = pacing.target_lines(bh, last_user if kind == "reply" else "kể")  # số tin lượt này, theo phân bố thật + ngữ cảnh
        idx, qvec = self.index(pid), None
        if idx.ok:   # vector nghĩa của chuyện đang nói: câu mới nhất của người kia + 1 câu ngay trước cho đủ ngữ cảnh
            enc = semantic.get_encoder(DATA, log=lambda m: None)
            if enc is not None:
                import numpy as np
                cur = history[-1]["text"] if kind == "reply" else last_user
                prev = [l for m in history[-4:-1] for l in m["text"].split("\n") if l.strip()][-3:]
                v = enc.encode([" / ".join(l for l in cur.split("\n") if l.strip()), " / ".join(prev) or " "]).astype(np.float32)
                qvec = 0.75 * v[0] + (0.25 * v[1] if prev else 0)   # lượt mới nhất là chính, vài câu trước chỉ bổ nghĩa
                qvec /= max(float(np.linalg.norm(qvec)), 1e-9)
                # kỷ niệm: chấm riêng từng dòng có nội dung của lượt mới nhất (một lượt hay gồm vài ý: "nuôi mèo" + "cute vl")
                cl = [l for l in cur.split("\n") if len(l.split()) >= 3][-4:]
                multi = len([l for l in cur.split("\n") if l.strip()]) > 1
                qmem = np.vstack([qvec] + ([enc.encode(cl).astype(np.float32)] if cl and multi else []))
        mems = idx.memories(qmem, k=3, exclude=set(told or ())) if qvec is not None else []
        last_told = idx.mem_by_id.get((told or [None])[-1]) if idx.ok and told else None
        if kind == "nudge":
            nr = self.nudge_retriever(pid)
            examples, nudge_ex = [], (nr.search(recent + "\n" + memo, k=6) if nr else [])
        else:
            r = self.retriever(pid)
            examples, nudge_ex = (pacing.pick_examples(r.search(recent, k=14, qvec=qvec, index=idx), n) if r else []), []
        out = self.nlm.reply(nb, self.name_of(pid), history, examples, new_chat, memo, kind=kind, behavior=bh,
                             allow_seen=allow_seen, nudge_examples=nudge_ex, idle_min=idle_min,
                             now=self.hoso_meta(pid).get("now", ""), who=who[:200], target_lines=n, laugh_pct=laugh,
                             memories=mems, last_told=last_told)
        out["told"] = out.pop("ke", None)   # client nhớ đã kể chuyện nào trong cuộc chat này -> lượt sau không kể lại
        out["lines"] = pacing.tame(out.get("lines") or [], history, laugh)  # cười đúng tỉ lệ thật, bớt lặp từ mở đầu
        if out.pop("refused") and kind == "reply":
            # Google chặn nội dung -> lảng đi bằng câu rep cụt quen thuộc của chính người đó, khỏi lộ giọng trợ lý
            import random
            fill = [w for w in bh.get("fillers", []) if len(w) <= 6] or ["thôi", "?"]
            out["lines"] = [random.choice([":))", "thôi bỏ đi :))", random.choice(fill)])]
        today = datetime.date.today().isoformat()
        self.s["usage"] = {today: self.s.get("usage", {}).get(today, 0) + 1}
        save_settings(self.s)
        return out


def pick_paths(kind):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if kind == "folder":
            p = filedialog.askdirectory(title="Chọn thư mục tải về từ Facebook (đã giải nén, hoặc chứa các file .zip)")
            return [p] if p else []
        return list(filedialog.askopenfilenames(title="Chọn các file .zip tải về từ Facebook",
                                                filetypes=[("Zip", "*.zip"), ("Tất cả", "*.*")]))
    finally:
        root.destroy()


def make_handler(app, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _upload_file(self, n):
            """Kéo thả file vào trang: trình duyệt không cho biết đường dẫn thật -> nhận nội dung, lưu vào data/uploads."""
            from urllib.parse import parse_qs, urlsplit
            name = os.path.basename((parse_qs(urlsplit(self.path).query).get("name") or ["upload.zip"])[0])
            if not name.lower().endswith(".zip"):
                self.rfile.read(n)
                return self._send(400, {"error": "Chỉ nhận file .zip"})
            os.makedirs(P("uploads"), exist_ok=True)
            dst = P("uploads", name)
            with open(dst + ".part", "wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left > 0:
                os.remove(dst + ".part")
                return self._send(400, {"error": "Tải lên bị ngắt giữa chừng"})
            os.replace(dst + ".part", dst)
            self._send(200, {"path": dst})

        def _host_ok(self):
            return self.headers.get("Host") in allowed_hosts  # chặn DNS rebinding

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            if self.path in ("/", "/index.html"):
                html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read().replace("__TOKEN__", TOKEN)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if self.path == "/api/state":
                return self._send(200, app.state())
            m = re.match(r"^/avatar/(self|p_[0-9a-f]{10})(\?.*)?$", self.path)
            if m:
                path = P("profiles", m.group(1), "avatar.jpg")
                if os.path.exists(path):
                    raw = open(path, "rb").read()
                    ctype = "image/png" if raw[:4] == bytes([0x89, 0x50, 0x4E, 0x47]) else "image/webp" if raw[8:12] == b"WEBP" else "image/jpeg"
                    return self._send(200, raw, ctype)
            self._send(404, {"error": "not found"})

        def do_POST(self):
            # chỉ trang của chính app (có token) mới gọi được -> web lạ không lợi dụng được localhost
            if not self._host_ok() or self.headers.get("X-MessClone") != TOKEN:
                return self._send(403, {"error": "forbidden"})
            n = int(self.headers.get("Content-Length") or 0)
            if self.path.startswith("/api/upload_file"):
                return self._upload_file(n)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                route = self.path
                if route == "/api/pick":
                    return self._send(200, {"paths": pick_paths(body.get("kind"))})
                if route == "/api/inspect":
                    return self._send(200, fbexport.inspect(body.get("paths") or []))
                if route == "/api/process":
                    app.do_process(body["paths"], body.get("me") or None)
                elif route == "/api/login":
                    app.do_login(bool(body.get("fresh")))
                elif route == "/api/clone":
                    app.do_clone(body["name"])
                elif route == "/api/select":
                    app.select(body["pid"])
                elif route == "/api/hoso":
                    app.do_hoso(bool(body.get("restart")))
                elif route == "/api/hoso_save":
                    app.save_hoso(body.get("text", ""))
                elif route == "/api/avatar":
                    app.set_avatar(body["pid"], body.get("data"))
                elif route == "/api/delete_profile":
                    app.delete_profile(body["pid"], remote=bool(body.get("remote")))
                elif route == "/api/upload":
                    app.do_upload(body.get("pid") or None)
                elif route == "/api/about":
                    app.do_about(body.get("text", ""))
                elif route == "/api/chat":
                    return self._send(200, app.chat(body["history"], bool(body.get("new_chat")), body.get("memo") or "",
                                                    kind="nudge" if body.get("kind") == "nudge" else "reply",
                                                    allow_seen=bool(body.get("allow_seen")),
                                                    idle_min=int(body.get("idle_min") or 0),
                                                    who=str(body.get("who") or ""),
                                                    told=[str(x) for x in (body.get("told") or [])][-50:],
                                                    pid=body.get("pid") or None))
                else:
                    return self._send(404, {"error": "not found"})
                self._send(200, {"ok": True})
            except Exception as e:
                msg = friendly_error(e)
                self._send(400, {"error": msg})
    return H


def free_port(start=8765):
    for p in range(start, start + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("Không tìm được cổng trống")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(App(), port))
    url = f"http://127.0.0.1:{port}/"
    print(f"MessClone đang chạy: {url}  (đóng cửa sổ này để tắt)", flush=True)
    if not os.environ.get("MESSCLONE_NO_BROWSER"):
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
