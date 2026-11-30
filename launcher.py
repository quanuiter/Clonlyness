"""Điểm vào cho bản .exe (PyInstaller). Chạy từ mã nguồn thì dùng: python -m messclone"""
import sys
import traceback

try:
    from messclone.__main__ import run
    run()
except (KeyboardInterrupt, SystemExit):
    raise
except BaseException:
    # lỗi lúc khởi động: giữ cửa sổ lại cho người dùng đọc/chụp lỗi, thay vì tắt cái rụp
    traceback.print_exc()
    print("\nMessClone bị lỗi khi chạy. Chụp màn hình này gửi người làm app nhé.")
    try:
        input("Bấm Enter để đóng...")
    except Exception:
        pass
    sys.exit(1)
