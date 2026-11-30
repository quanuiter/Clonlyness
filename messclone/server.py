"""Server web chạy trên máy (chỉ nghe 127.0.0.1) + giao diện ở web/index.html."""
import datetime, json, os, secrets, socket, subprocess, sys, threading, traceback, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import fbexport, persona, sources
from .nlm import NLM, login_cmd, persona_prompt
from .retrieval import Retriever, load_pairs

FROZEN = getattr(sys, "frozen", False)  # đang chạy bản .exe đóng gói bằng PyInstaller
# bản exe: dữ liệu để cạnh file exe; bản chạy từ mã nguồn: thư mục data/ trong repo
ROOT = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("MESSCLONE_DATA", os.path.join(ROOT, "data"))
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PROMPT_V = 4
TOKEN = secrets.token_hex(16)
P = lambda *a: os.path.join(DATA, *a)


def load_settings():
    try:
        return json.load(open(P("settings.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    os.makedirs(DATA, exist_ok=True)
    tmp = P("settings.json.tmp")
    json.dump(s, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, P("settings.json"))


class App:
    def __init__(self):
        self.s = load_settings()
        self.nlm = NLM()
        self.task = {"name": None, "running": False, "log": [], "error": None}
        self.lock = threading.Lock()
        self._retriever = None

    # ---------- tác vụ chạy nền (xử lý file, đăng nhập, up nguồn) ----------
    def start(self, name, fn):
        with self.lock:
            if self.task["running"]:
                raise RuntimeError("Đang bận việc khác, chờ chút")
            self.task = {"name": name, "running": True, "log": [], "error": None}

        def log(msg):
            self.task["log"] = (self.task["log"] + [str(msg)])[-200:]

        def run():
            try:
                fn(log)
            except Exception as e:
                traceback.print_exc()
                self.task["error"] = str(e) or type(e).__name__
            finally:
                self.task["running"] = False
        threading.Thread(target=run, daemon=True).start()

    @property
    def name(self):
        if not self.s.get("me") and os.path.exists(P("stats.json")):
            self.s["me"] = json.load(open(P("stats.json"), encoding="utf-8")).get("me")
        return self.s.get("name") or persona.first_name(self.s.get("me"))

    @property
    def retriever(self):
        if self._retriever is None and os.path.exists(P("pairs.jsonl")):
            self._retriever = Retriever(load_pairs(P("pairs.jsonl")))
        return self._retriever

    def about_text(self):
        try:
            return open(P("about.md"), encoding="utf-8").read()
        except OSError:
            return (f"# Về {self.name}\n\n"
                    "<!-- Viết vài dòng về bạn: học/làm ở đâu, thích gì, dạo này bận gì, bạn thân là ai...\n"
                    "Bản sao chỉ nói chuyện đời bạn theo những gì có ở đây và trong tin nhắn. Đừng ghi SĐT, địa chỉ, mật khẩu. -->\n\n"
                    "- Học / làm: \n- Sở thích: \n- Dạo này: \n")

    def state(self):
        st = None
        if os.path.exists(P("stats.json")):
            d = json.load(open(P("stats.json"), encoding="utf-8"))
            st = {k: d.get(k) for k in ("me", "me_candidates", "threads_used", "groups", "pairs", "my_lines", "processed_at")}
        today = datetime.date.today().isoformat()
        return {"stats": st, "name": self.name if st else None, "account": self.s.get("account"),
                "notebook_id": self.s.get("notebook_id"), "uploaded_at": self.s.get("uploaded_at"),
                "uploaded_for": self.s.get("uploaded_for"), "about": self.about_text(),
                "used_today": self.s.get("usage", {}).get(today, 0), "task": self.task,
                "persona": open(P("persona.md"), encoding="utf-8").read() if os.path.exists(P("persona.md")) else ""}

    # ---------- các bước ----------
    def do_process(self, paths, me=None):
        def fn(log):
            stats = fbexport.process(paths, DATA, me=me, log=log)
            self.s.update(me=stats["me"], name=persona.first_name(stats["me"]), export_paths=paths)
            save_settings(self.s)
            with open(P("persona.md"), "w", encoding="utf-8") as f:
                f.write(persona.build(stats, self.name))
            self._retriever = None
            log("Đang dựng bộ tìm ví dụ...")
            _ = self.retriever
            log("Xong bước 1")
        self.start("process", fn)

    def do_login(self, fresh=False):
        def fn(log):
            if not fresh:
                log("Kiểm tra cookie có sẵn...")
                acc = self.nlm.check()
                if acc:
                    self.s["account"] = acc
                    save_settings(self.s)
                    return log(f"Đã đăng nhập sẵn: {acc}")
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
            self.s["account"] = acc
            save_settings(self.s)
            log(f"Đã đăng nhập: {acc}")
        self.start("login", fn)

    def do_upload(self):
        def fn(log):
            if not os.path.exists(P("pairs.jsonl")):
                raise RuntimeError("Chưa xử lý file Facebook (bước 1)")
            log("Đang dựng file nguồn...")
            about = self.about_text() + "\n\n" + open(P("persona.md"), encoding="utf-8").read()
            files = sources.build(P("pairs.jsonl"), P("sources"), about, self.name)
            log(f"{len(files)} file, {sum(os.path.getsize(f) for f in files) / 1e6:.1f}MB. Đang up lên NotebookLM...")
            prompt = persona_prompt(self.name, open(P("persona.md"), encoding="utf-8").read())
            nb = self.nlm.setup(self.s.get("notebook_id"), files, prompt, log)
            self.s.update(notebook_id=nb, uploaded_at=datetime.datetime.now().isoformat(timespec="seconds"),
                          uploaded_for=self.s.get("me"), prompt_v=PROMPT_V)
            save_settings(self.s)
            log("Xong! Qua tab Chat để nói chuyện.")
        self.start("upload", fn)

    def do_about(self, text):
        os.makedirs(DATA, exist_ok=True)
        with open(P("about.md"), "w", encoding="utf-8") as f:
            f.write(text)
        nb = self.s.get("notebook_id")
        if nb and os.path.isdir(P("sources")):
            def fn(log):
                path = P("sources", "00_ve_toi.md")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text + "\n\n" + open(P("persona.md"), encoding="utf-8").read())
                log("Đang cập nhật 'Về tôi' lên notebook...")
                self.nlm.update_about(nb, path)
                log("Đã cập nhật")
            self.start("about", fn)

    def chat(self, history, new_chat, memo=""):
        nb = self.s.get("notebook_id")
        if not nb:
            raise RuntimeError("Chưa up dữ liệu lên NotebookLM (bước 3)")
        if not history or history[-1]["role"] != "user":
            raise RuntimeError("Tin nhắn trống")
        if self.s.get("prompt_v") != PROMPT_V:  # bản cũ: cài lại persona (có thêm phần memo)
            self.nlm.set_prompt(nb, persona_prompt(self.name, open(P("persona.md"), encoding="utf-8").read()))
            self.s["prompt_v"] = PROMPT_V
            save_settings(self.s)
        recent = "\n".join(m["text"] for m in history[-6:])
        examples = self.retriever.search(recent, k=8) if self.retriever else []
        lines, memo = self.nlm.reply(nb, self.name, history, examples, new_chat, memo)
        today = datetime.date.today().isoformat()
        self.s["usage"] = {today: self.s.get("usage", {}).get(today, 0) + 1}
        save_settings(self.s)
        return {"lines": lines, "memo": memo}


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
            self._send(404, {"error": "not found"})

        def do_POST(self):
            # chỉ trang của chính app (có token) mới gọi được -> web lạ không lợi dụng được localhost
            if not self._host_ok() or self.headers.get("X-MessClone") != TOKEN:
                return self._send(403, {"error": "forbidden"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                route = self.path
                if route == "/api/pick":
                    return self._send(200, {"paths": pick_paths(body.get("kind"))})
                if route == "/api/process":
                    app.do_process(body["paths"], body.get("me") or None)
                elif route == "/api/login":
                    app.do_login(bool(body.get("fresh")))
                elif route == "/api/upload":
                    app.do_upload()
                elif route == "/api/about":
                    app.do_about(body.get("text", ""))
                elif route == "/api/chat":
                    return self._send(200, app.chat(body["history"], bool(body.get("new_chat")), body.get("memo") or ""))
                else:
                    return self._send(404, {"error": "not found"})
                self._send(200, {"ok": True})
            except Exception as e:
                msg = str(e) or type(e).__name__
                if "RateLimit" in type(e).__name__ or "429" in msg:
                    msg = "Hết lượt chat NotebookLM hôm nay (tài khoản free ~50 lượt/ngày). Mai quay lại nhé."
                elif "Auth" in type(e).__name__:
                    msg = "Cookie hết hạn, vào tab Cài đặt bấm Đăng nhập lại."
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
