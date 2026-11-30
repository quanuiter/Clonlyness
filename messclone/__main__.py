import sys


def run():
    # bản exe gọi lại chính nó để chạy CLI của notebooklm-py (đăng nhập, kiểm tra cookie)
    if len(sys.argv) > 1 and sys.argv[1] == "--nlm-cli":
        from notebooklm.notebooklm_cli import main as nlm_main
        sys.argv = ["notebooklm"] + sys.argv[2:]
        sys.exit(nlm_main())
    from messclone.server import main
    main()


if __name__ == "__main__":
    run()
