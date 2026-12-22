"""Render entry point: fail closed unless hosted access is configured."""
import os
import re
from pathlib import Path

from leaddesk.server import create_server


def main():
    host = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip().lower()
    password = os.environ.get('LEADDESK_PASSWORD', '')
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]*\.onrender\.com', host):
        raise SystemExit('Missing or invalid Render hostname.')
    if len(password) < 20:
        raise SystemExit('Set LEADDESK_PASSWORD to a strong, unique password of at least 20 characters.')
    port = int(os.environ.get('PORT', '10000'))
    data_dir = Path(os.environ.get('LEADDESK_DATA_DIR', 'data'))
    server = create_server(data_dir, port, public_hostname=host, password=password)
    print('Lead Desk hosted mode started.', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        server.app.jobs.pool.shutdown(wait=False, cancel_futures=True)


if __name__ == '__main__':
    main()
