"""Start FairPlace with a masked Census-key prompt; never writes the key to disk."""
import getpass
import os
from pathlib import Path
import runpy
from local_config import load_local_key


if __name__ == '__main__':
    os.chdir(Path(__file__).resolve().parent)
    load_local_key()
    if not os.environ.get('CENSUS_API_KEY'):
        key = getpass.getpass('Census API key (hidden; Enter for example mode): ').strip()
        if key:
            os.environ['CENSUS_API_KEY'] = key
        del key
    runpy.run_path('app.py', run_name='__main__')
