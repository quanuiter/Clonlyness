# MessClone

Tạo một **bản sao AI nhắn tin giống bạn** từ tin nhắn Messenger cũ, hoặc clone bạn bè từ chat riêng giữa hai người. Giao diện chat như Messenger, chạy trên máy bạn. Không cần API key, không cần GPU, không fine-tune, không tốn tiền.

**Video hướng dẫn:** [youtu.be/y0Xpv17r3Ts](https://youtu.be/y0Xpv17r3Ts)

[![Video hướng dẫn MessClone](https://img.youtube.com/vi/y0Xpv17r3Ts/maxresdefault.jpg)](https://youtu.be/y0Xpv17r3Ts)

Cách hoạt động: tin nhắn của bạn được ẩn danh trên máy → up lên một notebook [NotebookLM](https://notebooklm.google.com) riêng trong tài khoản Google của bạn → mỗi lần chat, MessClone tìm vài lần bạn từng rep trong tình huống giống vậy, gửi kèm đoạn chat cho NotebookLM để nó trả lời đúng giọng bạn.

> ⚠️ **Đọc trước khi dùng**
> - MessClone dùng [notebooklm-py](https://github.com/teng-lin/notebooklm-py), một thư viện **không chính thức**, đăng nhập bằng cookie Google. Cách này trái điều khoản của Google; rủi ro bị chặn thấp nhưng **không phải bằng 0**. Nên dùng **tài khoản Google phụ**.
> - Tài khoản NotebookLM miễn phí giới hạn khoảng **50 lượt chat/ngày** (mỗi câu bản sao rep = 1 lượt). Mỗi câu mất ~10–20 giây.
> - Google đổi giao diện thì thư viện có thể hỏng tạm thời, chờ bản cập nhật.

## 1. Tải tin nhắn từ Facebook

**Nên tải cả hai bản dưới đây.** Từ khoảng giữa năm 2024, Messenger chuyển phần lớn chat riêng sang mã hoá đầu cuối, và các tin đó **không nằm trong bản A**. Chỉ tải bản A thì chat riêng thường bị cụt từ 2024, bản sao sẽ thiếu hẳn mấy năm gần đây.

### A. Lịch sử cũ + chat nhóm (Download your information)

1. Vào [Accounts Center → Your information and permissions → Download your information](https://accountscenter.facebook.com/info_and_permissions/dyi) → *Download or transfer information* → chọn tài khoản.
2. Chọn **Specific types of information** → chỉ tích **Messages**.
3. *Download to device* → **Date range: All time**, **Format: JSON** (bắt buộc, không chọn HTML), Media quality: Low.
4. Chờ Facebook báo xong (vài phút tới vài ngày), tải hết các file `.zip` về. **Không cần giải nén.**

### B. Chat mã hoá đầu cuối (Message storage)

1. Trong Messenger: **Settings → Privacy & safety → End-to-end encrypted chats → Message storage**.
2. Bật **Use secure storage** (đặt PIN) nếu chưa bật, để Messenger mở một lúc cho nó đồng bộ lịch sử chat.
3. Cũng trong mục đó, chọn **Download secure storage data**. Bạn sẽ nhận một file `messages.zip`.

Kéo **tất cả** file `.zip` của A và B vào bước 1 trong app. MessClone tự nhận ra hai định dạng và nối đoạn chat cùng người thành một mạch liền, tin trùng thì bỏ.

## 2. Chạy

### Windows (dễ nhất, không cần cài gì)

1. Vào mục [**Releases**](../../releases/latest), tải `MessClone-windows.zip` (~100MB), giải nén.
2. Bấm đúp `MessClone.exe`. Trình duyệt tự mở `http://127.0.0.1:8765`.

Tải bằng trình duyệt mà đứng ở khoảng 80-90MB: do đường mạng tới máy chủ file của GitHub chập chờn. Bấm tạm dừng rồi tiếp tục trong danh sách tải xuống để nối tiếp, hoặc đổi mạng (phát 4G từ điện thoại).

**Lên bản mới:** exe không tự cập nhật. Tải zip mới, giải nén, rồi chép thư mục `data/` từ bản cũ sang cạnh `MessClone.exe` mới là giữ nguyên bản sao, đoạn chat, cài đặt, khỏi xử lý lại.

Lần đầu Windows có thể hiện **"Windows protected your PC"** vì exe chưa có chữ ký số → bấm *More info → Run anyway*. Vài phần mềm diệt virus báo nhầm với exe đóng gói bằng PyInstaller; không yên tâm thì dùng cách chạy từ mã nguồn bên dưới (code mở, đọc được hết).

Dữ liệu nằm trong thư mục `data/` cạnh file exe. Cửa sổ đen là server, đóng nó là tắt app.

### Chạy từ mã nguồn (Windows / macOS / Linux)

Cần [Python 3.10+](https://www.python.org/downloads/) (Windows: tích *Add python.exe to PATH* khi cài).

- **Windows:** tải repo (*Code → Download ZIP*, giải nén), bấm đúp `run.bat`.
- **macOS / Linux:** `./run.sh`

Lần đầu mất vài phút để cài thư viện.

## 3. Dùng

Làm lần lượt 3 bước ở tab **Thiết lập**:

1. **Nhập tin nhắn**: chọn các file `.zip` vừa tải (hoặc thư mục chứa chúng) → *Xử lý*. Kiểm tra dòng "Bạn là: …" đúng tên bạn, sai thì chọn lại rồi bấm *Xử lý* lần nữa.
2. **Đăng nhập Google**: một cửa sổ Chrome mở ra, đăng nhập như bình thường, xong tự đóng.
3. **Tạo bản sao**: up dữ liệu đã ẩn danh lên notebook "MessClone" trong tài khoản đó (vài phút).

Xong qua tab **Chat**. Ô **Về bạn** để ghi thêm thông tin (học ở đâu, dạo này làm gì…) cho bản sao bớt bịa; sửa lúc nào cũng được.

Sau bước 1, app tính thêm "vector nghĩa" cho tin nhắn (chat lớn ~75 nghìn cặp mất khoảng 10-20 phút). Phần này chạy ngầm: trong lúc đó vẫn chat được, chỉ là bản sao tạm tìm ví dụ theo chữ; xong thì tự dùng. Đừng tắt app giữa chừng kẻo phải tính lại.

Mỗi bản sao giữ đoạn chat riêng, tự lưu sau mỗi tin: chuyển qua lại giữa các bản sao, tạo bản sao mới hay tắt app mở lại đều không mất. Nút *Chat mới* xoá đoạn chat của bản sao đang mở.

### Clone người khác

Cột trái, mục **Clone thêm**, liệt kê những người từng nhắn riêng với bạn, kèm số lần họ trả lời bạn. Ai trả lời bạn từ 800 lần trở lên trong chat riêng thì bấm *Clone* được: app chỉ học từ chat riêng giữa bạn và người đó, tạo một notebook riêng, rồi bạn chat với "họ" (bạn đóng vai chính mình). Mỗi bản sao hiện như một đoạn chat ở cột trái, bấm vào để chat.

Bản sao chỉ giống "người đó khi nói chuyện với bạn", vì bạn không có tin họ nhắn với người khác.

Có tin nhắn mới: tải lại từ Facebook, làm lại bước 1 và 3.

## Quyền riêng tư

- File Facebook được đọc và xử lý **hoàn toàn trên máy bạn**. Mọi dữ liệu nằm trong thư mục `data/` (đã có trong `.gitignore`).
- Trước khi up: tên người khác được thay bằng `Người1`, `Người2`…; link, email, số điện thoại bị che. Che tên là tự động nên vẫn có thể sót vài chỗ (tên gọi đứng trơ đầu câu, viết thường, biệt danh). **Tên nhóm chat có đặt tên thì vẫn giữ.** Nội dung tin nhắn vẫn được gửi lên Google (NotebookLM) nên đừng dùng nếu chat có thông tin nhạy cảm của người khác.
- Cookie đăng nhập lưu ở `~/.notebooklm/` trên máy bạn. **Ai có file đó là vào được tài khoản Google**: đừng chia sẻ. Thu hồi bằng cách đăng xuất mọi thiết bị trong tài khoản Google.
- Server chỉ nghe `127.0.0.1`, máy khác trong mạng không truy cập được.

## Lỗi hay gặp

| Lỗi | Cách sửa |
|---|---|
| Tải `MessClone-windows.zip` đứng ở ~80-90MB | Mạng tới GitHub chập chờn: tạm dừng rồi tiếp tục tải, hoặc đổi mạng |
| Bấm `MessClone.exe` cửa sổ đen hiện lỗi | Chụp màn hình lỗi gửi vào mục [Issues](../../issues) |
| "File tải về đang ở dạng HTML" | Tải lại từ Facebook, chọn định dạng **JSON** |
| "Chỉ được N cặp hỏi-đáp, quá ít" | Tải thêm khoảng thời gian dài hơn |
| Cửa sổ đăng nhập báo "trình duyệt không an toàn" | Cài Google Chrome rồi thử lại (không có Chrome thì app dùng Edge) |
| "Cookie hết hạn" | Bước 2 bấm *Đăng nhập* lại |
| "Hết lượt chat hôm nay" | Hết ~50 lượt/ngày của NotebookLM free, mai dùng tiếp |
| Lỗi `UnknownRPCMethodError` | Google đổi API: sửa phiên bản trong `requirements.txt` lên bản `notebooklm-py` mới nhất rồi chạy lại |

## Bản sao nhớ chuyện thế nào

Mỗi lượt gửi nguyên văn 15 tin gần nhất, cộng một **ghi nhớ** ngắn do chính model cập nhật dần (người kia tên gì, đã kể gì, hẹn gì). Nhờ vậy chat dài vẫn nhớ chuyện đầu. Cứ 10 lượt app xoá hội thoại trên notebook cho gọn; bấm *Chat mới* là xoá cả ghi nhớ.

**Hồ sơ theo thời gian:** ở Thiết lập, mục *Hồ sơ*, bấm *Tạo hồ sơ* (tối đa 12 giai đoạn, kể theo từng tháng, khoảng 13 lượt chat). Mỗi chuyện phải có câu trích nguyên văn; app tự dò câu trích trong tin gốc trên máy, sai ngày thì sửa, không khớp thì bỏ. Hồ sơ tách thành nhiều file theo giai đoạn. Bản sao chính mình được viết từ "nhật ký" từng giai đoạn (up tạm rồi xoá) và có thêm gợi ý thông tin cá nhân để bạn duyệt. App tính số liệu trên máy (nhắn từ khi nào, giai đoạn nào dày/thưa/im, ai hay mở chuyện, từ khoá từng nửa năm), rồi nhờ NotebookLM viết diễn biến từng giai đoạn, mỗi câu chỉ cho đọc đúng file nguồn của giai đoạn đó. Bản sao người khác có hồ sơ mối quan hệ giữa hai người; bản sao chính mình có hồ sơ đời sống. Hồ sơ được up làm nguồn `01_ho_so.md` và sửa được ngay trong app.

**Theo thời gian:** file nguồn có mốc `--- tháng MM/YYYY ---` và mỗi câu hỏi kèm ngày hôm nay, để bản sao biết chuyện nào là "dạo này", chuyện nào đã cũ. Khi chọn ví dụ để bắt giọng, tin gần đây được ưu tiên nhẹ (giọng nhắn tin đổi theo năm) nhưng luôn chừa chỗ cho tin cũ đúng ý; câu nhắc chuyện cũ ("hồi cấp 3", "năm 2021"...) thì bỏ ưu tiên tin mới. Mỗi ví dụ ghi tháng, để bản sao nhắc kỷ niệm đúng là chuyện đã qua.

**Hiểu nghĩa và kể chuyện của mình:** app dùng một model nhỏ chạy ngay trên máy (paraphrase-multilingual-MiniLM, ~113MB, tự tải lần đầu vào `data/models/`, không gọi API) để tìm tình huống *na ná về nghĩa* chứ không chỉ trùng chữ. Từ tin nhắn cũ, app gom một **kho kỷ niệm**: những lần người đó nhắn dài hơn hẳn bình thường (kể chuyện, tâm sự). Khi bạn kể chuyện gì, app tìm vài kỷ niệm thật gần ý nhất (chỉ lấy khi nổi hẳn lên so với mức nền, tin chung chung kiểu "ăn chưa" thì không kéo gì) và đưa cho bản sao kèm cách chia sẻ như người thật: nghe và hỏi han trước, chỉ kể chuyện mình khi thật sự giống, kể ngắn rồi quay lại chuyện của bạn, không bịa, không kể lại chuyện đã kể trong cùng cuộc chat. Lần đầu mở bản sao cũ, app dựng chỉ mục này ngầm (vài phút), chat vẫn dùng bình thường trong lúc đó.

## Phát hành bản exe (cho người duy trì repo)

Đẩy một tag dạng `v0.2.0` → GitHub Actions ([release.yml](.github/workflows/release.yml)) tự build `MessClone.exe` bằng PyInstaller ([messclone.spec](messclone.spec)) và đăng zip lên Releases.

```bash
git tag v0.1.0 && git push origin v0.1.0
```

Build tay: `pip install -r requirements.txt pyinstaller` rồi `pyinstaller messclone.spec` → `dist/MessClone/`.

## Cấu trúc

```
run.bat / run.sh        tạo .venv, cài thư viện, mở app
launcher.py, messclone.spec   đóng gói exe
messclone/
  fbexport.py           đọc zip/thư mục Facebook, ẩn danh, cắt cặp "người ta nói -> bạn rep"
  persona.py            tự rút ra giọng nhắn tin từ thống kê
  retrieval.py          tìm ví dụ giống tình huống hiện tại (BM25 + theo nghĩa, chạy offline)
  semantic.py           model hiểu nghĩa chạy trên máy (ONNX), chỉ mục nghĩa, kho kỷ niệm
  pacing.py             nhịp nhắn: số tin mỗi lượt, tỉ lệ cười, bớt lặp từ mở đầu
  hoso.py               hồ sơ theo thời gian + kiểm chứng câu trích với tin gốc
  sources.py            dựng file nguồn cho NotebookLM
  nlm.py                gọi NotebookLM qua notebooklm-py
  server.py             server web cục bộ
  web/index.html        giao diện
```

## Miễn trừ trách nhiệm

MessClone là dự án cá nhân, cung cấp **nguyên trạng (as is)**, không bảo đảm gì, chỉ dùng cho mục đích cá nhân, học tập và giải trí.

- **Người dùng tự chịu toàn bộ trách nhiệm** về việc tạo và sử dụng bản sao, gồm cả bản sao của người khác: xin phép người liên quan, tuân thủ pháp luật nơi mình sống và điều khoản của Facebook, Google.
- **Tác giả không chịu trách nhiệm** cho bất kỳ thiệt hại, tranh chấp, hậu quả pháp lý nào phát sinh từ việc sử dụng phần mềm, kể cả việc tài khoản Google bị hạn chế hay khoá.
- Nghiêm cấm dùng MessClone để mạo danh, lừa đảo, quấy rối, bôi nhọ, hay đưa nội dung do AI tạo ra như thể lời thật của một người.
- Câu trả lời do AI tạo ra, có thể sai và bịa chuyện; không phản ánh suy nghĩ thật của người được bắt chước.

## Giấy phép

MIT (xem [LICENSE](LICENSE)). Dự án không liên quan tới Meta hay Google.
