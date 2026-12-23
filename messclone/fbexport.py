"""Đọc file tải về từ Facebook (Messenger, định dạng JSON), ẩn danh, cắt thành các cặp "người ta nói -> mình rep".

Nhận: thư mục đã giải nén, một hoặc nhiều file .zip, hoặc thư mục chứa các file .zip.
"""
import glob, json, math, os, re, statistics, time, zipfile
from collections import Counter, defaultdict
from datetime import datetime

BURST_GAP_MS = 5 * 60 * 1000          # tin liên tiếp cùng người trong 5 phút = 1 lượt
MAX_REPLY_GAP_MS = 6 * 3600 * 1000    # rep sau quá 6 tiếng thì không tính là cặp hỏi-đáp
SKIP_THREADS = ("metaai_", "messenger_")
CTX_TURNS = 8
PAUSE_MS = 30 * 60 * 1000             # lặng >30 phút: đánh dấu "một lúc sau"
NEW_TOPIC_GAP_MS = 3 * 3600 * 1000    # lặng >3 tiếng: chuyện khác, cắt ngữ cảnh
MSG_FILE_RE = re.compile(r"(?:^|/)([^/]+)/message_\d+\.json$")

SYSTEM_PATTERNS = re.compile(
    r"(đã gửi một|đã gửi \d+|đã thả|đã bày tỏ cảm xúc|đã thu hồi|đã đặt biệt danh|"
    r"đã đổi tên nhóm|đã thêm .* vào nhóm|đã rời khỏi nhóm|đã xóa .* khỏi nhóm|đã ghim|"
    r"đã bắt đầu cuộc gọi|cuộc gọi kết thúc|đã bỏ lỡ cuộc gọi|đã trả lời|"
    r"sent an attachment|sent a photo|sent a sticker|reacted .* to your message|"
    r"unsent a message|missed your call|started a call|named the group|"
    r"changed the group photo|set the nickname|set your nickname|set (?:his|her|their) own nickname|"
    r"cleared (?:the|your|his|her|their) nickname|pinned a message|joined the chat|"
    r"reacted .+ to a message|the chat has been named|removed the chat description|"
    r"changed the chat|left the group|added .+ to the group|removed .+ from the group|"
    r"created the group|turned on|turned off|the video chat ended|joined the video chat|"
    r"missed a call|missed a video call|missed an audio call|you called|called you|the call ended|call ended|"
    r"cuộc gọi video đã kết thúc|đã gọi cho bạn|bạn đã gọi cho|cuộc gọi thoại đã kết thúc|đã gọi video cho)",
    re.I,
)
CURSES = ["đm", "dm", "đkm", "đcm", "dcm", "vl", "vcl", "vkl", "vãi", "đéo", "deo", "địt",
          "lồn", "lol", "cặc", "cc", "clm", "đmm", "vđ", "ml", "cl", "fuck", "shit", "wtf"]
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]")
PHONE_RE = re.compile(r"(\+84|\b0)\d[\d .-]{7,11}\d\b")
LONGNUM_RE = re.compile(r"(?<![\d.,])\d(?:[ .-]?\d){7,18}(?![\d.,])")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
TOKEN_RE = re.compile(r"[\wÀ-ỹ]+", re.U)


class ExportError(Exception):
    pass


def fix(s):
    """Facebook lưu UTF-8 dưới dạng latin-1 escape -> sửa lại tiếng Việt."""
    if not isinstance(s, str):
        return s
    try:
        return s.encode("latin1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _expand(paths):
    """Thư mục chứa toàn file zip -> danh sách zip; còn lại giữ nguyên."""
    out = []
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p.strip().strip('"')))
        if not os.path.exists(p):
            raise ExportError(f"Không thấy: {p}")
        if os.path.isdir(p):
            # thư mục có thể chứa cả bản đã giải nén lẫn các file .zip (vd bản chat mã hoá messages.zip):
            # đọc cả hai, bỏ zip nào đã có thư mục giải nén cùng tên bên cạnh
            subdirs = {d.lower() for d in os.listdir(p) if os.path.isdir(os.path.join(p, d))}
            zips = [z for z in glob.glob(os.path.join(p, "*.zip"))
                    if os.path.splitext(os.path.basename(z))[0].lower() not in subdirs]
            out.append(p)
            out += zips
        else:
            out.append(p)
    return out


SECURE_PREFIX = "secure::"   # đoạn chat từ bản tải "bộ nhớ chat mã hoá" (Message storage / secure storage)
OWNER_FALLBACK = "Tôi"


def _is_secure_json(raw):
    """Bản tải chat mã hoá đầu cuối: mỗi đoạn chat 1 file Tên_số.json, có participants/threadName/messages."""
    head = raw[:4000]
    return b'"threadName"' in head and b'"participants"' in head and b'"messages"' in head


def iter_message_files(paths):
    """-> (id đoạn chat, nội dung JSON) cho mọi file tin nhắn, kể cả nằm trong zip.
    Gồm file message_N.json của bản tải Facebook thường, và file Tên_số.json của bản tải chat mã hoá (id có tiền tố secure::)."""
    html_seen = False
    for p in _expand(paths):
        if os.path.isdir(p):
            for f in glob.iglob(os.path.join(p, "**", "*.*"), recursive=True):
                g = f.replace("\\", "/")
                if g.endswith(".html") and "/message_" in g:
                    html_seen = True
                m = MSG_FILE_RE.search(g)
                if m:
                    with open(f, "rb") as fh:
                        yield m.group(1), fh.read()
                elif g.endswith(".json") and os.path.getsize(f) < 200_000_000:
                    with open(f, "rb") as fh:
                        raw = fh.read()
                    if _is_secure_json(raw):
                        yield SECURE_PREFIX + os.path.basename(g)[:-5], raw
        elif zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                for info in z.infolist():
                    name = info.filename
                    if name.endswith(".html") and "/message_" in name:
                        html_seen = True
                    m = MSG_FILE_RE.search(name)
                    if m:
                        yield m.group(1), z.read(name)
                    elif name.endswith(".json") and info.file_size < 200_000_000:
                        raw = z.read(name)
                        if _is_secure_json(raw):
                            yield SECURE_PREFIX + name.rsplit("/", 1)[-1][:-5], raw
        else:
            raise ExportError(f"Không phải thư mục hay file .zip: {p}")
    if html_seen:
        yield None, b"__HTML__"


def inspect(paths):
    """Kiểm tra nhanh trước khi xử lý: mỗi file/thư mục có bao nhiêu file tin nhắn (cả bản chat mã hoá)."""
    items, total, html = [], 0, False
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p.strip().strip('"')))
        it = {"path": p, "name": os.path.basename(p) or p, "is_dir": os.path.isdir(p),
              "size": os.path.getsize(p) if os.path.isfile(p) else None, "msg_files": 0, "secure": 0, "error": None}
        try:
            if not os.path.exists(p):
                raise ExportError("Không tồn tại")
            if os.path.isfile(p) and not p.lower().endswith(".zip"):
                raise ExportError("Không phải file .zip")
            if not os.path.isdir(p) and not zipfile.is_zipfile(p):
                raise ExportError("File .zip bị hỏng hoặc chưa tải xong")
            for q in _expand([p]):  # chỉ đếm tên file message_N; file .json khác mới đọc thử xem có phải bản chat mã hoá
                if os.path.isdir(q):
                    entries = [(f.replace("\\", "/"), os.path.getsize(f), lambda f=f: open(f, "rb").read(4000))
                               for f in glob.iglob(os.path.join(q, "**", "*.*"), recursive=True)]
                else:
                    z = zipfile.ZipFile(q)
                    entries = [(i.filename, i.file_size, lambda n=i.filename, z=z: z.open(n).read(4000)) for i in z.infolist()]
                for name, size, head in entries:
                    html |= name.endswith(".html") and "/message_" in name
                    if MSG_FILE_RE.search(name):
                        it["msg_files"] += 1
                    elif name.endswith(".json") and size < 200_000_000 and _is_secure_json(head()):
                        it["msg_files"] += 1
                        it["secure"] += 1
        except (ExportError, OSError, zipfile.BadZipFile) as e:
            it["error"] = str(e)
        total += it["msg_files"]
        items.append(it)
    return {"items": items, "msg_files": total, "html_only": html and not total}


def _moj(s):
    """Bản chat mã hoá lưu UTF-8 chuẩn; đổi về kiểu lỗi mã hoá của bản Facebook thường để mọi chỗ dùng chung fix()."""
    return s.encode("utf-8").decode("latin1") if isinstance(s, str) else s


def _secure_messages(d):
    out = []
    for m in d.get("messages", []):
        typ = m.get("type")
        msg = {"sender_name": _moj(m.get("senderName", "")), "timestamp_ms": m.get("timestamp", 0),
               "is_unsent": bool(m.get("isUnsent")) or typ == "placeholder",
               "reactions": [{"reaction": _moj(r.get("reaction", "")), "actor": _moj(r.get("actor", ""))}
                             for r in m.get("reactions", [])]}
        if typ in ("text", "link") and m.get("text"):
            msg["content"] = _moj(m["text"])
        elif typ == "media" or m.get("media"):
            msg["photos"] = [{}]
        out.append(msg)
    return out


def load_threads(paths, log=print):
    threads = defaultdict(lambda: {"participants": set(), "messages": [], "title": ""})
    secure = {}
    n_files, html = 0, False
    for tid, raw in iter_message_files(paths):
        if tid is None:
            html = True
            continue
        if tid.startswith(SKIP_THREADS):
            continue
        d = json.loads(raw)
        if tid.startswith(SECURE_PREFIX):
            secure[tid] = {"participants": list(d.get("participants", [])),
                           "title": re.sub(r"_\d+$", "", d.get("threadName", "")), "messages": _secure_messages(d)}
        else:
            t = threads[tid]
            t["title"] = fix(d.get("title", ""))
            t["participants"].update(fix(x["name"]) for x in d.get("participants", []))
            t["messages"].extend(d.get("messages", []))
        n_files += 1
        if n_files % 25 == 0:
            log(f"Đã đọc {n_files} file tin nhắn...")

    if secure:
        # bản chat mã hoá để trống tên chủ tài khoản -> lấy tên người gửi nhiều nhất của bản thường, không có thì "Tôi"
        c = sender_counts(threads)
        owner = next((n for n, _ in c.most_common() if n and n not in ("Facebook user", "Người dùng Facebook")), OWNER_FALLBACK)
        by_people = {}
        for tid, t in threads.items():
            by_people.setdefault(frozenset(t["participants"]), tid)
        merged = 0
        for tid, st in secure.items():
            people = frozenset(owner if not n else n for n in st["participants"])
            for m in st["messages"]:
                if not m["sender_name"]:
                    m["sender_name"] = _moj(owner)
                for r in m["reactions"]:
                    if not r["actor"]:
                        r["actor"] = _moj(owner)
            dst = by_people.get(people)
            if dst:  # cùng người với một đoạn chat cũ -> nối thành một đoạn liền mạch
                threads[dst]["messages"].extend(st["messages"])
                merged += 1
            else:
                t = threads[tid]
                t["participants"].update(people)
                t["title"] = st["title"] if len(people) > 2 else ""
                t["messages"].extend(st["messages"])
        log(f"Bản chat mã hoá: {len(secure)} đoạn chat, nối {merged} đoạn vào chat cũ cùng người")

    if not threads:
        if html:
            raise ExportError("File tải về đang ở dạng HTML. Vào Facebook tải lại, chọn Định dạng: JSON.")
        raise ExportError("Không tìm thấy tin nhắn nào. Chọn đúng file/thư mục tải về từ Facebook.")
    log(f"Đọc xong {n_files} file, {len(threads)} đoạn chat")
    return threads


def sender_counts(threads):
    c = Counter()
    for t in threads.values():
        c.update(set(fix(m.get("sender_name", "")) for m in t["messages"]))
    return c


CAP_RE = re.compile(r"\b[^\W\d_a-z][^\W\d_]+\b")   # từ có thể viết hoa chữ đầu (lọc lại bằng isupper)


class Anonymizer:
    PREFIX = r"(@|\b(?:a|anh|chị|c|e|em|thg|thằng|bà|ông|con|cu|bé|ad|bro|ku|chú|cô|bác|bạn)\s+)"

    def __init__(self, me):
        self.me = me
        self.map, self.full, self.given = {}, {}, {}
        self._re = None
        parts = (me or "").split()
        if len(parts) >= 2:  # họ tên đầy đủ của chính "TÔI" trong tin nhắn -> chỉ để tên gọi
            self.full[me.lower()] = parts[-1]

    def alias(self, name):
        if name == self.me:
            return "TÔI"
        if name not in self.map:
            a = self.map[name] = f"Người{len(self.map) + 1}"
            parts = name.split()
            variants = {name}
            if len(parts) >= 2:
                variants.add(" ".join(parts[-2:]))
            for v in variants:
                if len(v.strip()) >= 2:
                    self.full.setdefault(v.lower(), a)
            if parts and len(parts[-1]) >= 2:  # tên riêng chỉ che khi gọi kiểu "a Vũ", "@Vũ"
                self.given.setdefault(parts[-1].lower(), a)
            self._re = None
        return self.map[name]

    def _compile(self):
        alt = lambda keys: "|".join(map(re.escape, sorted(keys, key=len, reverse=True))) or r"(?!x)x"
        self._re = (re.compile(r"\b(" + alt(self.full) + r")\b", re.I),
                    re.compile(self.PREFIX + r"(" + alt(self.given) + r")\b", re.I))

    def text(self, s):
        s = URL_RE.sub("[link]", s)
        s = EMAIL_RE.sub("[email]", s)
        s = PHONE_RE.sub("[sđt]", s)
        s = LONGNUM_RE.sub("[số]", s)  # số tài khoản, số thẻ, CCCD...
        if not self.full:
            return s
        if self._re is None:
            self._compile()
        full_re, given_re = self._re
        s = full_re.sub(lambda m: self.full[m.group(1).lower()], s)
        s = given_re.sub(lambda m: m.group(1) + self.given[m.group(2).lower()], s)
        return CAP_RE.sub(self._bare, s)

    def _bare(self, m):
        """Tên gọi đứng trơ, viết hoa giữa câu ("mai rủ Vũ đi") hoặc gọi thẳng ("Vũ ơi") -> che.
        Đầu câu thì máy tự viết hoa nên không chắc là tên; cạnh một từ viết hoa khác thì thường là địa danh (Hà Nội)."""
        w, s = m.group(0), m.string
        if not w[0].isupper():
            return w
        a = self.given.get(w.lower())
        if not a or w.lower() == "anh":   # "Anh" hầu hết là tiếng Anh / xưng hô
            return w
        before, after = s[:m.start()].rstrip(), s[m.end():].lstrip()
        if re.match(r"ơi\b", after, re.I):
            return a
        if not before or before[-1] in ".!?:;/\"(\n" or before.split()[-1][:1].isupper() or after[:1].isupper():
            return w
        return a


def group_name(title, n, anon):
    """Nhóm không đặt tên thì Facebook lấy tên thành viên làm tiêu đề -> thay bằng số."""
    if not title or re.search(r",| and \d* ?others?| and ", title):
        return f"Nhóm chat #{n}"
    return anon.text(title)


def msg_text(m):
    c = fix(m.get("content"))
    if c and not SYSTEM_PATTERNS.search(c):
        return c.strip()
    for key, tag in (("sticker", "[sticker]"), ("photos", "[ảnh]"), ("gifs", "[gif]"),
                     ("videos", "[video]"), ("audio_files", "[voice]")):
        if m.get(key):
            return tag
    return None


VN_WORD = re.compile(r"^[a-z0-9đàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+$")


def _timeline(months, words, name_toks):
    """Tóm số liệu theo thời gian: tin mỗi tháng, giai đoạn nhắn dày / thưa / im, từ khoá nổi bật từng nửa năm."""
    if not months:
        return {}
    keys = sorted(months)
    y0, m0 = map(int, keys[0].split("-"))
    y1, m1 = map(int, keys[-1].split("-"))
    allm = [f"{y}-{m:02d}" for y in range(y0, y1 + 1) for m in range(1, 13)
            if (y, m) >= (y0, m0) and (y, m) <= (y1, m1)]
    tot = [months[k][0] + months[k][1] if k in months else 0 for k in allm]
    nz = sorted(t for t in tot if t)
    med = nz[len(nz) // 2] if nz else 0
    # phân loại theo trung bình 3 tháng cho đỡ nhảy lung tung; "im" chỉ khi 0 tin từ 2 tháng liền trở lên
    labs = []
    for i, t in enumerate(tot):
        avg = sum(tot[max(0, i - 1):i + 2]) / len(tot[max(0, i - 1):i + 2])
        labs.append("dày" if avg >= 1.8 * med else "thưa" if avg <= 0.35 * med else "đều")
    for i, t in enumerate(tot):
        if t == 0 and ((i and tot[i - 1] == 0) or (i + 1 < len(tot) and tot[i + 1] == 0)):
            labs[i] = "im"
    phases, cur = [], None
    for k, t, lab in zip(allm, tot, labs):
        if cur and cur["kind"] == lab:
            cur["to"], cur["turns"] = k, cur["turns"] + t
        else:
            cur = {"kind": lab, "from": k, "to": k, "turns": t}
            phases.append(cur)
    df = Counter(w for c in words.values() for w in c)
    common = {w for w, _ in Counter({w: sum(c[w] for c in words.values()) for w in df}).most_common(150)}
    n = max(1, len(words))
    kw = {}
    for half, c in sorted(words.items()):
        sc = {w: f * math.log((n + 1) / df[w]) for w, f in c.items()
              if 3 <= len(w) <= 15 and VN_WORD.match(w) and not w.isdigit() and w not in common and w not in name_toks and not w.startswith("người")
              and f >= 3}
        kw[half] = [w for w, _ in sorted(sc.items(), key=lambda x: -x[1])[:10]]
    return {"months": {k: months[k] for k in keys}, "phases": phases, "keywords": kw, "median_turns": med,
            "first": keys[0], "last": keys[-1]}


NICK_RES = [  # (mẫu, ai đặt, đặt cho ai) - "owner" = chủ tài khoản tải file, "sender" = người gửi thông báo
    (re.compile(r"^You set your nickname to (.+?)\.?$"), "owner", "owner"),
    (re.compile(r"^You set the nickname for (.+?) to (.+?)\.?$"), "owner", 1),
    (re.compile(r"^.+? set your nickname to (.+?)\.?$"), "sender", "owner"),
    (re.compile(r"^.+? set (?:his|her|their) own nickname to (.+?)\.?$"), "sender", "sender"),
    (re.compile(r"^.+? set the nickname for (.+?) to (.+?)\.?$"), "sender", 1),
]


def _nickname_event(text, sender, owner, others):
    """'Con chó set your nickname to Gà fo4.' -> ('Duc Vuong', 'Nhật Quân', 'Gà fo4')."""
    for rx, who, whom in NICK_RES:
        m = rx.match(text.strip())
        if not m:
            continue
        setter = owner if who == "owner" else sender
        if whom == 1:  # "for X to Y": X có thể là biệt danh cũ -> nếu không khớp ai thì đoán là người còn lại trong chat riêng
            target = m.group(1) if m.group(1) in others or m.group(1) == owner else (others[0] if len(others) == 1 else m.group(1))
            nick = m.group(2)
        else:
            target = {"owner": owner, "sender": sender}[whom]
            nick = m.group(1)
        return setter, target, nick.strip().strip('"')
    return None


SELF_PRON = ("t", "tao", "tui", "tớ", "mình", "ta")
OTHER_PRON = ("m", "mày", "ông", "bà", "cậu", "ô", "bồ", "mi")


def _pronouns(tok_c):
    """Cách xưng hô hay dùng nhất (vd xưng 't' gọi 'm', hay 'tui'/'ông'), để prompt mỗi người một khác."""
    pick = lambda opts: max(opts, key=lambda w: tok_c.get(w, 0))
    s, o = pick(SELF_PRON), pick(OTHER_PRON)
    return {"self": s if tok_c.get(s) else None, "other": o if tok_c.get(o) else None}


def process(paths, out_dir, me=None, log=print, dm_only=False):
    """Đọc export -> ghi out_dir/pairs.jsonl + stats.json. Trả về stats.
    dm_only: chỉ lấy chat riêng (dùng khi clone người khác: chỉ học từ chat riêng giữa họ và chủ máy)."""
    threads = load_threads(paths, log)
    counts = sender_counts(threads)
    candidates = [n for n, _ in counts.most_common(8)
                  if n and n not in ("Facebook user", "Người dùng Facebook", "Facebook User")][:6]
    me = me or candidates[0]
    if me not in counts:
        raise ExportError(f"Không thấy ai tên '{me}' trong tin nhắn. Gợi ý: {', '.join(candidates)}")
    log(f"Bạn là: {me}. Đang ẩn danh và cắt cặp hỏi-đáp...")
    anon = Anonymizer(me)
    for t in threads.values():
        for n in t["participants"]:
            anon.alias(n)

    seen = set()  # cùng đoạn chat có thể nằm ở nhiều thư mục (inbox / archived / e2ee) -> bỏ tin trùng
    for tid in sorted(threads, key=lambda k: k):
        uniq = []
        for m in threads[tid]["messages"]:
            key = (m.get("sender_name"), m.get("timestamp_ms"), m.get("content"))
            if key not in seen:
                seen.add(key)
                uniq.append(m)
        threads[tid]["messages"] = uniq

    thread_no = {tid: n for n, tid in enumerate(sorted(threads))}
    pairs, my_turns, latencies, hours, per_thread = [], [], [], Counter(), {}
    people_pairs, people_dm = Counter(), Counter()  # mỗi người có bao nhiêu lượt "rep người khác" -> clone được ai
    # ---- hành vi (để giả lập nhịp nhắn tin) ----
    bh = {"msgs": 0, "unsent": 0, "burst_gaps": [], "lat_dm": [], "other_turns": 0, "reacted_turns": 0,
          "react_emoji": Counter(), "my_turns_dm": 0, "dbl_gaps": [], "dbl_examples": [], "openers": []}
    # ---- dòng thời gian: mỗi tháng [lượt mình, lượt người kia, mình mở chuyện, người kia mở chuyện]; từ khoá theo nửa năm ----
    tl_month = defaultdict(lambda: [0, 0, 0, 0])
    owner_acc = candidates[0]  # chủ tài khoản tải file (người gửi nhiều nhất)
    nicknames = []
    tl_words = defaultdict(Counter)
    name_toks = set()
    for tid, t in threads.items():
        turns = []
        for m in sorted(t["messages"], key=lambda m: m.get("timestamp_ms", 0)):
            sender = fix(m.get("sender_name", ""))
            if sender == me:
                bh["msgs"] += 1
                if m.get("is_unsent"):
                    bh["unsent"] += 1
            if m.get("is_unsent"):
                continue
            raw_c = fix(m.get("content")) or ""
            if "nickname" in raw_c and len(t["participants"]) == 2:
                ev = _nickname_event(raw_c, sender, owner_acc, [x for x in t["participants"] if x != owner_acc])
                if ev:
                    nicknames.append({"ts": m["timestamp_ms"], "thread": tid, "setter": ev[0], "target": ev[1], "nick": ev[2]})
            txt = msg_text(m)
            if not txt:
                continue
            anon.alias(sender)
            ts = m["timestamp_ms"]
            my_reacts = [fix(r.get("reaction", "")) for r in m.get("reactions", []) if fix(r.get("actor", "")) == me]
            if turns and turns[-1]["sender"] == sender and ts - turns[-1]["end"] <= BURST_GAP_MS:
                if sender == me:
                    bh["burst_gaps"].append((ts - turns[-1]["end"]) / 1000)
                turns[-1]["lines"].append(txt)
                turns[-1]["end"] = ts
                turns[-1]["reacts"] += my_reacts
            else:
                turns.append({"sender": sender, "lines": [txt], "start": ts, "end": ts, "reacts": my_reacts})

        senders = {x["sender"] for x in turns}
        is_group = len(t["participants"]) > 2 or len(senders) > 2
        for i in range(1, len(turns)):
            a, b = turns[i - 1], turns[i]
            if a["sender"] != b["sender"] and b["start"] - a["end"] <= MAX_REPLY_GAP_MS:
                people_pairs[b["sender"]] += 1
                if not is_group:
                    people_dm[b["sender"]] += 1
        mine = [x for x in turns if x["sender"] == me]
        if len(mine) < 5 or (dm_only and is_group):
            continue
        per_thread[thread_no[tid]] = {"type": "group" if is_group else "dm", "my_turns": len(mine)}
        if not name_toks:
            name_toks.update(w.lower() for n in anon.map for w in TOKEN_RE.findall(n))
            name_toks.update(w.lower() for w in TOKEN_RE.findall(me or ""))
        for i, tr in enumerate(turns):
            lt = time.localtime(tr["start"] / 1000)
            mk = time.strftime("%Y-%m", lt)
            mine_t = tr["sender"] == me
            opener = i == 0 or tr["start"] - turns[i - 1]["end"] > NEW_TOPIC_GAP_MS
            row = tl_month[mk]
            row[0 if mine_t else 1] += 1
            if opener:
                row[2 if mine_t else 3] += 1
            if mine_t or dm_only:  # bản thân: chỉ chữ của mình; clone 1 người: chữ của cả hai
                half = f"{lt.tm_year}-H{1 if lt.tm_mon <= 6 else 2}"
                tl_words[half].update(w.lower() for l in tr["lines"] if not l.startswith("[") for w in TOKEN_RE.findall(l))

        fmt = lambda p: ("TÔI" if p["sender"] == me else (anon.alias(p["sender"]) if is_group else "BẠN")) + ": " + \
            " / ".join(anon.text(l) for l in p["lines"])
        for i, tr in enumerate(turns):
            prev = turns[i - 1] if i else None
            gap = tr["start"] - prev["end"] if prev else None
            if tr["sender"] != me:
                if not is_group:
                    bh["other_turns"] += 1
                    if tr["reacts"]:
                        bh["reacted_turns"] += 1
                        bh["react_emoji"].update(tr["reacts"])
                continue
            if prev is None or gap > NEW_TOPIC_GAP_MS:  # mở chuyện sau khi im lâu
                if not is_group:
                    bh["openers"].append(" / ".join(anon.text(l) for l in tr["lines"]))
                continue
            if is_group:
                continue
            bh["my_turns_dm"] += 1
            if prev["sender"] == me and gap <= MAX_REPLY_GAP_MS:  # nhắn tiếp khi người kia chưa trả lời
                bh["dbl_gaps"].append(gap / 1000)
                ctx = [fmt(p) for p in turns[max(0, i - 3):i]]
                bh["dbl_examples"].append({"context": ctx, "reply": [anon.text(l) for l in tr["lines"]],
                                           "after_s": round(gap / 1000)})
            elif prev["sender"] != me and gap <= MAX_REPLY_GAP_MS:
                bh["lat_dm"].append(gap / 1000)

        for i, tr in enumerate(turns):
            if tr["sender"] != me:
                continue
            lines = [anon.text(l) for l in tr["lines"]]
            my_turns.append(lines)
            hours[datetime.fromtimestamp(tr["start"] / 1000).hour] += 1
            if i == 0 or turns[i - 1]["sender"] == me:
                continue
            gap = tr["start"] - turns[i - 1]["end"]
            if gap > MAX_REPLY_GAP_MS:
                continue
            latencies.append(gap / 1000)
            window = [turns[i - 1]]
            for k in range(i - 2, max(-1, i - 1 - CTX_TURNS), -1):
                if window[0]["start"] - turns[k]["end"] > NEW_TOPIC_GAP_MS:
                    break
                window.insert(0, turns[k])
            ctx = []
            for j, p in enumerate(window):
                if j and p["start"] - window[j - 1]["end"] > PAUSE_MS:
                    ctx.append("(... một lúc sau ...)")
                who = "TÔI" if p["sender"] == me else (anon.alias(p["sender"]) if is_group else "BẠN")
                ctx.append(f"{who}: " + " / ".join(anon.text(l) for l in p["lines"]))
            pairs.append({"type": "group" if is_group else "dm", "context": ctx,
                          "group": group_name(t["title"], thread_no[tid], anon) if is_group else "",
                          "thread": thread_no[tid], "reply": lines, "reply_after_s": round(gap / 1000),
                          "ts": tr["start"]})

    if len(pairs) < 50:
        raise ExportError(f"Chỉ được {len(pairs)} cặp hỏi-đáp, quá ít để bắt chước. Tải thêm tin nhắn (chọn khoảng thời gian dài hơn).")

    all_lines = [l for t in my_turns for l in t if not l.startswith("[")]
    tokens = [w.lower() for l in all_lines for w in TOKEN_RE.findall(l)]
    tok_c = Counter(tokens)
    n_lines = max(1, len(all_lines))
    lens = [len(TOKEN_RE.findall(l)) for l in all_lines] or [0]
    stats = {
        "me": me,
        "me_candidates": candidates,
        "threads_used": len(per_thread),
        "groups": sum(1 for v in per_thread.values() if v["type"] == "group"),
        "my_turns": len(my_turns),
        "my_lines": len(all_lines),
        "pairs": len(pairs),
        "words_per_line": {"mean": round(statistics.mean(lens), 2), "median": statistics.median(lens),
                           "p90": sorted(lens)[int(len(lens) * 0.9)]},
        "lines_per_turn_mean": round(statistics.mean(len(t) for t in my_turns), 2),
        "pct_lines_start_lowercase": round(100 * sum(l[:1].islower() for l in all_lines) / n_lines, 1),
        "pct_lines_end_with_period": round(100 * sum(l.endswith(".") for l in all_lines) / n_lines, 1),
        "pct_lines_with_question": round(100 * sum("?" in l for l in all_lines) / n_lines, 1),
        "pct_lines_no_diacritics": round(100 * sum(bool(TOKEN_RE.search(l)) and l.isascii() for l in all_lines) / n_lines, 1),
        "reply_latency_s_median": statistics.median(latencies) if latencies else None,
        "active_hours": dict(sorted(hours.items())),
        "top_words": tok_c.most_common(80),
        "top_bigrams": [(" ".join(k), v) for k, v in Counter(zip(tokens, tokens[1:])).most_common(40)],
        "pronouns": _pronouns(tok_c),
        # biệt danh đặt trong các chat riêng có "TÔI" (dữ kiện chính xác từ thông báo của Messenger)
        "nicknames": [dict(n, setter_alias=anon.map.get(n["setter"]), target_alias=anon.map.get(n["target"]),
                           nick=n["nick"], date=time.strftime("%m/%Y", time.localtime(n["ts"] / 1000))) for n in sorted(nicknames, key=lambda n: n["ts"])
                      if me in (n["setter"], n["target"]) and thread_no.get(n["thread"]) in per_thread],
        "top_one_word_replies": Counter(l.lower() for l in all_lines if len(TOKEN_RE.findall(l)) == 1).most_common(30),
        "curse_counts": {w: tok_c[w] for w in CURSES if tok_c[w]},
        "curse_per_100_lines": round(100 * sum(tok_c[w] for w in CURSES) / n_lines, 2),
        "top_emoji": Counter(e for l in all_lines for e in EMOJI_RE.findall(l)).most_common(15),
        "top_text_emoticons": Counter(e for l in all_lines
                                      for e in re.findall(r"[:;=x]+[)(dDpP3]+|=\)+|\^\^|<3", l)).most_common(10),
        "pct_lines_with_laugh": round(100 * sum(bool(re.search(r":\)\)|=\)\)|kk+|haha|hihi|=\)|:v|😂|🤣", l, re.I))
                                                for l in all_lines) / n_lines, 1),
        "processed_at": datetime.now().isoformat(timespec="seconds"),
        "date_range": [min((p["ts"] for p in pairs), default=0), max((p["ts"] for p in pairs), default=0)],
        # tên thật chỉ nằm trong stats.json trên máy (để chọn người clone), không bao giờ được up lên
        # clone người khác chỉ học từ chat riêng -> xếp theo số lượt rep trong chat riêng
        "people": [{"name": n, "pairs": people_pairs[n], "dm_pairs": c} for n, c in people_dm.most_common(60)
                   if n and n != me and n not in ("Facebook user", "Người dùng Facebook") and c >= 100][:40],
    }

    stats["timeline"] = _timeline(tl_month, tl_words, name_toks)

    def quant(xs):  # 11 mốc 0%,10%..100%: đủ để bốc ngẫu nhiên theo đúng phân bố
        xs = sorted(xs)
        return [round(xs[min(len(xs) - 1, int(k / 10 * len(xs)))], 1) for k in range(11)] if xs else None

    lat = bh["lat_dm"] if len(bh["lat_dm"]) >= 200 else latencies
    lpt = Counter(min(len(t), 6) for t in my_turns)
    stats["behavior"] = {
        "reply_s": quant(lat),
        "burst_gap_s": quant(bh["burst_gaps"]),
        "lines_per_turn": {k: round(v / max(1, len(my_turns)), 3) for k, v in sorted(lpt.items())},
        "unsent_rate": round(bh["unsent"] / max(1, bh["msgs"]), 4),
        "react_rate": round(bh["reacted_turns"] / max(1, bh["other_turns"]), 4),
        "react_emoji": [e for e, _ in bh["react_emoji"].most_common(5)],
        "double_text_rate": round(len(bh["dbl_gaps"]) / max(1, bh["my_turns_dm"]), 4),
        "double_text_s": quant(bh["dbl_gaps"]),
        "fillers": [w for w, c in stats["top_one_word_replies"] if not w.startswith("/")][:12],
    }
    os.makedirs(out_dir, exist_ok=True)
    rnd = __import__("random").Random(7)
    ex = [e for e in bh["dbl_examples"] if not all(l.startswith("[") for l in e["reply"])]
    with open(os.path.join(out_dir, "nudges.jsonl"), "w", encoding="utf-8") as f:
        for e in rnd.sample(ex, min(3000, len(ex))):
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    op = [o for o in bh["openers"] if not o.startswith("[")]
    with open(os.path.join(out_dir, "openers.json"), "w", encoding="utf-8") as f:
        json.dump(rnd.sample(op, min(500, len(op))), f, ensure_ascii=False)
    with open(os.path.join(out_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "pairs.jsonl"), "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    log(f"Xong: {len(per_thread)} đoạn chat, {len(pairs)} cặp hỏi-đáp")
    return stats
