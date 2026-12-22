import argparse
import os
import threading
import webbrowser
from pathlib import Path

from leaddesk.server import create_server


def main():
    parser = argparse.ArgumentParser(description='Laabh Lead Desk — local client research and approved outreach')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parent / 'data')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    # Avoid two processes sharing a database and resetting an active send claim.
    lock_handle = None
    if os.name == 'nt':
        import msvcrt
        args.data_dir.mkdir(parents=True, exist_ok=True)
        lock_handle = open(args.data_dir / 'app.lock', 'a+b')
        lock_handle.seek(0)
        lock_handle.write(b'1')
        lock_handle.flush()
        lock_handle.seek(0)
        try:
            msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print('Lead Desk is already running. Open http://127.0.0.1:8765 in your browser.')
            if not args.no_browser:
                webbrowser.open('http://127.0.0.1:8765')
            return
    try:
        server = create_server(args.data_dir, args.port)
    except OSError:
        print(f'Port {args.port} is already in use. Try another --port value.')
        return
    url = f'http://127.0.0.1:{server.server_address[1]}'
    print(f'Laabh Lead Desk is running at {url}\nClose this process to stop the app. No email is sent without approval.', flush=True)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.app.jobs.pool.shutdown(wait=False, cancel_futures=True)
        if lock_handle:
            lock_handle.close()


if __name__ == '__main__':
    main()
