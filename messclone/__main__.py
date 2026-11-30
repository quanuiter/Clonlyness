import sys


def run():
    # bản exe gọi lại chính nó để chạy CLI của notebooklm-py (đăng nhập, kiểm tra cookie)
    if len(sys.argv) > 1 and sys.argv[1] == "--nlm-cli":
        from notebooklm.notebooklm_cli import main as nlm_main
        sys.argv = ["notebooklm"] + sys.argv[2:]
        sys.exit(nlm_main())
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        # CI gọi để chắc bản đóng gói nạp đủ thư viện (server, model hiểu nghĩa) trước khi phát hành
        import messclone.server  # noqa: F401
        import numpy, onnxruntime, tokenizers  # noqa: F401,E401
        print("selftest ok")
        return
    from messclone.server import main
    main()


if __name__ == "__main__":
    run()
