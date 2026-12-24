"""Start with: python -m superrag"""
import argparse
import os
import sys
import threading
import time
import webbrowser


def main():
    ap = argparse.ArgumentParser(prog="superrag", description="Offline question answering over your own documents")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-browser", action="store_true", help="do not open the web page")
    a = ap.parse_args()
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    if sys.stdout is None:  # started with pythonw.exe
        sys.stdout = sys.stderr = open(os.devnull, "w")
    import httpx
    import uvicorn

    from . import config, server
    host, port = a.host or config.get("server.host"), a.port or config.get("server.port")
    if a.host:
        config.set_override("server.host", a.host)
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{port}"
    try:  # already running: only open the page
        r = httpx.get(url + "/api/status", timeout=1.5, trust_env=False)
        if r.status_code == 200 and "version" in r.json():
            print(f"SuperRAG is already running at {url}")
            if not a.no_browser:
                webbrowser.open(url)
            return
    except (httpx.HTTPError, ValueError):
        pass
    app = server.create()
    srv = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=3))
    app.state.server = srv
    if not a.no_browser:
        def show():
            while not srv.started and not srv.should_exit:
                time.sleep(0.1)
            if srv.started:
                webbrowser.open(url)
        threading.Thread(target=show, daemon=True).start()
    print(f"SuperRAG is running at {url}\nClose this window to stop it.", flush=True)
    srv.run()


if __name__ == "__main__":
    main()
