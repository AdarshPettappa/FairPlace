"""Bounded persistent jobs and request counters for one Waitress process."""
from collections.abc import MutableMapping
from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
import time


class JobRecord(dict):
    def __init__(self,value,save):
        super().__init__(value);self.save=save
    def __setitem__(self,key,value):
        super().__setitem__(key,value);self.save(dict(self))
    def update(self,*args,**kwargs):
        super().update(*args,**kwargs);self.save(dict(self))


class JobStore(MutableMapping):
    def __init__(self,path,max_jobs=100,max_bytes=128_000_000,ttl=86400):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.max_jobs=max_jobs;self.max_bytes=max_bytes;self.ttl=ttl
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA journal_size_limit=16777216')
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL, touched REAL NOT NULL, terminal INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS rate_windows (key TEXT PRIMARY KEY, count INTEGER NOT NULL, expires REAL NOT NULL)')
        self.prune()

    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.path,timeout=15)
        try:
            with db:yield db
        finally:db.close()

    def prune(self):
        with self.connection() as db:
            self._prune(db)

    def _prune(self,db,protect=None):
        db.execute('DELETE FROM jobs WHERE terminal=1 AND touched<?',(time.time()-self.ttl,))
        count,size=db.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(payload AS BLOB))),0) FROM jobs').fetchone()
        if count>self.max_jobs or size>self.max_bytes:
            for identity,length in db.execute('SELECT id,LENGTH(CAST(payload AS BLOB)) FROM jobs WHERE terminal=1 ORDER BY touched,id').fetchall():
                if identity==protect:continue
                db.execute('DELETE FROM jobs WHERE id=?',(identity,));count-=1;size-=length
                if count<=self.max_jobs and size<=self.max_bytes:break

    def __getitem__(self,key):
        with self.connection() as db:
            row=db.execute('SELECT payload,touched,terminal FROM jobs WHERE id=?',(key,)).fetchone()
        if not row or row[2] and row[1]<time.time()-self.ttl:raise KeyError(key)
        return JobRecord(json.loads(row[0]),lambda value:self.__setitem__(key,value))

    def __setitem__(self,key,value):
        payload=json.dumps(dict(value),separators=(',',':'),allow_nan=False)
        if len(payload.encode())>min(self.max_bytes,16_000_000):raise ValueError('Analysis result exceeds the persistent storage limit')
        terminal=value.get('status') in ('complete','failed','cancelled')
        with self.connection() as db:
            db.execute('INSERT INTO jobs VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,touched=excluded.touched,terminal=excluded.terminal',
                       (key,payload,time.time(),int(terminal)))
            self._prune(db,protect=key)

    def __delitem__(self,key):
        with self.connection() as db:
            cursor=db.execute('DELETE FROM jobs WHERE id=?',(key,))
            if not cursor.rowcount:raise KeyError(key)

    def __iter__(self):
        with self.connection() as db:
            identities=[r[0] for r in db.execute('SELECT id FROM jobs WHERE terminal=0 OR touched>=? ORDER BY touched,id',(time.time()-self.ttl,))]
        return iter(identities)

    def __len__(self):
        return sum(1 for _ in self)

    def rate_limit(self,key,limit,period=60,now=None):
        now=time.time() if now is None else now
        window=int(now//period);expires=(window+1)*period
        identity=f'{key}:{window}'
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM rate_windows WHERE expires<=?',(now,))
            row=db.execute('SELECT count FROM rate_windows WHERE key=?',(identity,)).fetchone()
            if row and row[0]>=limit:return max(1,math.ceil(expires-now))
            if not row and db.execute('SELECT COUNT(*) FROM rate_windows').fetchone()[0]>=10000:
                return max(1,math.ceil(expires-now))
            db.execute('INSERT INTO rate_windows VALUES (?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1',(identity,expires))
        return 0


class InstanceLease:
    """OS lock released on process exit; reject a second worker on this volume."""
    def __init__(self,path):
        self.path=Path(path);self.file=None
    def acquire(self):
        import os
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.file=self.path.open('a+b')
        try:
            if self.file.seek(0,2)==0:self.file.write(b'1');self.file.flush()
            self.file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close();self.file=None
            raise RuntimeError('Another FairPlace process owns this data directory; run one instance per volume') from exc
        return self
    def close(self):
        if self.file:
            self.file.close();self.file=None
