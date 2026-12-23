"""Cho bản sao bớt "đều đều": số tin mỗi lượt lấy theo phân bố thật + ngữ cảnh, cười đúng tỉ lệ thật,
không mở đầu lặp một từ, ví dụ mẫu đa dạng độ dài. Mọi thứ chạy trên máy, không tốn lượt chat."""
import math, random, re

# mặt buồn ":(" không phải cười, đừng thêm vào đây
LAUGH_RE = re.compile(r"(:\)+|=\)+|:v|:D|xD|\bk{2,}\b|\bha(ha)+\b|\bhi(hi)+\b|😂|🤣|😆)", re.I)
TRAIL_LAUGH_RE = re.compile(r"\s*(?:" + LAUGH_RE.pattern + r")+\s*$", re.I)
OPENERS = ("à", "ừ", "ờ", "ok", "oke", "okk", "hmm", "ủa", "ê", "ơ", "thế", "vậy", "uk", "ừm")
ASK_RE = re.compile(r"\?|\b(sao|kể|thế nào|như nào|ntn|vì sao|tại sao|ra sao|là gì|cái gì|làm gì|ở đâu|bao giờ|khi nào|"
                    r"giải thích|chi tiết|kể đi|nói đi|kể nghe|thế à|vậy à)\b", re.I)


def target_lines(behavior, last_user, rnd=random):
    """Số tin bản sao nên nhắn lượt này: bốc theo phân bố thật của người đó, rồi nghiêng theo tin người kia vừa gửi."""
    dist = {int(k): v for k, v in (behavior.get("lines_per_turn") or {}).items()} or {1: .55, 2: .27, 3: .1, 4: .05, 5: .03}
    words = len(re.findall(r"\w+", last_user))
    n_lines = len([l for l in last_user.splitlines() if l.strip()])
    low = words <= 2 or last_user.strip().startswith("[")             # "ok", "ừ", sticker, ảnh
    high = bool(ASK_RE.search(last_user)) or words >= 15 or n_lines >= 3  # câu hỏi mở, kể chuyện dài
    w = {}
    for k, v in dist.items():
        f = 1.0
        if low:
            f = 2.5 if k == 1 else 0.5 / k
        elif high:
            f = 0.6 if k == 1 else 1.0 + 0.6 * k
        w[k] = v * f
    ks = sorted(w)
    n = rnd.choices(ks, weights=[w[k] for k in ks])[0]
    return min(8, n + (rnd.randint(0, 2) if n >= 6 else 0))  # "6+" trong thống kê nghĩa là 6 trở lên


def pick_examples(examples, n, k=8):
    """Ví dụ đa dạng: vài ví dụ có độ dài gần n (để model thấy nhắn n tin trông thế nào) + phần còn lại giữ thứ tự liên quan."""
    near = [p for p in examples if abs(len(p["reply"]) - n) <= 1][:max(2, k // 2)]
    rest = [p for p in examples if p not in near]
    out = (near + rest)[:k]
    return sorted(out, key=lambda p: p.get("ts") or 0)


def tame(lines, history, laugh_pct, rnd=random):
    """Sửa sau khi model trả về: cười không vượt tỉ lệ thật (tính cả mấy lượt trước), không mở đầu lặp một từ."""
    if not lines:
        return lines
    prev = [l for m in history[-12:] if m["role"] == "me" for l in m["text"].splitlines() if l.strip()]
    target = max(0.05, laugh_pct / 100.0)
    allowed = math.ceil(target * (len(prev[-15:]) + len(lines)) * 1.25) - sum(bool(LAUGH_RE.search(l)) for l in prev[-15:])
    out = []
    for l in lines:
        if LAUGH_RE.search(l):
            if allowed > 0:
                allowed -= 1
            else:
                stripped = TRAIL_LAUGH_RE.sub("", l).strip()
                if stripped:          # có chữ: bỏ cái cười ở cuối
                    l = stripped
                elif out:             # cả tin chỉ là ":))" mà đã quá tỉ lệ: bỏ hẳn tin đó
                    continue
        out.append(l)
    # mở đầu bằng cùng một từ đệm như lượt trước ("à ...", "ừ ...") -> bỏ từ đệm cho đỡ lặp
    last_turn = next((m["text"] for m in reversed(history) if m["role"] == "me"), "")
    first_prev = (last_turn.split() or [""])[0].lower().strip(",.")
    words = out[0].split() if out else []
    if words and first_prev in OPENERS and words[0].lower().strip(",.") == first_prev and len(words) > 1:
        out[0] = " ".join(words[1:])
    return out or lines[:1]
