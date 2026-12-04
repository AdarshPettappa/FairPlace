"""Explicit local/production configuration; production never reads a repo .env."""
import os
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent


def data_directory():
    return Path(os.environ.get('FAIRPLACE_DATA_DIR',str(ROOT/'data'))).expanduser().resolve()


def settings(env=None):
    env=os.environ if env is None else env
    production=env.get('FAIRPLACE_ENV','development')=='production'
    if env.get('FAIRPLACE_ENV','development') not in ('development','production'):
        raise ValueError('FAIRPLACE_ENV must be development or production')
    hosts=[h.strip().lower() for h in env.get('FAIRPLACE_ALLOWED_HOSTS','localhost,127.0.0.1' if not production else '').split(',') if h.strip()]
    for host in hosts:
        if '*' in host or '/' in host or ':' in host or urlsplit('//'+host).hostname!=host:
            raise ValueError('FAIRPLACE_ALLOWED_HOSTS must contain exact hostnames without schemes, ports or wildcards')
    secret=env.get('FAIRPLACE_SECRET','')
    if production and (not hosts or len(secret)<32 or len(set(secret))<8 or any(word in secret.lower() for word in ('replace_with','change_me'))):
        raise ValueError('Production requires exact FAIRPLACE_ALLOWED_HOSTS and a random FAIRPLACE_SECRET of at least 32 characters')
    directory=Path(env.get('FAIRPLACE_DATA_DIR',str(ROOT/'data'))).expanduser().resolve()
    if production and not env.get('FAIRPLACE_DATA_DIR'):
        raise ValueError('Production requires FAIRPLACE_DATA_DIR on persistent storage')
    return {'PRODUCTION':production,'ALLOWED_HOSTS':hosts,'SIGNING_SECRET':secret,
            'DATA_DIR':directory,'REQUIRE_HTTPS':production and env.get('FAIRPLACE_REQUIRE_HTTPS','1')!='0',
            'RATE_LIMITS_ENABLED':production}


def proxy_settings(env=None):
    env=os.environ if env is None else env
    proxy=env.get('FAIRPLACE_TRUSTED_PROXY','')
    count=int(env.get('FAIRPLACE_PROXY_COUNT','1'))
    if count<1:raise ValueError('FAIRPLACE_PROXY_COUNT must be positive')
    if proxy=='*' and env.get('FAIRPLACE_PRIVATE_INGRESS')!='1':
        raise ValueError('Wildcard proxy trust requires FAIRPLACE_PRIVATE_INGRESS=1 and proxy-only network access')
    if not proxy:return {}
    return {'trusted_proxy':proxy,'trusted_proxy_count':count,
            'trusted_proxy_headers':{'x-forwarded-for','x-forwarded-proto','x-forwarded-host'}}
