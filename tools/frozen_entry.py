import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()

    from whisperkey.__main__ import main

    raise SystemExit(main())
