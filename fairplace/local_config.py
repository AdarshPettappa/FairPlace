"""Load the optional local Census credential without logging its value."""
import os
from pathlib import Path


def load_local_key(path=None):
    if os.environ.get('CENSUS_API_KEY'):
        return
    path = Path(path) if path is not None else Path(__file__).parent/'.env'
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        name, separator, value = line.strip().partition('=')
        if separator and name.strip() == 'CENSUS_API_KEY':
            value = value.strip().strip('\"\'')
            if value:
                os.environ['CENSUS_API_KEY'] = value
            return
