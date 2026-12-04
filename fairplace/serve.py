"""Production entry point: one Waitress process, one durable analysis worker."""
import logging
import os
from runtime_config import proxy_settings


def main():
    if os.environ.get('FAIRPLACE_ENV')!='production':
        raise SystemExit('Set FAIRPLACE_ENV=production and configure the deployment environment first.')
    proxy=proxy_settings()
    from app import app,start_runtime,executor
    from waitress import serve
    logging.basicConfig(level=logging.INFO)
    start_runtime()
    try:
        serve(app,host=os.environ.get('HOST','0.0.0.0'),port=int(os.environ.get('PORT','8080')),
              threads=8,connection_limit=100,channel_timeout=60,
              max_request_body_size=150_000,ident='FairPlace',**proxy)
    finally:
        # SQLite inputs/status remain for recovery if a host kills this process
        # before an in-flight provider request finishes.
        executor.shutdown(wait=True,cancel_futures=True)


if __name__=='__main__':main()
